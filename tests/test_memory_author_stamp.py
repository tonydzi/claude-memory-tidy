#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for memory_author_stamp.py: right model, no stolen authorship, nothing else touched."""
import json
import os
import subprocess
import sys
import tempfile
import time

from _harness import SCRIPTS, check, finish, read, run, write

with tempfile.TemporaryDirectory(prefix="mstamp-") as tmp:
    project = os.path.join(tmp, "projects", "-app")
    mem = os.path.join(project, "memory")
    env = {"MEMORY_TIDY_BACKUP": os.path.join(tmp, "backup")}
    log = write(project, "s1.jsonl", "".join(json.dumps(x) + "\n" for x in (
        {"type": "assistant", "message": {"model": "example-old"}},
        {"type": "assistant", "message": {"model": "example-parent"}},
        {"type": "assistant", "message": {"model": "<synthetic>"}},
        {"type": "user", "message": {"content": "hi"}})))
    NOTE = "---\nname: a\ndescription: x\nmetadata:\n  type: feedback\n---\n\nbody\n"

    def hook(tool, given, *args, **extra):
        """Send one PostToolUse event. -> (exit code, output)"""
        event = dict({"tool_name": tool, "tool_input": given, "transcript_path": log,
                      "session_id": "sess-1"}, **extra)
        return raw(json.dumps(event).encode("utf-8"), *args)

    def raw(data, *args):
        """Send bytes to the hook."""
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "memory_author_stamp.py"), "--hook"]
                           + list(args), input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=dict(os.environ, **env))
        return p.returncode, p.stdout.decode("utf-8", "replace")

    path = write(mem, "a.md", NOTE)
    rc, out = hook("Write", {"file_path": path}, model="example-1")
    check("without --apply nothing is written", rc == 0 and "WOULD SIGN" in out
          and read(path) == NOTE.encode(), out)
    rc, out = hook("Write", {"file_path": path}, "--apply", model="example-1")
    signed = NOTE.replace("metadata:\n", "metadata:\n  authored_by: claude-code\n"
                          "  authored_model: example-1\n  originSessionId: sess-1\n")
    check("three fields are added and every other byte stays", rc == 0
          and read(path) == signed.encode(), read(path))
    check("the unsigned version is in the backup",
          read(tmp, "backup", "author-stamp--app", "a.md") == NOTE.encode())
    rc, out = hook("Write", {"file_path": path}, "--apply", model="example-2")
    check("an existing author is never replaced", "HAS AUTHOR" in out and read(path) == signed.encode(), out)

    path = write(mem, "b.md", NOTE.replace("\n", "\r\n"))
    hook("Write", {"file_path": path}, "--apply")
    check("without a model in the event the transcript is used, error entries skipped, CRLF kept",
          b"\r\n  authored_model: example-parent\r\n" in read(path)
          and read(path).count(b"\n") == read(path).count(b"\r\n"), read(path))
    write(os.path.join(project, "s1", "subagents"), "agent-7.jsonl",
          json.dumps({"type": "assistant", "message": {"model": "example-sub"}}) + "\n")
    path = write(mem, "c.md", "---\nname: c\n---\nbody\n")
    hook("Write", {"file_path": path}, "--apply", agent_id="7")
    check("a subagent is signed with its own model, a missing metadata block is created",
          b"name: c\nmetadata:\n  authored_by: claude-code\n  authored_model: example-sub\n" in read(path),
          read(path))
    path = write(mem, "d.md", NOTE)
    hook("Write", {"file_path": path}, "--apply", agent_id="missing")
    check("an unknown model is called unknown", b"authored_model: unknown" in read(path), read(path))

    for name, text, word in (("e.md", "no header\n", "NO FRONTMATTER"),
                             ("f.md", "---\nmetadata: {type: user}\n---\n", "ON ONE LINE"),
                             ("f2.md", "---\nmetadata: {}\n---\n", "ON ONE LINE"),
                             ("g.md", b"---\nname: \xff\n---\n", "not valid UTF-8")):
        path = write(mem, name, text)
        rc, out = hook("Write", {"file_path": path}, "--apply")
        check("%s is left alone with a reason" % name, word in out
              and read(path) == (text if isinstance(text, bytes) else text.encode())
              and rc == (1 if name == "g.md" else 0), "%d %s" % (rc, out))
    src = write(os.path.join(tmp, "code", "memory"), "readme.md", NOTE)
    index = write(mem, "MEMORY.md", NOTE)
    for p in (src, index):
        hook("Write", {"file_path": p}, "--apply")
    check("a source folder called memory and the index itself are not notes",
          read(src) == NOTE.encode() and read(index) == NOTE.encode())

    fresh, other = write(mem, "h.md", NOTE), write(mem, "h2.md", NOTE)
    knows_birth = os.name == "nt" or hasattr(os.stat(fresh), "st_birthtime")
    hook("Bash", {"command": "cat > %s <<EOF" % fresh.replace(os.sep, "/")}, "--apply")
    check("a note created by a shell command is signed only where creation time is known",
          (b"authored_by" in read(fresh)) == knows_birth and read(other) == NOTE.encode(), read(fresh))
    rc, out = hook("Edit", {"file_path": other}, "--apply")
    check("editing a note does not make you its author", read(other) == NOTE.encode(), out)

    import memory_author_stamp as tool
    real, tool.born = tool.born, lambda p: time.time() - 3600
    event = {"tool_name": "Bash", "tool_input": {"command": "cat > h2.md"}, "transcript_path": log,
             "cwd": mem}
    check("an older note named in a command is not signed", tool.hook_targets(event) == [])
    tool.born = lambda p: None
    check("no creation time means no guess", tool.hook_targets(event) == [])
    tool.born = lambda p: time.time()
    event["tool_input"] = {"command": "sed -i s/a/b/ h2.md"}
    check("an in-place edit is not a creation, even when the file looks brand new",
          tool.hook_targets(event) == [])
    write(mem, "two words.md", NOTE)
    for command, count in (("cat > h2.md <<EOF", 1), ('printf x | tee "%s/h2.md"' % mem, 1), ("cat >> h2.md", 0),
                           ("tee -a h2.md", 0), ("Set-Content -Path '%s' -Value x" % os.path.join(mem, "h2.md"), 1),
                           ('cat > "%s"/two\\ words.md' % mem, 1), ("cat h2.md > out.txt", 0),
                           # Same file name, other or uncertain folder.
                           ("cat > %s/h2.md" % tmp, 0), ("cat > ../h2.md", 0), ("cat > ../memory/h2.md", 1),
                           ("cd %s && cat > h2.md" % tmp, 0), ('cat > "$D/h2.md"', 0),
                           ("sed s/a/b/ h2.md > h2.md.tmp && mv h2.md.tmp h2.md", 0)):
        event["tool_input"] = {"command": command}
        check("%d new note(s) in: %s" % (count, command), len(tool.hook_targets(event)) == count,
              tool.hook_targets(event))
    event["tool_input"] = {"command": "cat > h2.md"}
    for cwd in (tmp, None, "memory"):
        event["cwd"] = cwd
        check("a relative path is resolved against the folder of the command, here %r" % (cwd and cwd[:6]),
              tool.hook_targets(event) == [], tool.hook_targets(event))
    event["cwd"] = tmp
    home = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
    os.environ.update(HOME=tmp, USERPROFILE=tmp)
    event["tool_input"] = {"command": "cat > ~/projects/-app/memory/h2.md"}
    check("~ is the home folder", len(tool.hook_targets(event)) == 1, tool.hook_targets(event))
    for key, value in home.items():
        os.environ.pop(key) if value is None else os.environ.update({key: value})
    tool.born = real
    os.remove(os.path.join(mem, "two words.md"))
    if sys.platform == "darwin":
        old = write(mem, "edited.md", NOTE)
        subprocess.run(["touch", "-t", "200001010000", old], check=True)
        command = "sed -i '' s/body/text/ '%s'" % old
        subprocess.run(["sh", "-c", command], check=True)
        hook("Bash", {"command": command}, "--apply")
        check("a real `sed -i` on an old note does not sign it", b"text" in read(old)
              and b"authored_by" not in read(old), read(old))
        os.remove(old)

    new = [("authored_by", "x")]
    for title, before, after in (
            ("mixed line endings keep the one metadata block",
             "---\r\nname: a\nmetadata:\n  type: t\n---\nb", "---\r\nname: a\nmetadata:\n  authored_by: x\r\n  type: t\n---\nb"),
            ("a block added at the end of a CRLF header", "---\r\nname: a\r\n---\r\nb",
             "---\r\nname: a\r\nmetadata:\r\n  authored_by: x\r\n---\r\nb"),
            ("the indent is taken from below a blank line", "---\nmetadata:\n\n    type: t\n---\n",
             "---\nmetadata:\n    authored_by: x\n\n    type: t\n---\n"),
            ("a BOM does not hide the header", "\ufeff---\nmetadata:\n---\n",
             "\ufeff---\nmetadata:\n  authored_by: x\n---\n")):
        got = tool.signed_text(before, new) if tool.fields_of(before) is not None else "no header"
        check(title, got == after, repr(got))
    check("an empty header does not reach into the body", tool.fields_of("---\n---\nbody\n---\n") is None)
    path = write(mem, "j.md", NOTE.replace("  type", "  authored_model: kept\n  type"))
    hook("Write", {"file_path": path}, "--apply", model="example-1")
    check("a model already named is not written twice", read(path).count(b"authored_model") == 1
          and b"authored_by" in read(path), read(path))
    os.remove(path)

    for junk in (b"{bad", b"[1]", b'{"tool_name": "Write", "tool_input": "x"}'):
        rc, out = raw(junk, "--apply")
        check("junk input %r fails out loud with exit 1" % junk[:12], rc == 1 and "FAILED" in out, out)
    if os.name != "nt" and os.geteuid() != 0:
        os.chmod(other, 0o444)
        rc, out = hook("Write", {"file_path": other}, "--apply")
        os.chmod(other, 0)
        rc2, out2 = run("memory_author_stamp.py", "--report", mem, **env)
        os.chmod(other, 0o644)
        os.chmod(mem, 0o444)
        rc3, out3 = run("memory_author_stamp.py", "--report", mem, **env)
        os.chmod(mem, 0o755)
        check("a locked folder is not a folder without notes", rc3 == 1 and "cannot read a.md" in out3, out3)
        check("a read-only note is an error with its name", rc == 1 and "h2.md" in out, out)
        check("the report names a locked note", rc2 == 1 and "cannot read h2.md" in out2, out2)

    rc, out = run("memory_author_stamp.py", other, "--agent", "other-agent", "--model", "example-3",
                  "--apply", **env)
    check("another agent can sign by hand", rc == 0 and b"authored_by: other-agent" in read(other), out)
    path = write(mem, "i.md", NOTE)
    rc, out = run("memory_author_stamp.py", path, "--agent", "x: y", "--model", "m", "--apply", **env)
    check("a value that would break the header is refused", rc == 1 and read(path) == NOTE.encode(), out)
    os.remove(os.path.join(mem, "g.md"))        # not UTF-8: it would turn the report into an error
    rc, out = run("memory_author_stamp.py", "--report", mem, **env)
    check("the report groups by model and names unsigned notes", rc == 2
          and "other-agent / example-3: h2.md" in out and "i.md" in out.splitlines()[-1], out)
finish()
