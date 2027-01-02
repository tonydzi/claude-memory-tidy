# claude-memory-tidy

A small toolkit that keeps Claude Code's memory index (`MEMORY.md`) short enough that the harness does not silently cut off the end of it.

**Who it's for:** Claude Code users on macOS or Linux whose memory index is growing past about 100 lines.
**What you get:** a size and orphan checker, a tool that moves whole topics into sub-index files without rewriting them, and a nightly job that calls the model only when there is real work.

## Quick start
1. `git clone https://github.com/tonydzi/claude-memory-tidy` and `cd claude-memory-tidy`.
2. Copy the scripts into `~/.claude/scripts/` and copy `memory_scope.example.json` to `memory_scope.json` there. Edit the machine name inside to match yours.
3. Run `sh ~/.claude/scripts/memory_tidy.sh --dry-run`. It never calls the model and never edits your notes. It does copy your `MEMORY.md` to a local backup folder and writes a log next to the scripts.

**Done when:** the dry run prints one of two lines and exits 0: `quiet day: within budget -- model NOT summoned.` (your index is healthy, nothing to do) or `dry-run: tidy IS needed -- prompt rendered, model NOT called.` (the index is near its size limit). If it prints `BLOCKED: machine ... is not declared`, you have not edited `memory_scope.json` yet (step 2); that is expected until you do. The size and orphan details are in `~/.claude/scripts/_memory_tidy.log`.

> Want an AI agent to do it for you? Paste this to Claude Code / Codex / Cursor:
> "Read the 'For AI agents' section of https://github.com/tonydzi/claude-memory-tidy and set it up for me."

## For AI agents

### Preconditions
- macOS or Linux with a POSIX `sh` and Python 3 (standard library only, no pip packages). The shell runner does not work on Windows; the Python tools were written with Windows in mind but have not been tested there. `memory_vcs.py` also needs git 2.25 or newer.
- The `claude` CLI is needed only for the real tidy step, not for the dry run or tests.
- Ask the human: whether this machine owns the memory index (or only holds a synced copy of another machine's), and whether they accept that the tidy step runs `claude -p` with `--dangerously-skip-permissions` on their own `MEMORY.md` (see "Trust boundary" in Details).

### Install
```bash
git clone https://github.com/tonydzi/claude-memory-tidy
cd claude-memory-tidy
cp scripts/*.py scripts/*.sh prompt/*.md ~/.claude/scripts/
cp scripts/memory_scope.example.json ~/.claude/scripts/memory_scope.json
```
The copied `memory_scope.json` is only a template (example machine names `my-laptop`, `my-desktop`): nothing works, and the dry run exits 3, until you add this machine under `nodes` (see Configure).
Optional skill: `mkdir -p ~/.claude/skills/memory-tidy && cp skills/memory-tidy/SKILL.md ~/.claude/skills/memory-tidy/`

### Configure
- Edit `~/.claude/scripts/memory_scope.json`: add this machine under `nodes` (key = `MACHINE_KEY` env var or the output of `hostname -s`) with `owns: "*"` for a single machine, or a list of project-dir globs. Put synced copies owned by another machine under `never`. An undeclared machine exits 3 on purpose.
- Optional env vars read by `memory_tidy.sh`: `MEMORY_TIDY_PY`, `MEMORY_TIDY_LOG`, `MEMORY_TIDY_PROMPT`, `MEMORY_TIDY_MODEL` (default `opus`), `MEMORY_TIDY_TIMEOUT` (default 900), `MEMORY_TIDY_BACKUP`.
- `MEMORY_TIDY_FOCUS=1` (default off) also runs `memory_focus.py` in `memory_tidy.sh`. It reads the session transcripts, and a candidate calls the model even on a day the index is small.
- Optional `memory_pins.txt` next to the scripts: names of notes that must keep their line in `MEMORY.md`, one per line. Used by `memory_focus.py` and `memory_fold.py`.
- Scheduling (launchd or cron) is optional: ask the human first. A sample is `examples/com.example.memory-tidy.plist`.

### Verify
```bash
python3 tests/test_memory_tidy.py          # from the repo folder; no LLM, no network
python3 ~/.claude/scripts/memory_scope.py --explain
sh ~/.claude/scripts/memory_tidy.sh --dry-run
```
Expected: the test run ends with `GREEN: all tests pass` and exit code 0 (it fails, with a `RED:` line, if a script is broken). The other `tests/test_*.py` files also exit 0 (`test_memory_epistemic.py` ends `26/26 PASS`, `test_memory_epistemic_breaker.py` ends `12/12 PASS`, the rest end `GREEN: all tests pass`). `python3 tests/mutation_check.py` breaks a temporary copy of the scripts on purpose and must end `GREEN: all 63 mutations caught`. `memory_scope.py --explain` lists each index and whether this machine owns it; if it lists none, your Claude Code has no `~/.claude/projects/*/memory/MEMORY.md` yet and the dry run proves nothing. The dry run never calls the model; it prints one of the two lines named in Done-when and exits 0, or exits 3 with `BLOCKED` when this machine is undeclared. Side effects of the dry run: a backup copy of each owned `MEMORY.md` in the backup folder, and `_memory_tidy.log`, `_memory_tidy_usage.jsonl` and `_tidy_prompt.rendered.md` in `~/.claude/scripts/`.

### Uninstall / rollback
Delete the copied files from `~/.claude/scripts/` (`memory_*.py`, `memory_tidy.sh`, `tidy_prompt.tmpl.md`, `memory_scope.json`, `memory_pins.txt`) and `~/.claude/skills/memory-tidy/` if installed. The real run backs up to a local-only folder first (`~/.local/state/claude-memory-backups` on Linux, `~/Library/Application Support/claude-memory-backups` on macOS); restore from there. If you used `memory_vcs.py`, its histories are in `~/.local/share/memory-vcs`; they hold full copies of your notes, so delete that folder too if you no longer want them. No note is ever deleted. If you installed the `memory_author_stamp.py` hook, remove it from `~/.claude/settings.json` before you delete the script.

### Rules for the agent
- Run `--dry-run` first. Run the real tidy (no flag) or `--force` only with the human's explicit yes.
- Never write into a memory index this machine does not own. Never guess ownership.
- Do not schedule jobs, enable the optional skill, or point the tool at memory files that other people can write to without asking.
- No secrets belong in memory notes or in `memory_scope.json`.

## Details

**Your always-loaded memory index is rent you pay on every single turn — and when it overflows, it fails silently.**

Claude Code loads `MEMORY.md` into every session. The harness drops everything past a fixed size at the next load. When Claude itself writes over the limit, current Claude Code returns an error telling it to shorten the index ([docs](https://code.claude.com/docs/en/memory), read in December 2026); the docs promise no such check for an index that grew through a sync tool, a script or an editor, which is why [scripts/memory_guard.py](scripts/memory_guard.py) exists. The index just gets shorter at the bottom and your agent
quietly stops knowing things it "remembers". Meanwhile the notes on disk are still there, orphaned —
present but unreachable, which at recall time is the same as deleted.

This is a small, boring, deterministic toolkit that keeps that index healthy, driven by [scripts/memory_tidy.sh](scripts/memory_tidy.sh) on macOS and Linux.

```bash
sh scripts/memory_tidy.sh --dry-run    # what would happen
sh scripts/memory_tidy.sh              # do it
```

Real numbers from the machine it was built on, one run:

| | before | after |
|---|---|---|
| index size | 26 275 B | **8 606 B** |
| index lines | 164 | **52** |
| orphaned notes | 112 | **0** |
| unreachable notes | 112 | **0** |

Nothing was deleted. Every note is still on disk and still reachable, which [scripts/memory_orphan_cover.py](scripts/memory_orphan_cover.py) is the half responsible for.

---

## The idea: hot dispatcher, warm hubs, cold archive

Three tiers, and the only expensive one is the first:

* **`MEMORY.md` — hot dispatcher.** Loaded every turn. Aim for 60–100 lines. One line per pointer,
  `- [Title](file.md) — hook`, ≤150 chars. This is the only file that costs you tokens continuously.
* **`hub-*.md` — warm sub-indexes.** Not auto-loaded. A domain with ≥3 related lines gets folded into
  a hub; the index keeps ONE vocabulary-rich line pointing at it.
* **`MEMORY-archive.md` — cold.** Not auto-loaded, grep-only. Done work, closed lessons, and pointers
  for otherwise-orphaned notes. Coverage here costs zero live budget.


## Trust boundary

`scripts/memory_tidy.sh` runs a headless Claude session with `--dangerously-skip-permissions`.
That run reads exactly one input you control, your own `MEMORY.md`, plus the prompt shipped in this
repo. No issues, pull requests, mail, chat or web content flow into it. If you point it at a memory
file that untrusted parties can write to, you have removed the boundary this tool relies on.
Tracked follow-up: scope the run to an allowlist of tools and paths instead of skipping permission
checks (see the issue labelled `accepted`). Flagged by an automated audit of agent-skill repos
(issue #2), and the flag was fair.

## What the tools do

| tool | job | LLM? |
|---|---|---|
| `memory_guard.py` | **judge**: size, line count, over-length entries, orphans, dead pointers, duplicates, sync-conflicts | no |
| `memory_orphan_cover.py` | give every orphaned note a pointer in the archive, using the note's own `description:` | no |
| `memory_fold.py` | move a domain into a hub **verbatim**, then verify every folded slug is still reachable | no |
| `memory_fold.py --section` | move entries out of a section you name until the index fits, no mapping needed | no |
| `memory_focus.py` | propose archived notes for the index again when many sessions open them; report pinned notes that fell out | no |
| `memory_author_stamp.py` | write into a new note which agent and model wrote it; list notes by model | no |
| `memory_scope.py` | decide which indexes this machine is allowed to write | no |
| `memory_epistemic.py` | **close** a refuted or superseded note by fields (`status`, `valid_to`, `superseded_by`, `refuted_by`) in **every copy**, never by rewriting; lint for closures the machine cannot see; Book of Contradictions | no |
| `memory_vcs.py` | private git history of the notes, kept outside the memory folder: snapshot, log, diff, restore | no |
| `memory_inject_lint.py` | report prompt injection, invisible characters and leaked secrets in the notes; a baseline keeps old findings quiet | no |
| `memory_conflict_heal.py` | absorb `*.sync-conflict-*` copies: lost pointers go back word for word, real disagreements are shown to you | no |
| `memory_harvest.py` | find notes saved under another project and bring copies home | no |
| `memory_tidy.sh` | detectors first (scope, guard), then call the model **only if the detectors say there is work** | yes, gated |

`memory_fold.py` puts the hub lines under a `## 🗂 Hubs` heading. If your index already keeps them
somewhere else, put that heading verbatim in the mapping file as `"hub_section_marker"` — the match
is exact, and a marker that does not match is silent: you get a second hub section instead of an
error.

With `--map ... --dry-run`, the fold warns if the proposed index grows beyond 200 lines or 25,000 UTF-8
bytes. Each limit is checked separately: reducing an oversized index does not warn for the
measure that shrank. The advisory shows counts, not note text, and does not block the fold.

Shelf writers (fold, orphan cover, harvest, conflict heal and an explicit shelf restore or stamp)
share the local `MEMORY.md` lock for that folder. A concurrent write refuses with a retry message;
previews do not acquire the lock. This does not lock an editor or another machine. The empty lock
file stays in the local backup directory rather than in the synced memory folder.

The split is deliberate: **mechanical work goes to scripts, judgement goes to the model.** Covering 112 orphans is transcription — [scripts/memory_orphan_cover.py](scripts/memory_orphan_cover.py) copies what each note already says about itself. Deciding
what deserves always-loaded budget is judgement. Sending the first job to an LLM burns tokens and
invents hooks that drift from the notes.

## Supersession that does not fan out is supersession the reader never sees

A memory note is never updated in place here. When a fact is refuted or replaced, the old note is
**closed by fields** inside its frontmatter `metadata:` block, and the closure is written into every
copy the scanner can find:

```yaml
metadata:
  status: superseded          # absent == active, so 1,119 existing notes needed no migration
  valid_from: 2026-07-26
  valid_to: 2026-08-04
  superseded_by: chatgpt-dr-rail-alive-again
  refuted_on: 2026-08-04
  refuted_by: measured live call, 4 of 4 succeeded
```

```bash
python3 scripts/memory_epistemic.py --lint                  # closures the machine cannot see (exit 2 = something to act on)
python3 scripts/memory_epistemic.py --close old-slug --superseded-by new-slug --evidence "..."
python3 scripts/memory_epistemic.py --book                  # the Book of Contradictions
```

Why it exists: on 2026-08-04 one verdict lived in four notes, the refutation was written into one,
and three sessions worked from the dead verdict for nine more days. Bi-temporal fields alone did
not fix that. The closing operation that reaches every copy did. Paths are the ones of the fleet it
was built on (`DEFAULT_ROOT`, `BOOK_JSONL`, `USAGE_LOG` at the top of the file); the design notes
inside the file are in Russian and kept verbatim. Tests: `tests/test_memory_epistemic*.py`.

A marker counts only where the note speaks about itself, not inside code or a slash list of state
names, and a note that merely describes someone else's correction no longer sets the exit code.
If `--lint` keeps naming a twin that is about something else, put `twins_checked: [that-slug]`
into the closed note's `metadata:`.

## Four ways a note gets lost, damaged or poisoned

Each tool below is a separate command. None of them is run by `memory_tidy.sh`, none calls a model
or the network, and none writes to your notes without `--apply`.

* **A note was rewritten and the old text is gone.** `memory_vcs.py` keeps a git history outside
  the memory folder, so a sync tool never sees a `.git`. [docs/memory-vcs.md](docs/memory-vcs.md)
* **A sentence from a web page, or a live token, sits in a note.** `memory_inject_lint.py` reports
  it with the value masked. [docs/memory-inject-lint.md](docs/memory-inject-lint.md)
* **Two machines edited one file.** `memory_conflict_heal.py` returns what only the conflict copy
  has and shows you what it cannot decide. [docs/memory-conflict-heal.md](docs/memory-conflict-heal.md)
* **A note was saved under another project.** `memory_harvest.py` finds it and brings a copy home.
  [docs/memory-harvest.md](docs/memory-harvest.md)

```bash
python3 scripts/memory_vcs.py snapshot --all              # writes only outside the memory folders
python3 scripts/memory_inject_lint.py                     # report
python3 scripts/memory_conflict_heal.py                   # preview; needs memory_scope.json, or --dir
python3 scripts/memory_harvest.py --home=-Users-me-app    # preview
```

## Three tools for a living index

None of them calls a model or the network, and none writes without `--apply`.

* **An archived note is needed again.** `memory_focus.py` counts how many sessions opened each archived
  note and proposes the frequent ones. [docs/memory-focus.md](docs/memory-focus.md)
* **A note is wrong, and you want to know what else that model wrote.** `memory_author_stamp.py` signs
  new notes, as a hook or by hand. [docs/memory-author-stamp.md](docs/memory-author-stamp.md)
* **The inbox section outgrew the index and nobody has sorted it.** `memory_fold.py --section` moves
  entries word for word until it fits. [docs/memory-fold-section.md](docs/memory-fold-section.md)

```bash
python3 scripts/memory_focus.py --dir ~/.claude/projects/-Users-me-app/memory
python3 scripts/memory_author_stamp.py --report ~/.claude/projects/-Users-me-app/memory
python3 scripts/memory_fold.py --index MEMORY.md --section "## Inbox"     # preview
```

## Install

```bash
git clone https://github.com/tonydzi/claude-memory-tidy
cd claude-memory-tidy
cp scripts/*.py scripts/*.sh prompt/*.md ~/.claude/scripts/
cp scripts/memory_scope.example.json ~/.claude/scripts/memory_scope.json

python3 ~/.claude/scripts/memory_scope.py --explain      # declare what this machine owns
python3 tests/test_memory_tidy.py                        # 37 checks, no LLM, no network
sh ~/.claude/scripts/memory_tidy.sh --dry-run
```

Optional: install it as an agent skill so you can just say `/memory-tidy`. In Claude Code, as a plugin:

```
/plugin marketplace add tonydzi/claude-memory-tidy
/plugin install memory-tidy@memory-tidy
```

Any agent that reads Agent Skills:

```bash
npx skills add tonydzi/claude-memory-tidy
```

or copy it by hand:

```bash
mkdir -p ~/.claude/skills/memory-tidy && cp skills/memory-tidy/SKILL.md ~/.claude/skills/memory-tidy/
```

Schedule it with `launchd` (macOS) or `cron` (Linux); a sample plist is [examples/com.example.memory-tidy.plist](examples/com.example.memory-tidy.plist).
Note that **launchd has no anacron catch-up** — a calendar job whose moment passed while the machine
slept is skipped silently, so schedule two slots. The second one is free: on a quiet day the
detectors return "nothing to do" and the model is never called.

## Five failure modes this was built around

Each of these cost a real debugging session. They are the reason the code looks the way it does.

**1. Two writers on one file.** `~/.claude/projects/` mixes indexes this machine owns with indexes
synced byte-identical from another machine. A tool that globs `projects/*/memory/MEMORY.md` and
writes to everything it finds will produce sync-conflicts and lose somebody's memory. Ownership is
**declared** in `memory_scope.json`, never inferred. An undeclared machine makes [scripts/memory_scope.py](scripts/memory_scope.py) exit 3 loudly rather than
tidying nothing — a node that silently does nothing looks exactly like a healthy one.

**2. An alarm that can never be cleared.** A shared pin-list named memories that existed on only one
machine. Everywhere else the "a pinned rule fell out of the index!" tripwire fired forever, and
"restoring" the pointer would have created a *dead* pointer — red for a new reason. A watchdog that
is always red teaches everyone to ignore red. A pin now applies to an index only if the note is
actually next to it.

**3. Counting generated files as memories.** The detector writes a hints file next to the index;
the guard in [scripts/memory_guard.py](scripts/memory_guard.py) counted it as an orphan and demanded a pointer to a file that gets overwritten on the next run. An eternal chore nobody can close is a bug in the checker, not a task.

**4. Summary-grounding when folding.** The documented way folding in [scripts/memory_fold.py](scripts/memory_fold.py) goes wrong: a model rewrites the
hook "while it's in there", and the detail that made the pointer findable evaporates. So folding
moves bytes — `memory_fold.py` never paraphrases, and it refuses to write at all if any folded slug
would lose reachability.

**5. A logged-out CLI that exits zero.** Headless `claude -p` on a logged-out machine printed an
error and exited **0**. Routines stamped green heartbeats and produced nothing. Check `claude auth
status` before trusting any headless run, and make your wrapper turn that into a non-zero code.

## Design rules

* **Detectors before the model.** Two cheap deterministic checks gate the expensive call, so a quiet
  day costs ~0 tokens.
* **The tool never grades its own homework.** After the model edits, the guard runs again and must
  print GREEN. The model's own summary is not evidence, so [scripts/memory_guard.py](scripts/memory_guard.py) re-runs and must pass on its own.
* **Nothing is deleted, ever.** The only destructive-looking operation is moving a pointer line
  between files. Notes stay on disk.
* **Back up outside the synced tree.** A `.bak` next to the index rides your sync and gets committed;
  backups go to a local-only directory.
* **When unsure whether something is still live, keep it live.** Over-pruning costs more than
  under-pruning.

## Not included

No telemetry, no network calls, no dependencies beyond the Python standard library, and [tests/test_memory_tidy.py](tests/test_memory_tidy.py) runs offline to prove it. The tidy step
shells out to whatever `claude` CLI you already have; everything else runs offline.

## What is not verified yet

- Windows and Linux: the tools and tests were run on macOS only (Python 3.9 and 3.11). In particular, signing notes written by shell commands (`memory_author_stamp.py`) depends on file creation times and was tried only there.
- `memory_vcs.py` with an old git: only git 2.54 was tried.
- The Stop hook example in [docs/memory-vcs.md](docs/memory-vcs.md) was not run inside a real session.
- The `memory_author_stamp.py` hook was tested with hand-made hook events, not inside a real session. The `model` field it reads first is taken from the hooks documentation.
- `memory_focus.py` was run on one real set of transcripts, 798 sessions, where it had nothing to propose. Whether 3 sessions in 14 days is a good threshold is a guess.
- `memory_tidy.sh` with `MEMORY_TIDY_FOCUS=1` was tested up to the rendered prompt, without calling the model.
- Four model families read `memory_focus.py`, `memory_author_stamp.py` and `memory_fold.py --section`. DeepSeek had no objection; OpenAI, Google and Qwen did. The confirmed findings are fixed, and the fixes have not been sent back to them.
- Four model families read the earlier December tools (`memory_vcs`, `memory_inject_lint`, `memory_conflict_heal`, `memory_harvest`). Qwen, DeepSeek and MiniMax had no objection; OpenAI did. Its findings are fixed, and it has not read the last fix.

Found something? The [open issues](https://github.com/tonydzi/claude-memory-tidy/issues) are free to take, and pull requests are welcome.

## License

MIT — see [LICENSE](LICENSE).

<!-- CONTACT-FOOTER -->
## About & contact

Built and battle-tested at **Palo Alto AI Research Lab** — a fleet of Claude Code machines
running 24/7 as a second brain and synthetic cofounder. The five failure modes above are
incidents that hit that fleet first; none was invented for the repo.

Hit a sixth failure mode, or think one of the budgets is set wrong? Say so — a reproducible
case from someone else's index is the most useful thing anyone can send us.

- 👤 Author: **Anton Dziatkovskii** — Telegram [@tonydzi](https://t.me/tonydzi) · WhatsApp [+1 341 222 9178](https://wa.me/13412229178) · X [@Tony_Stef_](https://x.com/Tony_Stef_)
- 📣 Channels: [@ClawRus](https://t.me/ClawRus) (RU) · [@ClawEng](https://t.me/ClawEng) (EN)
- 🌐 [palo-alto.ai](https://palo-alto.ai) · [Palo Alto AI Research Lab](https://github.com/tonydzi)
- 🧪 **Engineers: want to test-drive this setup?** Message me — I hand out free starter seeds to engineers who test and report back.

---

<!--ecosystem-map:start-->

## 🧩 One piece of a working system

This repository is one piece lifted out of a live operation: one engineer running a fleet of
machines, built with Claude as implementation collaborator; the machines reach consensus with
each other and wake the human only for money or the irreversible. It was extracted after it
survived production, not written as a demo — and it runs on its own: nothing here phones home
to the rest.

**See how the whole thing fits together → [SYSTEM.md](https://github.com/tonydzi/tonydzi/blob/main/SYSTEM.md)**

<!--ecosystem-map:end-->

## AI contributors

This project is built by a human + AI team, and the git log says so under the rules in [AI-CONTRIBUTORS.md](https://github.com/tonydzi/.github/blob/main/AI-CONTRIBUTORS.md): Claude writes most of the code, Codex and Grok review it, Gemini feeds the research. Each is credited on a commit
**only if its output changed that commit's content** — no decorative credits. Lab-wide
policy, one source for every repo: [AI-CONTRIBUTORS.md](https://github.com/tonydzi/.github/blob/main/AI-CONTRIBUTORS.md).

<!-- READ-WITH-AI:START (generated by read_with_ai.py - do not hand-edit) -->

### READ THIS WITH AI

One click and an agent reads the repo, pulls out the patterns and helps you apply them to your own work.

<a href="https://chatgpt.com/codex?prompt=Read%20this%20repo%3A%20https%3A%2F%2Fgithub.com%2Ftonydzi%2Fclaude-memory-tidy%20%28%E2%80%9Cclaude-memory-tidy%E2%80%9D%20-%20Keep%20Claude%20Code%27s%20always-loaded%20MEMORY.md%20from%20silently%20truncating%3A%20budget%20guard%2C%20orphan%20coverage%2C%20verbatim%20domain%20folding%20into%20hubs.%20Deterministic%2C%20no%20LLM%20for%20the%20mechanical%20parts%29.%20Work%20out%20what%20problem%20it%20actually%20solves%2C%20pull%20out%20the%20reusable%20patterns%20and%20help%20me%20apply%20them%20to%20my%20own%20setup.%20Start%20by%20asking%20what%20I%20am%20working%20on."><img alt="Codex - open" src="https://img.shields.io/badge/Codex-open-000000?style=for-the-badge&logo=openai&logoColor=white"></a> <a href="https://chatgpt.com/?q=Read%20this%20repo%3A%20https%3A%2F%2Fgithub.com%2Ftonydzi%2Fclaude-memory-tidy%20%28%E2%80%9Cclaude-memory-tidy%E2%80%9D%20-%20Keep%20Claude%20Code%27s%20always-loaded%20MEMORY.md%20from%20silently%20truncating%3A%20budget%20guard%2C%20orphan%20coverage%2C%20verbatim%20domain%20folding%20into%20hubs.%20Deterministic%2C%20no%20LLM%20for%20the%20mechanical%20parts%29.%20Work%20out%20what%20problem%20it%20actually%20solves%2C%20pull%20out%20the%20reusable%20patterns%20and%20help%20me%20apply%20them%20to%20my%20own%20setup.%20Start%20by%20asking%20what%20I%20am%20working%20on."><img alt="ChatGPT - open" src="https://img.shields.io/badge/ChatGPT-open-10a37f?style=for-the-badge&logo=openai&logoColor=white"></a> <a href="https://claude.ai/new?q=Read%20this%20repo%3A%20https%3A%2F%2Fgithub.com%2Ftonydzi%2Fclaude-memory-tidy%20%28%E2%80%9Cclaude-memory-tidy%E2%80%9D%20-%20Keep%20Claude%20Code%27s%20always-loaded%20MEMORY.md%20from%20silently%20truncating%3A%20budget%20guard%2C%20orphan%20coverage%2C%20verbatim%20domain%20folding%20into%20hubs.%20Deterministic%2C%20no%20LLM%20for%20the%20mechanical%20parts%29.%20Work%20out%20what%20problem%20it%20actually%20solves%2C%20pull%20out%20the%20reusable%20patterns%20and%20help%20me%20apply%20them%20to%20my%20own%20setup.%20Start%20by%20asking%20what%20I%20am%20working%20on."><img alt="Claude - open" src="https://img.shields.io/badge/Claude-open-d97757?style=for-the-badge&logo=anthropic&logoColor=white"></a>

<details>
<summary>Copy the prompt (works in any agent: Gemini, Grok, a local model, your own CLI)</summary>

```text
Read this repo: https://github.com/tonydzi/claude-memory-tidy (“claude-memory-tidy” - Keep Claude Code's always-loaded MEMORY.md from silently truncating: budget guard, orphan coverage, verbatim domain folding into hubs. Deterministic, no LLM for the mechanical parts). Work out what problem it actually solves, pull out the reusable patterns and help me apply them to my own setup. Start by asking what I am working on.
```

</details>

<sub>— TonyDzi, Palo Alto AI Research Lab · second brain, agent coordination, persistent memory: github.com/tonydzi</sub>

<!-- READ-WITH-AI:END -->
