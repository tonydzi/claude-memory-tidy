#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_focus.py -- which archived notes do your sessions keep opening? Propose them for the index.

WHY. Tidying only ever moves pointers out of MEMORY.md. A note archived in spring can be the one
every session needs in autumn, and nothing brings it back: the index shrinks and stops matching
the work.

Claude Code writes a transcript of every session next to the memory folder. This reads them, counts
how many different sessions opened each archived note, and lists those at or over the threshold.
"Opened" means a Read of the file, or a shell command that names its full path other than as the
target of `>`. Text in the chat is not counted. No model, no network, nothing leaves the machine.

A session that touched more than SWEEP notes is ignored: that is a cleanup walking the folder, and
counting it would make every note look popular.

Pins: memory_pins.txt next to this script, one note name per line, # for comments. A pinned note
that exists in the folder but has no line in MEMORY.md is reported. A pin whose note is not in the
folder is not an alarm, because on that machine nobody could ever clear it.

Usage: memory_focus.py [--dir MEMORY_FOLDER] [--days 14] [--min-sessions 3] [--all-projects] [--apply]
  --dir           one memory folder; without it, every folder memory_scope.json says you own
  --all-projects  read the transcripts of all projects, not only this one (worktrees, subfolders)
  --apply         write memory-focus-hints.md (read by the tidy prompt) and _memory_focus.json
Outputs with --apply: those two generated files, in the memory folder. MEMORY.md and
MEMORY-archive.md are never edited: this proposes, you or the tidy run move the line.
_memory_focus.json remembers when a pointer left the index. Only sessions after that moment count,
so a note you archived today does not bounce back tomorrow because of last week's reads.
Exit: 0 nothing to propose / 2 candidates or missing pins / 1 error, including "no transcripts".
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

from memory_common import (ArgParser, ToolError, link_targets, load_pins, owned_dirs, read_text,
                           utf8_output, write_bytes_atomic)
from memory_guard import MAX_BYTES, MAX_LINES, first_link

HINTS, STATE = "memory-focus-hints.md", "_memory_focus.json"
SWEEP = 20          # a session that opened more notes than this is maintenance, not use
# What stands before a path that is the target of `>`: the sign, maybe a quote, the start of the path.
INTO_RE = re.compile(r">\|?\s*(?:\"[^\"\n]*|'[^'\n]*|[^\s\"'`;|&<>]*)\Z")
CLOSED_RE = re.compile(r"^\s*status:\s*[\"']?(refuted|superseded)\b", re.M)


def utc(seconds):
    """UTC time in the shape transcripts use, so that plain string comparison orders them."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds))


def same(name):
    """One spelling for a file name: macOS may hand out `é` as two characters, an index as one."""
    return unicodedata.normalize("NFC", name)


def note_path(project):
    """Pattern for `PROJECT/memory/NAME.md` in a shell command. A name with a space counts only when quoted."""
    # A space belongs to the name only if a closing quote follows within 200 characters.
    return re.compile(r"(?<![\w.-])%s/memory/(?P<name>(?:[^\s\"'`;|&<>/]| (?=[^\"'`;|&<>/]{0,200}\.md[\"']))+\.md)"
                      % re.escape(project))


def opened_notes(line, project, path_re):
    """-> (timestamp, {note names}) for one transcript line. Raises ValueError on broken JSON."""
    entry = json.loads(line)
    names = set()
    message = entry.get("message") if isinstance(entry, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        given = block.get("input") if isinstance(block.get("input"), dict) else {}
        if block.get("name") == "Read":
            parts = str(given.get("file_path", "")).replace("\\", "/").split("/")
            if parts[-3:-1] == [project, "memory"]:
                names.add(same(parts[-1]))
        elif block.get("name") in ("Bash", "PowerShell"):
            command = str(given.get("command", "")).replace("\\", "/")
            # Look back a bounded distance from each hit: a prefix inside path_re would rescan a long
            # pasted blob from every one of its characters.
            names |= {same(m.group("name")) for m in path_re.finditer(command)
                      if not INTO_RE.search(command, max(0, m.start() - 1024), m.start())}
    return str(entry.get("timestamp", "")) if names else "", names


def transcripts(folder, days, all_projects):
    """-> [(session, path)] changed inside the window. Subagents count as their parent session."""
    project = os.path.dirname(folder)
    top = os.path.dirname(project) if all_projects else project
    found, oldest = [], time.time() - days * 86400

    def stop(err):
        """A folder that cannot be listed must not look like a folder without sessions."""
        raise ToolError("cannot read %s: %s" % (err.filename, err.strerror))

    for base, _, files in os.walk(top, onerror=stop):
        for f in sorted(files):
            path = os.path.join(base, f)
            if f.endswith(".jsonl") and os.path.getmtime(path) >= oldest:
                parts = os.path.relpath(path, os.path.dirname(project)).split(os.sep)
                session = parts[1][:-6] if parts[1].endswith(".jsonl") else parts[1]
                found.append(((parts[0], session), path))
    return found


def count_use(folder, days, all_projects):
    """-> ({note: {session: latest timestamp}}, report lines, [unreadable files])."""
    project = os.path.basename(os.path.dirname(folder))
    path_re = note_path(project)
    files, cutoff = transcripts(folder, days, all_projects), utc(time.time() - days * 86400)
    if not files:
        raise ToolError("no session transcript from the last %g days next to %s, so nothing is known "
                        "about use" % (days, folder))
    per_session, unreadable, broken = {}, [], 0
    for session, path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"tool_use"' not in line or ".md" not in line:
                        continue        # most of a transcript; skipping it keeps this fast
                    try:
                        stamp, names = opened_notes(line, project, path_re)
                    except ValueError:
                        broken += 1     # normal for the last line of a session still running
                        continue
                    if names and (not stamp or stamp >= cutoff):
                        seen = per_session.setdefault(session, {})
                        for n in names:
                            seen[n] = max(stamp, seen.get(n, ""))
        except OSError as err:
            unreadable.append("%s: %s" % (path, err.strerror))
    use, sweeps = {}, 0
    for session, seen in per_session.items():
        if len(seen) > SWEEP:
            sweeps += 1
            continue
        for n, stamp in seen.items():
            use.setdefault(n, {})[session] = stamp
    report = ["%d session(s) read, %d opened a note, %d ignored as a sweep over %d notes"
              % (len({s for s, _ in files}), len(per_session), sweeps, SWEEP)]
    if broken:
        report.append("%d broken transcript line(s) skipped" % broken)
    return use, report, unreadable


def load_state(folder):
    """{note: {"at": "index" or "archive", "since": UTC time or ""}} from the last --apply."""
    path = os.path.join(folder, STATE)
    if not os.path.exists(path):
        return {}
    try:
        state = json.loads(read_text(path))
        return {n: {"at": r["at"], "since": r["since"]} for n, r in state.items()}
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise ToolError("cannot read %s: %s. Fix or remove it" % (path, err))


def next_state(old, live, archived):
    """Where each pointer is now, and when it moved there. A first sighting is not a move."""
    now, out = utc(time.time()), {}
    for names, place in ((archived, "archive"), (live, "index")):
        for n in names:
            was = old.get(n)
            out[n] = was if was and was["at"] == place else {"at": place, "since": now if was else ""}
    return out


def examine(folder, args):
    """Judge one folder, print it, write the two generated files with --apply. -> exit code."""
    if os.path.basename(folder) != "memory":
        raise ToolError("not a Claude Code memory folder: its name is not `memory`, so no transcript "
                        "belongs to it")
    index = os.path.join(folder, "MEMORY.md")
    archive = os.path.join(folder, "MEMORY-archive.md")
    text = read_text(index)
    live, archived = link_targets(text), {}
    for line in read_text(archive).splitlines() if os.path.exists(archive) else []:
        name = first_link(line)
        if name and line.lstrip()[:1] in "-*+" and name not in live:
            archived.setdefault(name, line.strip())
    state = next_state(load_state(folder), live, archived)
    use, report, unreadable = count_use(folder, args.days, args.all_projects)

    found, closed = [], []
    for name, line in archived.items():
        sessions = [s for s, stamp in use.get(same(name), {}).items()
                    if not stamp or stamp >= state[name]["since"]]
        path = os.path.join(folder, name)
        if len(sessions) < args.min_sessions or not os.path.isfile(path):
            continue        # a dead pointer is the guard's finding, not a candidate
        try:
            head = read_text(path).split("\n---", 1)[0]
        except OSError as err:
            unreadable.append("%s: %s" % (path, err.strerror))
            continue
        last = max(use[same(name)][s] for s in sessions)[:10]
        if head.startswith("---") and CLOSED_RE.search(head):
            closed.append("%s (%d sessions)" % (name, len(sessions)))
        else:
            found.append((len(sessions), last, line))
    found.sort(key=lambda x: (-x[0], x[2]))
    listed = {same(n) for n in live}
    pins = sorted(p for p in load_pins() if same(p) not in listed and os.path.isfile(os.path.join(folder, p)))

    out = []
    if pins:
        out.append("## Pinned, but not in MEMORY.md: put the line back")
        out += ["- %s" % p for p in pins]
    if found:
        out.append("## Archived, but opened by %d or more sessions in %g days" % (args.min_sessions,
                                                                                    args.days))
        for n, last, line in found:
            out += ["%d sessions, last %s" % (n, last or "unknown"), "  " + line]
        used = len([x for x in text.splitlines() if x.strip()])
        size = os.path.getsize(index)
        need = sum(len(x[2].encode("utf-8")) + 1 for x in found)
        fits = size + need <= MAX_BYTES and used + len(found) <= MAX_LINES
        out.append("The index has %d of %d bytes and %d of %d lines: %s." % (
            size, MAX_BYTES, used, MAX_LINES,
            "all of them fit" if fits else "not all of them fit, move something out first"))
    if closed:
        out.append("Opened often, but marked refuted or superseded, so not proposed: "
                   + ", ".join(closed))
    if not pins and not found:
        out.append("nothing to propose")

    print("[%s] %s" % (os.path.basename(os.path.dirname(folder)), "; ".join(report)))
    print("\n".join(out))
    for line in unreadable:
        print("FAILED: cannot read %s" % line, file=sys.stderr)
    if args.apply and not unreadable:       # a partial count must not replace a complete one
        hints = ["# Memory focus (generated by memory_focus.py, overwritten on every run)",
                 "; ".join(report), ""] + out
        write_bytes_atomic(os.path.join(folder, HINTS), ("\n".join(hints) + "\n").encode("utf-8"))
        write_bytes_atomic(os.path.join(folder, STATE), (json.dumps(
            state, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8"))
        print("written: %s, %s" % (HINTS, STATE))
    return 1 if unreadable else 2 if found or pins else 0


def main(argv=None):
    """Parse arguments and examine every requested folder; one failure does not stop the rest."""
    utf8_output()
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", metavar="MEMORY_FOLDER")
    ap.add_argument("--days", type=float, default=14)
    ap.add_argument("--min-sessions", type=int, default=3)
    ap.add_argument("--all-projects", action="store_true")
    ap.add_argument("--apply", action="store_true", help="write the two generated files")
    args = ap.parse_args(argv)
    if not 0 < args.days <= 3650 or args.min_sessions < 1:
        ap.error("--days must be over 0 and at most 3650, and --min-sessions at least 1")
    try:
        folders = [os.path.abspath(os.path.expanduser(args.dir))] if args.dir else owned_dirs()
        if not folders:
            raise ToolError("this machine owns no MEMORY.md (check memory_scope.json)")
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
        return 1
    codes = []
    for folder in folders:
        try:
            codes.append(examine(folder, args))
        except (ToolError, OSError) as err:
            print("FAILED: %s: %s" % (folder, err), file=sys.stderr)
            codes.append(1)
    return 1 if 1 in codes else max(codes)


if __name__ == "__main__":
    sys.exit(main())
