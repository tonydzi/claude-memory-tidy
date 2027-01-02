#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_orphan_cover.py -- give every ORPHANED memory note a pointer, deterministically.

AN ORPHAN IS SILENT MEMORY LOSS: the note exists on disk, but nothing in MEMORY.md,
MEMORY-archive.md or any hub-*.md points at it, so no session will ever surface it. It is
not lost data -- it is unreachable data, which is the same thing at recall time.

WHY A SCRIPT AND NOT THE MODEL: covering 112 orphans is mechanical (title + one-line hook,
both already sitting in each note's frontmatter). Spending an LLM on it burns tokens and
invents hooks that drift from the note; a script copies what the note itself says. The model's
judgement is needed for the LIVE index (what deserves always-loaded budget) -- not here.
Pointers land in MEMORY-archive.md, which is NOT auto-loaded, so coverage costs 0 live budget.

Line format matches the index contract: `- [Title](file.md) — hook`, whole line <= 150 chars.
The hook and then the title are cut to fit; the file name never is, because a cut name is a dead
link and the note would be "covered" again on every later run.

Covered means that a real link names the file (memory_common.link_targets), not that the name
occurs somewhere in the text: a pointer to old-deploy.md says nothing about deploy.md.

Usage:  python3 memory_orphan_cover.py [--dry-run] [--index <MEMORY.md>]
        (no --index = every index this node owns, per memory_scope.py)
        An unknown flag is refused before anything is written: `--dryrun` must not run for real.
Exit:   0 covered / 0 nothing to do, 1 on error.
"""
import io, os, re, sys, subprocess, datetime, contextlib

from memory_common import ToolError, covered_notes, index_lock, link_targets

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_LINE = 150
GENERATED = {"memory-focus-hints.md"}
ARCHIVE_HEAD = ("# Memory Archive (DONE / superseded — moved out of the live index, "
                "never deleted)\n")


def owned_indexes():
    out = subprocess.run([sys.executable, os.path.join(HERE, "memory_scope.py"), "--list"],
                         capture_output=True, text=True)
    return [l for l in out.stdout.splitlines() if l.strip()]


def read(p):
    with io.open(p, encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def frontmatter(txt):
    """-> (name, description). Both may be ''. Tolerant: notes are hand-edited."""
    if not txt.startswith("---"):
        return "", ""
    end = txt.find("\n---", 3)
    if end < 0:
        return "", ""
    head = txt[3:end]
    def field(key):
        m = re.search(r"^%s:\s*(.+?)\s*$" % key, head, re.M)
        if not m:
            return ""
        v = m.group(1).strip()
        if v[:1] in "\"'" and v[-1:] == v[:1]:
            v = v[1:-1]
        return v
    return field("name"), field("description")


def first_body_line(txt):
    body = txt.split("\n---", 1)[-1] if txt.startswith("---") else txt
    for l in body.splitlines():
        l = l.strip().lstrip("#").strip()
        if l and not l.startswith("---"):
            return l
    return ""


def hook_for(path):
    txt = read(path)
    name, desc = frontmatter(txt)
    title = name or os.path.basename(path)[:-3]
    hook = desc or first_body_line(txt)
    hook = re.sub(r"\s+", " ", hook).strip()
    # strip markdown that would break the one-line pointer contract
    hook = hook.replace("[[", "").replace("]]", "").replace("`", "")
    return title, hook


def is_utf8(path):
    """read() replaces bad bytes, and a replaced byte copied into an append-only file stays."""
    try:
        with io.open(path, encoding="utf-8") as f:
            f.read()
        return True
    except UnicodeDecodeError:
        return False


def link_name(fname):
    """The file name as a link target. A name that would not survive as a link (an odd bracket, a
    literal %20) is percent-encoded, or the note would be covered again on every run."""
    if link_targets("[](%s)" % fname) == {fname}:
        return fname
    return "".join("%%%02X" % ord(c) if c in '%#()<>" ' else c for c in fname)


def link_only(title, target):
    """A pointer without a hook. The title gives way; the target is kept whole even over the cap,
    because a long working link beats a short dead one."""
    room = MAX_LINE - len("- [](%s)" % target)
    if len(title) > room:
        title = title[:room - 1].rstrip() + "…" if room >= 2 else ""
    return "- [%s](%s)" % (title, target)


def pointer_line(path):
    fname = os.path.basename(path)
    target = link_name(fname)
    if not is_utf8(path):
        return link_only(fname[:-3] + " (note is not UTF-8, no hook)", target)
    title, hook = hook_for(path)
    prefix = "- [%s](%s) — " % (title, target)
    room = MAX_LINE - len(prefix)
    if room < 12:                      # pathological slug: keep the pointer, drop the hook
        return link_only(title, target)
    if len(hook) > room:
        hook = hook[:room - 1].rstrip() + "…"
    return prefix + hook


def orphans_of(index_path):
    mem_dir = os.path.dirname(index_path)
    covered = covered_notes(mem_dir)
    return sorted(f for f in os.listdir(mem_dir)
                  if f.endswith(".md") and not f.startswith("MEMORY")
                  and ".sync-conflict-" not in f and f not in GENERATED
                  and f not in covered)


def cover(index_path, dry):
    with index_lock(os.path.dirname(index_path)) if not dry else contextlib.nullcontext():
        return cover_locked(index_path, dry)


def cover_locked(index_path, dry):
    mem_dir = os.path.dirname(index_path)
    orph = orphans_of(index_path)
    proj = os.path.basename(os.path.dirname(mem_dir))
    if not orph:
        print("[%s] 0 orphans -- nothing to cover." % proj)
        return 0
    arch_p = os.path.join(mem_dir, "MEMORY-archive.md")
    lines = [pointer_line(os.path.join(mem_dir, f)) for f in orph]
    print("[%s] %d orphan(s) -> pointers in MEMORY-archive.md" % (proj, len(orph)))
    for l in lines[:5]:
        print("    " + l)
    if len(lines) > 5:
        print("    ... and %d more" % (len(lines) - 5))
    if dry:
        return len(orph)           # report the real count; a dry-run that says 0 is a lying preview
    today = datetime.date.today().isoformat()
    # The heading says what happened, so a human reading the archive months later does not
    # mistake coverage for archiving: nothing moved and nothing was deleted, the notes were
    # merely made findable.
    block = ("\n## Covered by a pointer %s (orphans: the file was on disk with nothing "
             "pointing at it — nothing deleted, it just became findable)\n" % today) \
        + "\n".join(lines) + "\n"
    if not os.path.exists(arch_p):
        block = ARCHIVE_HEAD + block
    with io.open(arch_p, "a", encoding="utf-8", newline="\n") as f:
        f.write(block)
    return len(orph)


def main():
    if "--help" in sys.argv or "-h" in sys.argv:
        # --help must answer on any machine: it is the first evidence a reader collects,
        # and a red error here reads as "the tool is broken", not "this node has no index".
        print(__doc__.strip())
        return 0
    dry = "--dry-run" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    if args and (args[0] != "--index" or len(args) != 2):
        print("RED: cannot parse %s. Known: --dry-run, --index <MEMORY.md>, --help. "
              "Nothing was written." % " ".join(args), file=sys.stderr)
        return 1
    if args:
        targets = [os.path.abspath(args[1])]
    else:
        targets = owned_indexes()
    if not targets:
        print("RED: no owned index found (memory_scope.py)", file=sys.stderr)
        return 1
    total = 0
    for t in targets:
        try:
            total += cover(t, dry)
        except (ToolError, OSError) as err:
            print("FAILED: %s" % err, file=sys.stderr)
            return 1
    print(("dry-run: would cover %d" if dry else "covered %d") % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
