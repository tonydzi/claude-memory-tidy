# memory_author_stamp.py: which agent and model wrote this note

A note turns out to be wrong. The next question is what else the same model wrote, and the notes do
not say. With two agents in one folder you cannot even tell whose note it is.

This adds the answer to the note's own header at the moment it is written:

```
---
name: refunds
metadata:
  authored_by: claude-code
  authored_model: claude-example-1
  originSessionId: 7f3a
  type: project
---
```

Later you can ask for everything one model wrote:

```
$ python3 memory_author_stamp.py --report ~/.claude/projects/-work-shop/memory
   1  claude-code / claude-example-1: refunds.md
   1  codex / gpt-example-2: deploy.md
   6  unsigned: holiday.md, mail-retries.md, old-deploy.md, stock-sync.md, tax-rounding.md, tone.md
(exit 2)
```

(Invented notes and model names, output of a real run, path shortened.) No machine name, user name or path is stored.

## Set it up

As a Claude Code hook, in `~/.claude/settings.json`:

```json
{"hooks": {"PostToolUse": [{"matcher": "Write|Bash|PowerShell", "hooks": [{"type": "command",
  "timeout": 10, "command": "python3 ~/.claude/scripts/memory_author_stamp.py --hook --apply"}]}]}}
```

From any other agent, or by hand:

```
$ python3 memory_author_stamp.py deploy.md --agent codex --model gpt-example-2
WOULD SIGN deploy.md (nothing written; add --apply)
```

## How it works

* **Write:** the written note is signed.
* **Shell commands:** a note is signed if the command writes it with `>`, `tee`, `Set-Content` or
  `Out-File`, it is in this session's memory folder, and its file was created less than 3 minutes ago.
  A fresh file alone is not enough: `sed -i` replaces the file, so an old note would look new.
  The full path is compared, not just the file name. A relative path starts at the `cwd` of the hook input.
* **The model** comes from the hook input, which carries it from Claude Code 2.1.345 on
  ([hooks documentation](https://code.claude.com/docs/en/hooks), read in December 2026). Without it the
  last model in the transcript is used, for a subagent its own transcript. If there is none, the field
  says `unknown`.
* A note that already names an author (`authored_by` or `author`) is never changed. Editing a note
  does not make you its author.
* The previous bytes go to the backup folder, one file per note, then the header is swapped in one step.
  Every byte outside the added lines stays, including CRLF.

Exit codes: 0 done, 1 error, 2 a preview has work to do or `--report` found unsigned notes. As a hook
it uses only 0 and 1. Claude Code shows 1 as a failed hook and carries on.

## Limits

* It is a note to yourself, not proof. Anyone who can edit the file can edit the field.
* It names the creator. Later editors are not recorded; [memory_vcs.py](memory-vcs.md) shows what changed.
* If a model rewrites a whole note and drops the fields, it becomes the author. If it keeps them, the
  first author stays.
* Most Linux systems do not give Python a creation time, so notes written by shell commands stay
  unsigned there. The Write tool does not depend on it.
* A shell command stays unsigned when its target path is not certain: a variable in it
  (`> "$HOME/..."`), or a relative path in a command that also uses `cd` or `pushd`.
* Notes created by `cp`, `mv` or a script (`python3 make_note.py`) stay unsigned everywhere.
* A note without a header, or with `metadata: {...}` on one line, is left alone. `--report` lists it.
* Old notes stay unsigned. The script does not guess.
* The file changes right after the agent wrote it, so the agent may have to read it again before its
  next edit.

## Undo

Remove the hook. To clean a note, delete the added lines or copy it back from
`author-stamp-PROJECT` in the backup folder (`MEMORY_TIDY_BACKUP`, by default the folder
`memory_tidy.sh` uses).
