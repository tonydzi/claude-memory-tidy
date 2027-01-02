# Changelog

## Unreleased

### Added
- `memory_vcs.py`: git history of a memory folder, kept outside that folder. [docs](docs/memory-vcs.md)
- `memory_inject_lint.py`: reports prompt injection, invisible characters and secrets in notes. [docs](docs/memory-inject-lint.md)
- `memory_conflict_heal.py`: absorbs sync-conflict copies without losing a line. [docs](docs/memory-conflict-heal.md)
- `memory_harvest.py`: brings home notes saved under another project. [docs](docs/memory-harvest.md)
- `memory_focus.py`: proposes archived notes for the index again when many sessions open them. `memory_tidy.sh`
  runs it only with `MEMORY_TIDY_FOCUS=1`. [docs](docs/memory-focus.md)
- `memory_author_stamp.py`: writes the agent and model into a new note, lists notes by model. [docs](docs/memory-author-stamp.md)
- `memory_fold.py --section`: moves entries out of a section until the index fits, without a mapping. [docs](docs/memory-fold-section.md)
- `memory_epistemic.py`: `twins_checked: [slug]` in a closed note silences a twin you have read.
- `tests/mutation_check.py`: breaks a copy of the scripts on purpose and expects the tests to fail.

### Changed
- The scripts now share `memory_common.py`. When updating, copy it along with the others.
- `memory_epistemic.py --lint` exits 2 only when there is something to act on. Correction notes are
  listed as FYI and no longer set the exit code. The `--json` report gains `actionable` and `reference`.
- `memory_fold.py --map` backs up the files it changes and prints where.
- A note is covered only by a real link to its exact file name. A bare mention of the name does not
  count any more, so the guard may report orphans it used to miss.

### Fixed
- All shelf writers now share the fold lock to prevent lost index entries (Murtuza Chawala).
- `memory_vcs.py snapshot --all` and `memory_harvest.py`: one locked folder or note is named and no longer
  stops the rest. Exit code 1.
- `memory_fold.py`: a note with a capital letter in its file name was not folded.
- `memory_fold.py`: folding into a hub that already had its line added a second one.
- `memory_fold.py`: a new hub heading could land inside the first section and take over its entries.
- `memory_fold.py`: a typo such as `--dryrun` ran for real. Unknown flags are now refused.
- `memory_fold.py`: CRLF files were rewritten with LF, and a BOM was dropped.
- `memory_fold.py`: a read-only index was noticed only after the hub had been written.
- `memory_fold.py`: two runs at the same time could lose the lines one of them had just moved.
- `memory_fold.py`: if the index could not be replaced after the hub was written, the next run added the
  same lines to the hub again.
- `memory_fold.py --map` moved notes named in `memory_pins.txt`.
- `memory_tidy.sh`: a detector that failed was logged as a quiet day with exit code 0. Now it is exit code 1.
- The tidy prompt told the model to run a focus command that was not shipped. It now names it or says to skip it.
- Guard and orphan coverer: a pointer to `old-deploy.md` also "covered" `deploy.md`.
- Guard: dead pointers and duplicates with capital letters in the file name were not seen.
- Guard: a note whose only pointer sits in a conflict copy is now named before you delete the copy.
- Orphan coverer: a very long file name was cut, which made a dead link and a new line on every run.
- Orphan coverer: a file name with `%20` or an unpaired bracket gets an encoded link that works.
- Orphan coverer: a typo such as `--dryrun` ran for real. Unknown flags are now refused.
- Orphan coverer: a note that is not UTF-8 left garbage characters in the archive.
- `memory_epistemic.py --lint`: marker words inside code or in a slash list of state names, and a
  no-entry sign next to a date, were read as "this note is refuted". The note named in
  `superseded_by` was reported as an open twin.
- `test_memory_epistemic_breaker.py` failed on a machine without PyYAML.
