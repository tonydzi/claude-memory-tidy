#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_conflict_heal.py -- absorb sync-conflict copies without losing a line.

WHY. When two machines edit one file, Syncthing keeps one version and renames the other to
`note.sync-conflict-20260102-030405-ABCDEFG.md`. The guard reports such copies, but reporting is
not merging: pointers that exist only in the copy are pointers your agent no longer sees.

What it does with each copy (nothing is written without --apply):
  the original is missing        -> the newest copy is put back under the original name
  copy of an index (MEMORY.md, the archive, a hub)
                                 -> pointer lines no index has are appended, word for word
  copy of a note, all its lines are in the original
                                 -> ABSORBED, there is nothing to merge
  copy of a note with other lines-> NEEDS YOU: prints the lines only the copy has. Choosing
                                    between two versions of a statement is judgement, not merging.

Copies are never deleted. --retire (with --apply) moves the absorbed ones out of the memory
folder into the backup folder, so the guard can turn green.

Usage: memory_conflict_heal.py [--dir MEMORY_DIR] [--apply] [--retire]
       (no --dir = every folder this machine owns, per memory_scope.py)
Backups: the folder printed at the end (env MEMORY_TIDY_BACKUP changes it).
Exit: 0 nothing left to do / 2 something is waiting (a preview with work, or NEEDS YOU) / 1 error.
"""
import argparse
import contextlib
import os
import re
import shutil
import sys
import time

from memory_common import (SHELVES, ArgParser, ToolError, append_lines_locked, backup_root,
                           covered_notes, index_lock, link_targets, owned_dirs, utf8_output)

CONFLICT_RE = re.compile(r"^(?P<stem>.+?)\.sync-conflict-(?P<stamp>\d{8}-\d{6})[^.]*\.md$")
SHOW = 8        # lines of a disputed copy to print


def find_copies(folder):
    """{original name: [conflict file names, newest first]} for the top level of the folder."""
    out = {}
    for name in os.listdir(folder):
        m = CONFLICT_RE.match(name)
        if m and os.path.isfile(os.path.join(folder, name)):
            out.setdefault(m.group("stem") + ".md", []).append((m.group("stamp"), name))
    return {k: [n for _, n in sorted(v, reverse=True)] for k, v in sorted(out.items())}


def text_lines(path):
    """Non-blank lines, compared without trailing blanks. Undecodable bytes are refused: a copy
    judged on replacement characters could look absorbed when it is not."""
    with open(path, "rb") as f:
        try:
            text = f.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ToolError("%s is not valid UTF-8" % os.path.basename(path))
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def is_pointer(line):
    """An index entry: a list item that links to at least one sibling note."""
    return line.lstrip()[:2] in ("- ", "* ", "+ ") and bool(link_targets(line))


def is_index(name):
    """Files made of pointers; everything else is a note made of statements."""
    return name in SHELVES or name.startswith("hub-")


class Healer:
    """Works through one memory folder. `apply` decides between a preview and a write."""

    def __init__(self, folder, apply, retire):
        self.folder, self.apply, self.retire = folder, apply, retire
        self.coming = set()         # notes a preview would put back: pointers to them are fine
        self.waiting = 0            # things a human or a run with --apply still has to do
        label = os.path.basename(os.path.dirname(folder)) or "memory"
        self.backup = os.path.join(backup_root(), "conflicts-%s-%s-%d" % (
            label, time.strftime("%Y%m%d-%H%M%S"), os.getpid()))
        self.backed_up = False

    def path(self, name):
        """Full path of a file in the folder."""
        return os.path.join(self.folder, name)

    def keep(self, name, move=False):
        """Put a file into the backup folder before it changes, or move it there for good."""
        os.makedirs(self.backup, exist_ok=True)
        if os.path.exists(os.path.join(self.backup, name)):
            return      # the first copy is the untouched one; a second merge must not replace it
        (shutil.move if move else shutil.copy2)(self.path(name), os.path.join(self.backup, name))
        self.backed_up = True

    def put_back(self, original, copies):
        """The original vanished: the newest copy becomes it again. Never overwrites a file."""
        print("  RESTORE   %s <- %s" % (original, copies[0]))
        if not self.apply:
            self.waiting += 1
            self.coming.add(original)
            return False
        with open(self.path(copies[0]), "rb") as src, open(self.path(original), "xb") as dst:
            shutil.copyfileobj(src, dst)
        return True

    def merge_index(self, original, copy):
        """Append the pointers no shelf has. -> True when the copy holds nothing else unique."""
        lines = text_lines(self.path(copy))
        have = set(text_lines(self.path(original)))
        covered = covered_notes(self.folder)
        add, dead, variants, prose = [], [], 0, []
        for line in lines:
            if line in have:
                continue
            if not is_pointer(line):
                prose.append(line)
                continue
            missing = link_targets(line) - covered
            if not missing:
                variants += 1       # same note, other wording: the live wording stays
            elif any(t in self.coming or os.path.isfile(self.path(t)) for t in missing):
                add.append(line)
                covered |= link_targets(line)
            else:
                dead.append(line)   # its note does not exist here: a pointer to it would be dead
        for line in add:
            print("  ADD LINE  %s: %s" % (original, line.strip()[:110]))
        for line in dead:
            print("  NEEDS YOU %s: the note behind this line is not on disk: %s"
                  % (copy, line.strip()[:110]))
        for line in prose[:SHOW]:
            print("  NEEDS YOU %s: line only in the copy: %s" % (copy, line.strip()[:110]))
        if len(prose) > SHOW:
            print("  NEEDS YOU %s: and %d more such lines" % (copy, len(prose) - SHOW))
        if variants:
            print("  NOTE      %s: %d entry(ies) differ only in wording, live text kept"
                  % (copy, variants))
        self.waiting += len(dead) + len(prose)
        if add and self.apply:
            self.keep(original)
            append_lines_locked(self.path(original), add)
        elif add:
            self.waiting += 1
        return not dead and not prose

    def compare_note(self, original, copy):
        """-> True when every line of the copy is already in the original."""
        have = set(text_lines(self.path(original)))
        only = [line for line in text_lines(self.path(copy)) if line not in have]
        for line in only[:SHOW]:
            print("  NEEDS YOU %s: line only in the copy: %s" % (copy, line.strip()[:110]))
        if len(only) > SHOW:
            print("  NEEDS YOU %s: and %d more such lines" % (copy, len(only) - SHOW))
        self.waiting += len(only)
        return not only

    def run(self):
        """Handle every conflict copy of the folder and return how much is still waiting."""
        with index_lock(self.folder) if self.apply else contextlib.nullcontext():
            return self.run_locked()

    def run_locked(self):
        """Resolve conflicts while holding the shared fold lock for apply."""
        groups = find_copies(self.folder)
        print("[%s] %d conflict copy(ies)" % (self.folder, sum(map(len, groups.values()))))
        # Notes come back before indexes are merged, or their pointers would look dead.
        for original in sorted(groups, key=is_index):
            copies = groups[original]
            try:
                if not os.path.lexists(self.path(original)) and not self.put_back(original, copies):
                    continue
                for copy in copies:
                    merge = self.merge_index if is_index(original) else self.compare_note
                    if not merge(original, copy):
                        continue
                    if self.retire and self.apply:
                        self.keep(copy, move=True)
                        print("  RETIRED   %s" % copy)
                    else:
                        print("  ABSORBED  %s: %s" % (copy, "its lines and pointers are in the live files"
                              if self.apply else "nothing in it needs your judgement"))
            except (ToolError, OSError) as err:
                self.waiting += 1
                print("  NEEDS YOU %s: %s" % (original, err))
        if self.backed_up:
            print("  backup: %s" % self.backup)
        return self.waiting


def main(argv=None):
    """Parse arguments, walk the folders, translate the leftovers into an exit code."""
    utf8_output()
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="one memory folder instead of all owned ones")
    ap.add_argument("--apply", action="store_true", help="write; without it only a preview")
    ap.add_argument("--retire", action="store_true",
                    help="with --apply: move absorbed copies into the backup folder")
    args = ap.parse_args(argv)
    if args.retire and not args.apply:
        ap.error("--retire needs --apply")
    try:
        folders = [os.path.abspath(os.path.expanduser(args.dir))] if args.dir else owned_dirs()
        for folder in folders:
            if not os.path.isdir(folder):
                raise ToolError("no such folder: %s" % folder)
        waiting = sum([Healer(folder, args.apply, args.retire).run() for folder in folders])
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
        return 1
    if waiting:
        print("%d item(s) waiting%s" % (waiting, "" if args.apply else
                                        " (preview only, nothing written; add --apply)"))
        return 2
    print("nothing left to do")
    return 0


if __name__ == "__main__":
    sys.exit(main())
