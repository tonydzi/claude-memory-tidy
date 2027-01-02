#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_fold.py -- fold a domain of live index lines into a warm sub-index (hub), verbatim.

THE ARCHITECTURE (decision-memory-index-hot-dispatcher-2026-07-04): MEMORY.md is a HOT
DISPATCHER loaded into every session, so its budget is rent paid on every single turn. A domain
with >=3 related live lines belongs in a `hub-*.md` warm sub-index: ONE vocabulary-rich line
stays in the index, the spokes move into the hub. memory_guard.py counts a pointer inside a hub
as coverage, so nothing becomes an orphan and nothing is deleted.

WHY MECHANICAL: the documented failure mode of folding is SUMMARY-GROUNDING -- an LLM rewrites
the spoke hook "while it's in there", and the detail that made the pointer findable evaporates.
This script MOVES BYTES: each spoke line lands in the hub exactly as it was in the index. The
judgement (which slug belongs to which domain) is the model's job and lives in the mapping file;
the transcription is the script's job, and a script does not paraphrase.

TWO MODES
  --map mapping.json   you (or a model) name the notes of each domain. Writes unless --dry-run.
  --section HEADING    no mapping and no model: whole entries leave the named section, from the top,
                       until the index is under budget. For an inbox-like section that outgrew the
                       index before anybody sorted it. They go to one hub per month. Preview unless
                       --apply. Repeat --section to name more, they are used in the order given.

VERIFY built in: before writing, every folded slug must be (a) still a file on disk, (b) present
verbatim in its hub, (c) that hub must have a line in the index, (d) every note the index or that
hub linked to must still be linked from one of them. Any miss -> nothing is written and the run
exits 1 (a fold that loses findability is a FAILED fold). The files are backed up before a write.
Notes named in memory_pins.txt keep their line in the index in both modes.

Usage:  python3 memory_fold.py --index <MEMORY.md> --map <mapping.json> [--dry-run]
        python3 memory_fold.py --index <MEMORY.md> --section "## Inbox" [--newest-first]
                               [--max-bytes N] [--max-lines N] [--hub hub-NAME.md]
                               [--marker HEADING] [--apply]
        --section stops once the index is BELOW both numbers. The defaults are the soft limits of
        memory_guard.py, which asks for a tidy as soon as one of them is reached.
Exit:   0 done or nothing to do / 1 refused or error / 2 a --section preview has work to do
"""
import argparse
import codecs
import contextlib
import datetime
import json
import os
import re
import shutil
import sys
import time

from memory_common import (ArgParser, ToolError, backup_root, link_targets, load_pins, index_lock,
                           utf8_output, write_bytes_atomic)
from memory_guard import MAX_ENTRY, SOFT_BYTES, SOFT_LINES, first_link

MARKER = "## 🗂 Hubs"
HUB_NAME_RE = re.compile(r"hub-[\w.-]+\.md\Z")


class TextFile:
    """A text file with the bytes it had when read, so that a write can keep its line ending and BOM and
    refuse if somebody else changed it meanwhile. A missing file is empty."""

    def __init__(self, path):
        self.path, self.raw = path, None
        if os.path.exists(path):
            with open(path, "rb") as f:
                self.raw = f.read()
        try:
            self.text = (self.raw or b"").decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            raise ToolError("%s is not valid UTF-8" % path)
        # Not splitlines(): that also cuts at U+2028 and similar, and the line would not survive.
        self.lines = self.text.rstrip("\n").split("\n") if self.text.strip() else []
        self.eol = "\r\n" if b"\r\n" in (self.raw or b"") else "\n"
        self.bom = codecs.BOM_UTF8 if (self.raw or b"").startswith(codecs.BOM_UTF8) else b""

    def encode(self, text):
        """Bytes this text will have on disk."""
        return self.bom + text.replace("\n", self.eol).encode("utf-8")

    def unchanged(self):
        """Raise if the file is no longer what we read."""
        now = None
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                now = f.read()
        if now != self.raw:
            raise ToolError("%s changed while this ran; run again" % self.path)

    def write(self, text):
        """Swap in the new text."""
        write_bytes_atomic(self.path, self.encode(text), self.unchanged)


def with_hub_lines(kept, hub_lines, marker):
    """The index lines with one line per hub under the hub heading, creating it when missing.

    A new heading goes before the first section, or to the end of an index without sections: anywhere
    else it would take over the entries that follow it."""
    if not hub_lines:
        return list(kept)
    for i, line in enumerate(kept):
        if line.strip() == marker:
            return kept[:i + 1] + hub_lines + kept[i + 1:]
    at = next((i for i, x in enumerate(kept) if x.startswith("## ")), len(kept))
    gap = [""] if at and kept[at - 1].strip() else []
    return kept[:at] + gap + [marker] + hub_lines + [""] + kept[at:]


def problems_of(index, new_index, hubs, moved):
    """Every way this fold would lose something, as text. Empty = safe to write.

    index: TextFile; hubs: {name: (TextFile, new text)}; moved: {name: [lines]}."""
    out, folder = [], os.path.dirname(index.path)
    before, after = link_targets(index.text), link_targets(new_index)
    for name, (prior, body) in hubs.items():
        have = set(body.split("\n"))
        out += ["spoke not verbatim in %s: %s" % (name, x[:60]) for x in moved[name]
                if x not in have]
        if name not in after:
            out.append("hub %s has no line in the index" % name)
        out += ["folded slug has no file: %s" % first_link(x) for x in moved[name]
                if first_link(x) and not os.path.exists(os.path.join(folder, first_link(x)))]
        before |= link_targets(prior.text)
        after |= link_targets(body)
    return out + ["no pointer left to %s" % x for x in sorted(before - after)]


def not_in_hub(prior, entries):
    """The entries (text, one or more lines) the hub does not hold yet. A run that stopped after
    writing the hub left them in both files, and the next run must not add them again."""
    have = "\n%s\n" % "\n".join(prior.lines)
    return [e for e in entries if "\n%s\n" % e not in have]


def save(index, new_index, hubs):
    """Back up, then hubs first and the index last: a crash in between leaves a line in both
    places, never in neither, and the next run finishes the move (see not_in_hub). A read-only file
    is refused before the first write."""
    for f in [index] + [h for h, _ in hubs.values()]:
        if f.raw is not None and not os.access(os.path.realpath(f.path), os.W_OK):
            raise ToolError("%s is read-only. Nothing written" % f.path)
    keep = os.path.join(backup_root(), "fold-%s-%s-%d" % (
        os.path.basename(os.path.dirname(os.path.dirname(index.path))) or "memory",
        time.strftime("%Y%m%d-%H%M%S"), os.getpid()))
    os.makedirs(keep, exist_ok=True)
    for f in [index] + [h for h, _ in hubs.values()]:
        if f.raw is not None:
            shutil.copy2(f.path, keep)
    index.unchanged()
    for f, body in hubs.values():
        f.write(body)
    index.write(new_index)
    print("written: %d hub file(s) + index" % len(hubs))
    print("backup: %s" % keep)


def refuse(problems):
    """Print why nothing was written."""
    print("RED: fold would lose findability -- nothing written:")
    for p in problems[:8]:
        print("   " + p)
    return 1


# Claude Code startup limits, independent of the guard's configurable tidy budgets.
STARTUP_LINES, STARTUP_BYTES = 200, 25000


def report_startup_growth(index, new_index):
    def line_count(text):
        # Count physical lines, including trailing blank ones, not Unicode separators in notes.
        return text.count("\n") + bool(text and not text.endswith("\n"))

    exceeded = []
    for before, after, limit, unit in (
        (line_count(index.text), line_count(new_index), STARTUP_LINES, "lines"),
        (len(index.raw), len(index.encode(new_index)), STARTUP_BYTES, "UTF-8 bytes"),
    ):
        if after > limit and after > before:
            exceeded.append("%d %s (limit: %d)" % (after, unit, limit))
    if exceeded:
        print("advisory: MEMORY.md would grow to %s. Later entries may not load at session start."
              % "; ".join(exceeded))


def fold_by_map(index, map_path, dry):
    """Move the entries a mapping file names. -> exit code."""
    folder = os.path.dirname(index.path)
    with open(map_path, encoding="utf-8-sig") as f:
        mapping = json.load(f)
    slug_to_hub = {}
    for hub, spec in mapping["hubs"].items():
        if not HUB_NAME_RE.match(hub):
            raise ToolError("--map hub %r must look like hub-NAME.md, or no other tool will count it" % hub)
        for s in spec["slugs"]:
            slug_to_hub[s if s.endswith(".md") else s + ".md"] = hub

    lines, pins = index.lines, load_pins()
    ends = {entry[0]: entry[-1] + 1 for entry in grouped_entries(lines)}
    kept, pinned, matched = [], set(), set()
    entries = {h: [] for h in mapping["hubs"]}
    i = 0
    while i < len(lines):
        slug = first_link(lines[i])
        if not lines[i].lstrip().startswith("-") or slug not in slug_to_hub:
            kept.append(lines[i])
            i += 1
            continue
        end = ends.get(i, i + 1)
        entry = lines[i:end]
        i = end
        slugs = {first_link(line) for line in entry}
        matched.update(slugs)
        protected = pins & slugs
        if protected:
            pinned.update(protected)
            kept.extend(entry)
        else:
            entries[slug_to_hub[slug]].append("\n".join(entry))

    # Check every line, but compare whole entries when retrying an interrupted fold.
    moved = {h: [line for entry in group for line in entry.split("\n")] for h, group in entries.items()}
    print("fold: %d line(s) into %d hub(s)" % (sum(len(v) for v in moved.values()),
                                               sum(1 for v in moved.values() if v)))
    for h, v in moved.items():
        print("  %-42s %d" % (h, len(v)))
    if pinned:
        print("  kept in place: " + ", ".join("%s (pinned)" % s for s in sorted(pinned)))
    unmatched = sorted(set(slug_to_hub) - matched)
    if unmatched:
        print("  note: %d mapped slug(s) had no live line (already folded/archived): %s"
              % (len(unmatched), ", ".join(unmatched[:6])))

    hubs = {}
    for hub, spec in mapping["hubs"].items():
        if not moved[hub]:
            continue
        prior = TextFile(os.path.join(folder, hub))
        head = prior.text or (
            "# %s\n\n> Warm sub-index (hub). NOT auto-loaded — the always-loaded MEMORY.md keeps ONE\n"
            "> line pointing here. Hooks below are VERBATIM from the index; detail lives in each note.\n"
            % spec["title"])
        new = not_in_hub(prior, entries[hub])
        hubs[hub] = (prior, head.rstrip("\n") + "\n\n" + "\n".join(new) + "\n" if new else prior.text)

    # A hub that already has its line keeps it: a second one is a duplicate the guard reports.
    linked = link_targets("\n".join(kept))
    hub_lines = ["- [%s](%s) — %s" % (mapping["hubs"][h]["title"], h, mapping["hubs"][h]["hook"])
                 for h in hubs if h not in linked]
    over = [l for l in hub_lines if len(l) > MAX_ENTRY]
    if over:
        print("RED: hub line over %d chars: %s" % (MAX_ENTRY, over[0]))
        return 1
    # If your index already has a section for hubs, put its exact heading in the mapping as
    # "hub_section_marker"; the match is on the stripped line, so it must be byte-identical.
    out = with_hub_lines(kept, hub_lines, mapping.get("hub_section_marker", MARKER))
    new_index = "\n".join(out).rstrip("\n") + "\n"
    problems = problems_of(index, new_index, hubs, moved)
    if problems:
        return refuse(problems)
    print("index: %d -> %d lines" % (len(lines), len(out)))
    if dry:
        report_startup_growth(index, new_index)
        print("dry-run: nothing written")
        return 0
    if hubs:
        save(index, new_index, hubs)
    return 0


def entries_of(lines, heading):
    """Entries of one section as [[line numbers]], top to bottom. An entry is a list item with a
    link plus the indented lines below it, which would lose their parent if they stayed. The section
    ends at the next `#` or `##` heading, or at one of its own level: `### A` does not include `### B`."""
    level = len(re.match(r"#*", heading.strip()).group(0))
    if not level:
        raise ToolError("--section needs a heading with its # signs, not %r" % heading)
    at = [i for i, x in enumerate(lines) if x.strip() == heading.strip()]
    if len(at) != 1:
        raise ToolError("%s section named %r. Sections: %s" % (
            "more than one" if at else "no", heading,
            ", ".join(repr(x.strip()) for x in lines if re.match(r"#{1,6}\s", x)) or "none"))
    return grouped_entries(lines, at[0] + 1, level)


def grouped_entries(lines, start=0, level=None):
    """Group list items with their indented lines, across the index or within one section."""
    out, blank = [], []
    for i in range(start, len(lines)):
        line = lines[i]
        mark = re.match(r"(#{1,6})\s", line)
        if level is not None and mark and len(mark.group(1)) <= max(2, level):
            break
        if line[:2] in ("- ", "* ", "+ ") and first_link(line):
            out.append([i])
            blank = []
        elif not line.strip():
            blank.append(i)         # belongs to the entry only if an indented line follows
        elif out and out[-1][-1] == i - 1 - len(blank) and line[:1] in " \t":
            out[-1] += blank + [i]
            blank = []
        else:
            blank = []
    return out


def fold_to_budget(index, args):
    """Move entries out of the named sections until the index is under budget. -> exit code."""
    folder, lines = os.path.dirname(index.path), index.lines
    today = datetime.date.today().isoformat()
    name = args.hub or "hub-folded-%s.md" % today[:7]
    if not HUB_NAME_RE.match(name):
        raise ToolError("--hub must look like hub-NAME.md, or no other tool will count it")

    def fits(text):
        """Under both limits, counted the way memory_guard.py counts."""
        used = len([x for x in text.splitlines() if x.strip()])
        return len(index.encode(text)) < args.max_bytes and used < args.max_lines

    def size(text):
        """The same two numbers for people."""
        return "%d bytes / %d lines" % (len(index.encode(text)),
                                        len([x for x in text.splitlines() if x.strip()]))

    queue, stay, pins = [], [], load_pins()
    sections = list(dict.fromkeys(args.section))        # a heading given twice is one section
    for heading in sections:
        found = entries_of(lines, heading)
        for entry in reversed(found) if args.newest_first else found:
            # Nested pointers count too: they leave together with their entry.
            slugs = [s for s in (first_link(lines[i]) for i in entry) if s]
            pinned = [s for s in slugs if s in pins]
            dead = [s for s in slugs if not os.path.exists(os.path.join(folder, s))]
            if pinned:
                stay.append("%s (pinned)" % pinned[0])
            elif dead:
                stay.append("%s (dead pointer, fix it first)" % dead[0])
            else:
                queue.append((heading, entry))
    if fits(index.text):
        print("index: %s, under %d bytes / %d lines -- nothing to fold"
              % (size(index.text), args.max_bytes, args.max_lines))
        return 0

    prior, marker = TextFile(os.path.join(folder, name)), args.marker
    has_line = name in link_targets(index.text)
    hub_line = "- [Folded %s](%s) — unsorted pointers moved out of the index to fit the budget" % (
        today[:7], name)
    gone, new_index = [], index.text
    for item in queue:
        gone.append(item)
        drop = {i for _, entry in gone for i in entry}
        kept = [x for i, x in enumerate(lines) if i not in drop]
        new_index = "\n".join(with_hub_lines(kept, [] if has_line else [hub_line], marker)).rstrip("\n") + "\n"
        if fits(new_index):
            break
    else:
        print("RED: still %s after folding all %d entry(ies) of %s. Nothing written; name another "
              "--section or raise the limit" % (size(new_index), len(queue), ", ".join(sections)))
        return 1

    block, moved = [], []
    for heading in sections:
        # Back in reading order, whichever end they were taken from.
        entries = ["\n".join(lines[i] for i in entry) for h, entry in sorted(gone) if h == heading]
        moved += [x for e in entries for x in e.split("\n")]
        new = not_in_hub(prior, entries)
        if new:
            block += ["", "## From %s, %s" % (heading.lstrip("# ").strip(), today), ""] + new
    head = prior.text or (
        "# Folded from the index\n\n> Not auto-loaded. Lines are verbatim from MEMORY.md, moved when it "
        "was over budget.\n> Sort them into topic hubs when you have time.\n")
    hubs = {name: (prior, head.rstrip("\n") + "\n" + "\n".join(block) + "\n" if block else prior.text)}
    problems = problems_of(index, new_index, hubs, {name: moved})
    if problems:
        return refuse(problems)
    print("fold: %d of %d entry(ies) -> %s" % (len(gone), len(queue) + len(stay), name))
    for line in moved:
        print("  " + line)
    if stay:
        print("  kept in place: " + ", ".join(stay))
    print("index: %s -> %s" % (size(index.text), size(new_index)))
    if not args.apply:
        print("nothing written; add --apply")
        return 2
    save(index, new_index, hubs)
    return 0


def main(argv=None):
    """Parse arguments and run one of the two modes."""
    utf8_output()
    argv = sys.argv[1:] if argv is None else argv
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                   allow_abbrev=False)
    ap.add_argument("--index", required=True, metavar="MEMORY.md")
    ap.add_argument("--map", metavar="mapping.json")
    ap.add_argument("--section", action="append", metavar="HEADING")
    ap.add_argument("--dry-run", action="store_true", help="with --map: write nothing")
    ap.add_argument("--apply", action="store_true", help="with --section: write")
    ap.add_argument("--newest-first", action="store_true",
                    help="new entries are added at the top of the section, so take from the bottom")
    ap.add_argument("--max-bytes", type=int, default=SOFT_BYTES, metavar="N",
                    help="with --section: fold until the index is below N bytes (default %(default)s)")
    ap.add_argument("--max-lines", type=int, default=SOFT_LINES, metavar="N",
                    help="with --section: and below N non-blank lines (default %(default)s)")
    ap.add_argument("--hub", metavar="hub-NAME.md", help="default: hub-folded-YYYY-MM.md")
    ap.add_argument("--marker", default=MARKER, metavar="HEADING",
                    help="with --section: your heading for hub lines, exact (default %(default)r). "
                         "With --map, put hub_section_marker in the mapping")
    args = ap.parse_args(argv)
    if bool(args.map) == bool(args.section):
        ap.error("give either --map or --section")
    if args.apply and args.dry_run:
        ap.error("--apply and --dry-run contradict each other")
    try:
        path = os.path.abspath(args.index)
        writes = not args.dry_run if args.map else args.apply
        # Locked from the first read to the last write. Without it, two runs at once could each check
        # the hub, and the second swap would drop the lines the first one had just moved there.
        with index_lock(os.path.dirname(path)) if writes else contextlib.nullcontext():
            index = TextFile(path)
            if index.raw is None:
                raise ToolError("no such index: %s" % index.path)
            return fold_by_map(index, args.map, args.dry_run) if args.map else fold_to_budget(index, args)
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        print("FAILED: cannot use the mapping %s: %r" % (args.map, err), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
