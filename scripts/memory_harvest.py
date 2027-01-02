#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_harvest.py -- find notes that landed in another project's memory, bring copies home.

WHY. Claude Code keeps one memory folder per project. A note written while working in a different
folder is saved under THAT project, and the project you normally work in never recalls it. The
note is on disk and invisible, with no error anywhere.

It compares every other project's notes with the home project and names each one:
  NEW        no such note at home             -> --apply copies it and adds a pointer to the archive
  DIFFERENT  home has the name, other content -> --apply parks it as <name>.from-<project>.md
  CLASH      two projects, same name, different content -> both are parked, nobody wins
  PARKED     a parked copy is still waiting for you to merge or delete it
  SAME, CARRIED, EMPTY   nothing to do. CARRIED = this exact version was brought home before;
             if you have edited or deleted it since, your decision stands (--recarry overrides)

Originals are never moved or changed. A file that already exists at home is never overwritten.
Projects with a curated index of their own (a hub-*.md, or a MEMORY.md over 4000 bytes) and those
listed under "never" in memory_scope.json are skipped, and the skip is printed.

Usage: memory_harvest.py --home PROJECT [--from GLOB] [--apply] [--recarry] [--root DIR]
  PROJECT  a folder name under ~/.claude/projects. A name that starts with a dash needs the
           equals sign: --home=-Users-me-app (the same goes for --from)
  --from   only source projects matching this pattern; also lets a curated one through
Writes with --apply: copies, pointer lines in MEMORY-archive.md, and _harvested.json, all at home.
Exit: 0 nothing left to do / 2 something is waiting for --apply or for you / 1 error.
"""
import argparse
import contextlib
import datetime
import fnmatch
import hashlib
import json
import os
import shutil
import sys
import time
import unicodedata

from memory_common import (CONFLICT_MARK, HERE, ArgParser, ToolError, append_lines_locked, is_dir_or_denied,
                           backup_root, covered_notes, index_lock, utf8_output, write_bytes_atomic)
from memory_orphan_cover import ARCHIVE_HEAD, GENERATED, pointer_line

LEDGER = "_harvested.json"
CURATED_BYTES = 4000        # an index this big has an owner who tidies it; not a stray folder


def same_name(name):
    """Key under which two names may be one file. macOS and Windows fold case, macOS also mixes
    Unicode forms. Folding everywhere costs an extra parked copy on Linux and never a lost note."""
    return unicodedata.normalize("NFC", name).casefold()


def digest(path):
    """Identity of a note's content."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def is_record(folder, name):
    """A topic note: not an index, hub, generated file, conflict copy, private file or symlink."""
    path = os.path.join(folder, name)
    return (name.endswith(".md") and not name.startswith(("MEMORY", "hub-", "_", "."))
            and CONFLICT_MARK not in name and name not in GENERATED
            and os.path.isfile(path) and not os.path.islink(path))


def never_list():
    """Projects another machine owns, if memory_scope.json exists. A broken file is an error."""
    path = os.path.join(HERE, "memory_scope.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("never", [])
    except (ValueError, AttributeError) as err:
        raise ToolError("cannot read %s: %s" % (path, err))


def skip_reason(name, mem, home_mem, never, picked):
    """Why a project is not a source, or an empty string."""
    if os.path.realpath(mem) == os.path.realpath(home_mem):
        return "is a link to the home memory folder"
    if name in never:
        return 'listed under "never" in memory_scope.json'
    if picked:
        return ""
    if any(f.startswith("hub-") and f.endswith(".md") for f in os.listdir(mem)):
        return "has its own hub-*.md, so somebody curates it (--from lets it through)"
    index = os.path.join(mem, "MEMORY.md")
    if os.path.isfile(index) and os.path.getsize(index) > CURATED_BYTES:
        return "its MEMORY.md is over %d bytes, so somebody curates it (--from lets it through)" \
            % CURATED_BYTES
    return ""


def load_ledger(home):
    """{(project, file, sha256): name at home} for every version brought home before."""
    path = os.path.join(home, LEDGER)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return {(e["project"], e["file"], e["sha256"]): e["dest"] for e in json.load(f)}
    except (ValueError, KeyError, TypeError) as err:
        raise ToolError("cannot read %s: %s. Fix or remove it" % (path, err))


def save_ledger(home, ledger):
    """Write the record of deliveries. It is JSON, so no index check mistakes it for a note."""
    rows = [{"project": p, "file": f, "sha256": h, "dest": d}
            for (p, f, h), d in sorted(ledger.items())]
    write_bytes_atomic(os.path.join(home, LEDGER),
                       (json.dumps(rows, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def collect(root, home_name, pattern):
    """-> (records, skipped projects, unreadable). Reads only.

    What cannot be read is listed in `unreadable` and the rest is still collected."""
    home = os.path.join(root, home_name, "memory")
    never, records, skipped, unreadable = never_list(), [], [], []
    for name in sorted(os.listdir(root)):
        mem = os.path.join(root, name, "memory")
        if name == home_name or (pattern and not fnmatch.fnmatchcase(name, pattern)):
            continue
        try:
            if not is_dir_or_denied(mem):
                continue
            files = [f for f in sorted(os.listdir(mem)) if is_record(mem, f)]
            why = skip_reason(name, mem, home, never, bool(pattern)) if files else ""
        except OSError as err:
            unreadable.append("%s: %s" % (name, err))
            continue
        if not files:
            continue
        if why:
            skipped.append((name, why))
            continue
        for f in files:
            path = os.path.join(mem, f)
            try:
                records.append({"project": name, "file": f, "path": path, "sha256": digest(path),
                                "empty": os.path.getsize(path) == 0, "dest": f, "status": ""})
            except OSError as err:
                unreadable.append("%s/%s: %s" % (name, f, err))
    return records, skipped, unreadable


def classify(records, home, ledger, recarry):
    """Decide the fate of every record before a single byte is written."""
    at_home = {}
    for f in sorted(os.listdir(home)):
        at_home.setdefault(same_name(f), f)
    versions = {}
    for r in records:
        if not r["empty"]:
            versions.setdefault(same_name(r["file"]), set()).add(r["sha256"])
    first = {}
    for r in records:
        key, twin = same_name(r["file"]), at_home.get(same_name(r["file"]))
        side = "%s.from-%s-%s.md" % (r["file"][:-3], r["project"].strip("-")[-30:].strip("-"),
                                     hashlib.sha256(r["project"].encode()).hexdigest()[:4])
        brought = ledger.get((r["project"], r["file"], r["sha256"]))
        if r["empty"]:
            r["status"] = "EMPTY"
        elif twin and digest(os.path.join(home, twin)) == r["sha256"]:
            r["status"], r["dest"] = "SAME", twin
        elif same_name(side) in at_home:
            r["status"], r["dest"] = "PARKED", side     # whatever you did to it, it is yours
        elif brought and not recarry:
            r["status"], r["dest"] = "CARRIED", brought
        elif twin:
            r["status"], r["dest"] = "DIFFERENT", side
        elif len(versions[key]) > 1:
            r["status"], r["dest"] = "CLASH", side
        elif key in first:
            r["status"], r["dest"] = "SAME", first[key]     # same bytes, already on the way
        else:
            r["status"] = "NEW"
            first[key] = r["file"]


def carry(records, home, ledger):
    """Copy what has to be copied. Bytes first, pointers second: a note without a pointer is
    fixed by memory_orphan_cover.py, a pointer without a note is a lie. If a copy fails half way,
    the notes that did arrive still get their pointers."""
    lines = []
    try:
        copy_notes(records, home, ledger, lines)
    finally:
        if lines:
            add_pointers(home, lines)


def copy_notes(records, home, ledger, lines):
    """Copy the notes and collect their pointer lines in `lines`."""
    covered = covered_notes(home)
    for r in records:
        if r["status"] in ("NEW", "DIFFERENT", "CLASH"):
            dest = os.path.join(home, r["dest"])
            with open(r["path"], "rb") as src:
                data = src.read()
            try:
                with open(dest, "xb") as out:       # "x" refuses to replace an existing file
                    out.write(data)
            except FileExistsError:
                raise ToolError("%s appeared at home meanwhile, not overwritten" % r["dest"])
            shutil.copystat(r["path"], dest)
            ledger[(r["project"], r["file"], hashlib.sha256(data).hexdigest())] = r["dest"]
            save_ledger(home, ledger)               # after each copy, so a crash forgets nothing
            if r["dest"] not in covered:
                lines.append(pointer_line(dest))
        elif r["status"] == "SAME":
            ledger.setdefault((r["project"], r["file"], r["sha256"]), r["dest"])
    save_ledger(home, ledger)


def add_pointers(home, lines):
    """Append the pointer block to the archive. The next run will see the copied notes as SAME,
    so a failure here has to say what is left to do."""
    archive = os.path.join(home, "MEMORY-archive.md")
    if os.path.exists(archive):
        folder = os.path.join(backup_root(), "harvest-%s-%d" % (
            time.strftime("%Y%m%d-%H%M%S"), os.getpid()))
        os.makedirs(folder, exist_ok=True)
        shutil.copy2(archive, folder)
        print("backup of MEMORY-archive.md: %s" % folder)
    block = ["", "## Brought home from other project folders %s (memory_harvest.py; "
             "the originals stayed where they were)" % datetime.date.today().isoformat()] + lines
    try:
        append_lines_locked(archive, block, ARCHIVE_HEAD.encode("utf-8"))
    except (ToolError, OSError) as err:
        raise ToolError("%d note(s) copied, but their pointers were not written: %s. Fix that, then "
                        "run memory_orphan_cover.py" % (len(lines), err))
    print("%d pointer line(s) added to MEMORY-archive.md" % len(lines))


def main(argv=None):
    """Parse arguments, print the table, carry with --apply, report what is left."""
    utf8_output()
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--home", required=True, metavar="PROJECT")
    ap.add_argument("--from", dest="pattern", metavar="GLOB")
    ap.add_argument("--root", default="~/.claude/projects")
    ap.add_argument("--apply", action="store_true", help="write; without it only a table")
    ap.add_argument("--recarry", action="store_true",
                    help="bring back versions you edited or deleted at home after a harvest")
    args = ap.parse_args(argv)
    try:
        root = os.path.abspath(os.path.expanduser(args.root))
        home = os.path.join(root, args.home, "memory")
        if not os.path.isdir(home):
            raise ToolError("no memory folder: %s" % home)
        if args.apply and args.home in never_list():
            raise ToolError('%s is listed under "never" in memory_scope.json' % args.home)
        with index_lock(home) if args.apply else contextlib.nullcontext():
            ledger = load_ledger(home)
            records, skipped, unreadable = collect(root, args.home, args.pattern)
            classify(records, home, ledger, args.recarry)
            for name, why in skipped:
                print("skip      %s: %s" % (name, why))
            for line in unreadable:
                print("FAILED: cannot read %s. Fix access and run again" % line, file=sys.stderr)
            for r in records:
                arrow = "" if r["dest"] == r["file"] else "  -> " + r["dest"]
                print("%-9s %s/%s%s" % (r["status"], r["project"], r["file"], arrow))
            todo = [r for r in records if r["status"] in ("NEW", "DIFFERENT", "CLASH")]
            human = [r for r in records if r["status"] in ("DIFFERENT", "CLASH", "PARKED")]
            if args.apply and records:
                carry(records, home, ledger)
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
        return 1
    if args.apply:
        print("%d note(s) brought home, %d parked copy(ies) waiting for you"
              % (len(todo), len(human)))
        return 1 if unreadable else 2 if human else 0
    print("%d note(s) to bring home, %d of them need your decision%s" % (
        len(todo), len([r for r in todo if r in human]),
        " (nothing written; add --apply)" if todo else ""))
    if any(r["status"] == "PARKED" for r in records):
        print("%d parked copy(ies) waiting: merge into the note, then delete the parked file "
              "and its line in MEMORY-archive.md"
              % len([r for r in records if r["status"] == "PARKED"]))
    return 1 if unreadable else 2 if todo or human else 0


if __name__ == "__main__":
    sys.exit(main())
