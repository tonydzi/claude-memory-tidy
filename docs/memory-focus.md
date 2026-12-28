# memory_focus.py: archived notes that are in use again

Tidying moves pointers in one direction, out of `MEMORY.md`. A note archived in spring can be the
one every session needs in autumn. Your agent then has to find it by searching, each time, and the
index keeps lines that nobody opens.

Claude Code writes a transcript of every session next to the memory folder. This script counts how
many different sessions opened each archived note and proposes the frequent ones.

```
$ python3 memory_focus.py --dir ~/.claude/projects/-work-shop/memory
[-work-shop] 5 session(s) read, 5 opened a note, 0 ignored as a sweep over 20 notes
## Archived, but opened by 3 or more sessions in 14 days
5 sessions, last 2026-12-26
  - [Deploy order](deploy.md) — database first, then the web servers
The index has 311 of 20000 bytes and 8 of 135 lines: all of them fit.
Opened often, but marked refuted or superseded, so not proposed: old-deploy.md (3 sessions)
(exit 2)
```

(Invented notes and sessions, output of a real run, path shortened.) To accept a proposal, move the printed line from
`MEMORY-archive.md` to `MEMORY.md`. The script never edits either file.

## How it works

* "Opened" is a Read of the note, or a shell command that contains its full path. Being the target of
  `>` does not count, and neither does text in the chat.
* Sessions are counted, not reads: one session that opens a note ten times is one. Subagents belong to
  their parent session.
* A session that opened more than 20 notes is ignored. That is a cleanup walking the folder.
* `--days` and `--min-sessions` change the threshold (14 and 3).
* `--apply` writes two generated files into the memory folder: `memory-focus-hints.md`, which the
  tidy prompt reads, and `_memory_focus.json`, which remembers when a pointer left the index. Only
  sessions after that moment count, so a note you archived today does not come back tomorrow because
  of last week. This protection exists only if you use `--apply` regularly.

**Pins.** Put note names into `memory_pins.txt` next to the scripts, one per line. A pinned note
without a line in `MEMORY.md` is reported, and `memory_fold.py` never moves it. A pin whose
note is not in the folder is ignored.

**In the nightly job.** Set `MEMORY_TIDY_FOCUS=1` and `memory_tidy.sh` runs this first. A candidate or
a missing pin then calls the model even when the index is small, every night until it is settled. It is
off by default for that reason.

Exit codes: 0 nothing to propose, 2 candidates or missing pins, 1 error. No transcripts in the window
is an error too, because nothing is known then. So is a folder that is not called `memory`. An unreadable transcript is named and the old hints
file is kept.

## Limits

* It sees notes that were opened. A note that nobody can find, because its pointer is gone, is not
  opened either and will not show up here.
* Relative paths (`cd memory && cat deploy.md`), names with a space in a shell command, `grep` over the folder and other agents' logs are
  not counted. A command that changes or deletes a note by its full path is.
* Only this project's transcripts. Worktrees and subfolders keep theirs elsewhere: `--all-projects`
  reads everything and takes longer. One run over 798 sessions took 21 seconds.
* It knows only the transcripts that are still on disk.
* The transcript format is not a documented interface. If it changes, the first output line will show
  sessions read and 0 that opened a note.

## Undo

Delete `memory-focus-hints.md` and `_memory_focus.json`. Nothing else was written.
