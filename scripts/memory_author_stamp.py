#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_author_stamp.py -- write into each new memory note which agent and model wrote it.

WHY. Notes outlive the model that wrote them. When one turns out wrong, the next question is "what
else did that model write?", and a note does not say. If several agents share the folder, you cannot
even tell whose note it is.

It adds fields to the note's own `metadata:` block and changes nothing else:
    metadata:
      authored_by: claude-code
      authored_model: claude-example-1
      originSessionId: 7f3a...          (hook only, and only if the note has none)
No machine name, user name or path is written.

Three ways to run it:
  --hook [--apply]              as a Claude Code PostToolUse hook; reads the hook's JSON on stdin
  NOTE --agent A --model M [--apply]    by hand, or from any other agent that writes notes
  --report MEMORY_FOLDER        who wrote what: a count per agent and model, unsigned notes named

The hook handles two cases. Write: the written file. Bash and PowerShell: a note that the command
writes with `>`, `tee`, Set-Content or Out-File, in this session's own memory folder, whose file was
CREATED less than 3 minutes ago. Both conditions are needed: `sed -i` replaces the file, so an old
note it edited has a new creation time. The full target path must be known: a path with a variable
in it, or a relative path in a command that changes the folder, is not signed. Where
the system does not report a creation time (most Linux setups) shell-written notes stay unsigned,
because guessing from the change time would sign an old note with the name of whoever last edited it.

The model comes from the hook input. Older Claude Code versions do not send it; then the last model
named in the transcript is used, and if there is none the field says `unknown`.

A note that already names an author is never changed. A note without a frontmatter block, or
with its metadata on one line, is left alone and reported. Without --apply nothing is written. With it, the note's previous bytes go to the
backup folder first.
Exit: 0 done or nothing to do / 1 error / 2 --report found unsigned notes, or a preview has work to do.
In --hook mode only 0 and 1 are used: Claude Code shows 1 as a failed hook and carries on.
"""
import argparse
import contextlib
import json
import os
import re
import shutil
import sys
import time

from memory_common import (ArgParser, ToolError, backup_root, index_lock, is_shelf_name,
                           utf8_output, write_bytes_atomic)
from memory_harvest import is_record

FRONT_RE = re.compile(r"\A(\ufeff?---[ \t]*\r?\n)(?!---[ \t]*\r?\n)(.*?)(\r?\n---[ \t]*(?:\r?\n|\Z))", re.S)
FIELD_RE = re.compile(r"^\s*(authored_by|author|authored_model|originSessionId):[ \t]*(\S.*?)\s*$", re.M)
VALUE_RE = re.compile(r"[A-Za-z0-9](?:[\w.:/@+\[\]-]{0,98}[\w\]])?\Z")   # safe as a bare YAML value
# The target of a write: `> file`, `tee file`, `Set-Content [-Path] file`. Not `>>`, not `tee -a`.
TARGET_RE = re.compile(
    r"(?:(?<!>)>\|?|\btee\b|\b(?:Set-Content|Out-File)\b(?:[ \t]+-(?:Literal|File)?Path\b)?)[ \t]*"
    r"((?:\"[^\"\n]*\"|'[^'\n]*'|\\.|[^\s\"'`;|&<>()\\])+)", re.I)
FRESH = 180             # seconds: a note created by the command that has just finished
# After any of these a relative path no longer starts at the folder named in the hook input.
MOVES_RE = re.compile(r"\b(?:cd|chdir|pushd|popd|sl|(?:Set|Push|Pop)-Location)\b", re.I)
TAIL = 512 * 1024       # bytes of transcript to look through for the model


def fields_of(text):
    """Author fields of a note as a dict, or None when it has no frontmatter block."""
    m = FRONT_RE.match(text)
    return None if m is None else {k: v.strip("\"'") for k, v in FIELD_RE.findall(m.group(2))}


def signed_text(text, new_fields):
    """The note with the fields put first in `metadata:`. The block is created if missing. None when
    the metadata is written on one line, as in `metadata: {}`."""
    m = FRONT_RE.match(text)
    # Split at \n only and carry \r along: in a file with mixed line endings every old line keeps its own.
    cr = "\r" if m.group(1).endswith("\r\n") else ""
    lines = m.group(2).split("\n")
    lines[-1] += cr
    at = next((i for i, x in enumerate(lines) if x.startswith("metadata:")), None)
    if at is not None and lines[at].split("#")[0].strip() != "metadata:":
        return None
    indent = "  "
    if at is None:
        lines.append("metadata:" + cr)
        at = len(lines) - 1
    else:
        below = next((x for x in lines[at + 1:] if x.strip()), "")
        indent = re.match(r"[ \t]*", below).group(0) or indent
    lines[at + 1:at + 1] = ["%s%s: %s%s" % (indent, k, v, cr) for k, v in new_fields]
    body = "\n".join(lines)
    return text[:m.start(2)] + (body[:-1] if cr else body) + text[m.end(2):]


def stamp(path, agent, model, session, apply):
    """Sign one note. -> what happened, as a short word. Raises ToolError with the reason."""
    folder, name = os.path.split(os.path.abspath(path))
    with index_lock(folder) if apply and is_shelf_name(name) else contextlib.nullcontext():
        return stamp_locked(path, agent, model, session, apply)


def stamp_locked(path, agent, model, session, apply):
    for value in (agent, model) + ((session,) if session else ()):
        if not VALUE_RE.match(value):
            raise ToolError("%r is not usable as a field value" % value)
    with open(path, "rb") as f:
        before = f.read()
    try:
        text = before.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("%s is not valid UTF-8" % path)
    have = fields_of(text)
    if have is None:
        return "NO FRONTMATTER"
    if have.get("authored_by") or have.get("author"):
        return "HAS AUTHOR"
    new = [("authored_by", agent)]
    for key, value in (("authored_model", model), ("originSessionId", session)):
        if value and not have.get(key):         # the same key twice is broken YAML
            new.append((key, value))
    after = signed_text(text, new)
    if after is None:
        return "METADATA ON ONE LINE"
    after = after.encode("utf-8")
    if not apply:
        return "WOULD SIGN"

    def unchanged():
        """Refuse when somebody saved the note between our read and the swap."""
        with open(path, "rb") as f:
            if f.read() != before:
                raise ToolError("%s changed while this ran, not signed" % path)

    project = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(path))))
    keep = os.path.join(backup_root(), "author-stamp-" + project)
    os.makedirs(keep, exist_ok=True)
    saved = os.path.join(keep, os.path.basename(path))
    shutil.copyfile(path, saved)
    os.chmod(saved, os.stat(path).st_mode & 0o777 | 0o600)      # as private as the note, but writable
    write_bytes_atomic(path, after, unchanged)
    return "SIGNED"


def is_note(path):
    """A topic note in a memory folder. A folder merely called `memory` inside a source tree is
    not one: it needs a MEMORY.md, or the place Claude Code gives it (projects/NAME/memory)."""
    folder, name = os.path.split(os.path.abspath(path))
    up = os.path.dirname(folder)
    return (os.path.basename(folder) == "memory" and is_record(folder, name)
            and (os.path.isfile(os.path.join(folder, "MEMORY.md"))
                 or os.path.basename(os.path.dirname(up)) == "projects"))


def born(path):
    """Creation time, or None where the system does not tell."""
    st = os.stat(path)
    return getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else None)


def shell_targets(command, cwd):
    """Full paths the command writes to. A path that cannot be known for sure is left out."""
    out = set()
    for raw in TARGET_RE.findall(command):
        path = re.sub(r"\\(?=\s)|[\"']", "", raw)
        if raw.startswith("~/"):
            path = os.path.expanduser(path)
        elif not os.path.isabs(path):
            if not os.path.isabs(cwd) or MOVES_RE.search(command):
                continue
            path = os.path.join(cwd, path)
        if "$" not in path:
            out.add(path)
    return sorted(out)


def hook_targets(data):
    """Notes that the tool call described by the hook input has just written."""
    given = data.get("tool_input")
    if not isinstance(given, dict):
        raise ToolError("the hook input has no tool_input")
    if data.get("tool_name") == "Write":
        path = str(given.get("file_path", ""))
        return [path] if path and is_note(path) else []
    if data.get("tool_name") not in ("Bash", "PowerShell"):
        return []
    folder = os.path.join(os.path.dirname(str(data.get("transcript_path", ""))), "memory")
    out = []
    for target in shell_targets(str(given.get("command", "")), str(data.get("cwd") or "")):
        where, name = os.path.split(target)
        path = os.path.join(folder, name)
        if is_note(path) and os.path.isdir(where) and os.path.samefile(where, folder):
            created = born(path)
            if created is not None and time.time() - created < FRESH:
                out.append(path)
    return out


def hook_model(data):
    """Model that made the tool call: the hook input, then the transcript, then `unknown`."""
    given = data.get("model")
    if isinstance(given, dict):
        given = given.get("id")
    if isinstance(given, str) and VALUE_RE.match(given):
        return given
    path = str(data.get("transcript_path", ""))
    if data.get("agent_id"):        # a subagent may run on another model than its parent
        path = os.path.join(os.path.splitext(path)[0], "subagents", "agent-%s.jsonl" % data["agent_id"])
    if not os.path.isfile(path):
        return "unknown"
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - TAIL))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
            model = entry["message"]["model"] if entry.get("type") == "assistant" else ""
        except (ValueError, KeyError, TypeError, AttributeError):
            continue            # the first line of the tail is usually cut in half
        if isinstance(model, str) and VALUE_RE.match(model):
            return model        # `<synthetic>`, used for error messages, does not match
    return "unknown"


def run_hook(apply):
    """Sign what the tool call wrote. Silent when it wrote no note."""
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError as err:
        raise ToolError("the hook input is not JSON: %s" % err)
    if not isinstance(data, dict):
        raise ToolError("the hook input is not a JSON object")
    failed = 0
    for path in hook_targets(data):
        try:
            print("%s %s" % (stamp(path, "claude-code", hook_model(data),
                                   str(data.get("session_id") or ""), apply), os.path.basename(path)))
        except (ToolError, OSError) as err:
            print("FAILED: %s: %s" % (os.path.basename(path), err), file=sys.stderr)
            failed = 1
    return failed


def report(folder):
    """Print a count per author and the names of unsigned notes. Reads only."""
    groups, unsigned, failed = {}, [], 0
    for name in sorted(f for f in os.listdir(folder) if f.endswith(".md")):
        try:
            os.lstat(os.path.join(folder, name))    # a locked folder lists names, then denies each
            if not is_record(folder, name):
                continue
            with open(os.path.join(folder, name), encoding="utf-8", newline="") as f:
                have = fields_of(f.read()) or {}
        except (OSError, UnicodeDecodeError) as err:
            print("FAILED: cannot read %s: %s" % (name, err), file=sys.stderr)
            failed = 1
            continue
        who = have.get("authored_by") or have.get("author")
        if who:
            groups.setdefault((who, have.get("authored_model", "unknown")), []).append(name)
        else:
            unsigned.append(name)
    for (who, model), names in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])):
        print("%4d  %s / %s: %s" % (len(names), who, model, ", ".join(names)))
    print("%4d  unsigned%s" % (len(unsigned), ": " + ", ".join(unsigned) if unsigned else ""))
    return 1 if failed else 2 if unsigned else 0


def main(argv=None):
    """Pick one of the three modes."""
    utf8_output()
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("note", nargs="?", help="the note to sign by hand")
    ap.add_argument("--agent", help="for example: codex")
    ap.add_argument("--model", help="model name; `unknown` is allowed")
    ap.add_argument("--hook", action="store_true", help="read a PostToolUse event on stdin")
    ap.add_argument("--report", metavar="MEMORY_FOLDER")
    ap.add_argument("--apply", action="store_true", help="write; without it only a preview")
    args = ap.parse_args(argv)
    if sum((bool(args.note), args.hook, bool(args.report))) != 1:
        ap.error("give exactly one of: NOTE, --hook, --report")
    if args.note and not (args.agent and args.model):
        ap.error("a note signed by hand needs --agent and --model")
    try:
        if args.hook:
            return run_hook(args.apply)
        if args.report:
            return report(os.path.expanduser(args.report))
        what = stamp(os.path.expanduser(args.note), args.agent, args.model, "", args.apply)
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
        return 1
    print("%s %s%s" % (what, args.note, " (nothing written; add --apply)" if what == "WOULD SIGN" else ""))
    return {"WOULD SIGN": 2, "NO FRONTMATTER": 1, "METADATA ON ONE LINE": 1}.get(what, 0)


if __name__ == "__main__":
    sys.exit(main())
