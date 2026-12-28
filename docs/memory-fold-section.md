# memory_fold.py --section: bring an overgrown index under budget without a model

`memory_fold.py --map` moves topics into hubs, but somebody has to write the mapping first. Meanwhile
an inbox section grows by ten lines a day, and everything past the size limit is not loaded at all.

This mode needs only the name of the section that may shrink:

```
$ python3 memory_fold.py --index MEMORY.md --section "## Inbox" --max-lines 10
fold: 3 of 6 entry(ies) -> hub-folded-2026-12.md
  - [Refunds](refunds.md) — ask finance first
  - [Stock sync](stock-sync.md) — runs at 02:00, do not restart it
  - [Tax rounding](tax-rounding.md) — round per line, not per order
index: 416 bytes / 10 lines -> 354 bytes / 9 lines
nothing written; add --apply
(exit 2)
```

(Invented notes, output of a real run, path shortened.) After `--apply` the index has one line for the three:

```
## 🗂 Hubs
- [Folded 2026-12](hub-folded-2026-12.md) — unsorted pointers moved out of the index to fit the budget
```

## How it works

* Entries leave from the top of the section, only as many as needed. If you add new ones at the top,
  use `--newest-first` and they leave from the bottom.
* It folds until the index is below `--max-bytes` (default 15000) and below `--max-lines` (default 110,
  blank lines not counted). Below, not equal: these are the soft limits of `memory_guard.py`, and
  its `--soft` check asks for a tidy as soon as one of them is reached.
* The hub line goes under `## 🗂 Hubs`. If your index has its own heading for hubs, give it exactly
  with `--marker "## My hubs"`. With `--map` the same setting is `hub_section_marker` in the mapping.
* The section ends at the next `#` or `##` heading; a `###` section also ends at the next `###`.
* Lines are moved word for word, together with anything indented below them. Hooks are never
  shortened: a hook cut in the middle no longer says what the note is for.
* One hub per month, or the one you name with `--hub`. Several `--section` are used in the given order.
* Notes in `memory_pins.txt` (one name per line, next to the scripts) stay in the index, with `--map` too. So does a
  pointer whose note is missing; both are named. A pointer nested under an entry keeps the entry with it.
* Before writing, every note the index or the hub linked to must still be linked from one of them.
  Otherwise nothing is written. A read-only index or hub is refused before the first write. The hub is written first, so a crash leaves a line in both files and
  never in neither. Run it again to finish: an entry the hub already has is not added twice. A second run on the same index at the same time is refused with exit code 1. An
  editor or another machine that saves in the same instant is not covered.

Exit codes: 0 done or nothing to do, 1 refused or error, 2 the preview has work to do.

## Limits

* The hub is a drawer, not a topic. Its index line says little about what is inside, so the agent finds
  those notes less easily. Sort it with `--map` when you have time.
* The hub line and its heading take space, so folding one or two entries can gain nothing.
* It does not decide which section matters less. You do.
* A file with mixed line endings gets one kind.

## Undo

The printed backup folder holds the index and the hub as they were. Copy them back. If the hub was new,
delete it.
