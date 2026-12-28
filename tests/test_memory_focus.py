#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for memory_focus.py: use is counted per session, moves reset the count, failures are loud."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import _harness
from _harness import check, finish, read, run, write

with tempfile.TemporaryDirectory(prefix="mfocus-") as tmp:
    # A copy of the scripts, because the pin list lives next to them.
    copy = os.path.join(tmp, "scripts")
    shutil.copytree(_harness.SCRIPTS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    _harness.SCRIPTS = copy
    project = os.path.join(tmp, "projects", "-app")
    mem = os.path.join(project, "memory")
    INDEX = "# Index\n\n- [Style](style.md) — short sentences\n"
    ARCHIVE = ("# Archive\n- [Deploy](deploy.md) — port and order\n- [Old rule](old.md) — replaced\n"
               "- [Quiet](quiet.md) — nobody asks\n- [Two words](my note.md) — a space in the name\n")
    write(mem, "MEMORY.md", INDEX)
    write(mem, "MEMORY-archive.md", ARCHIVE)
    for name in ("style.md", "deploy.md", "quiet.md", "my note.md", "pinned.md"):
        write(mem, name, "text\n")
    write(mem, "old.md", "---\nname: old\nmetadata:\n  status: superseded\n---\ntext\n")

    def call(tool, given, ago=60):
        """One transcript line with a tool call made `ago` seconds in the past."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - ago))
        return json.dumps({"type": "assistant", "timestamp": stamp, "message": {"content": [
            {"type": "tool_use", "name": tool, "input": given}]}}) + "\n"

    def note(name):
        """Full path of a note, the way a tool call names it."""
        return os.path.join(mem, name)

    def focus(*args):
        """Run on the invented folder."""
        return run("memory_focus.py", "--dir", mem, *args)

    rc, out = focus()
    check("no transcripts is an error, not a quiet day", rc == 1 and "nothing is known" in out, out)

    # deploy.md: three sessions by three routes. quiet.md: one session, five times.
    write(project, "s1.jsonl", call("Read", {"file_path": note("deploy.md")})
          + call("Read", {"file_path": note("old.md")}) + call("Read", {"file_path": note("my note.md")})
          + call("Read", {"file_path": note("quiet.md")}) * 5)
    write(project, "s2.jsonl", call("Bash", {"command": 'head -5 "%s"' % note("deploy.md")})
          + call("Read", {"file_path": note("old.md")}) + call("Read", {"file_path": note("my note.md")})
          + call("Bash", {"command": 'echo x > "%s"' % note("quiet.md")}))
    write(os.path.join(project, "s3", "subagents"), "agent-1.jsonl",
          call("Read", {"file_path": note("deploy.md")}) + call("Read", {"file_path": note("old.md")})
          + call("Read", {"file_path": note("my note.md")})
          + call("Read", {"file_path": note("quiet.md")}, ago=30 * 86400)
          + call("Read", {"file_path": os.path.join(tmp, "projects", "-other-app", "memory", "quiet.md")})
          + '{"tool_use": "cut off .md')
    write(project, "s4.jsonl", json.dumps({"message": {"content": "see quiet.md"}}) + "\n"
          + call("Bash", {"command": "cat %s" % os.path.join(tmp, "x-app", "memory", "quiet.md")}))
    before = {f: read(mem, f) for f in os.listdir(mem)}
    rc, out = focus()
    check("a note opened by three sessions is proposed with its line",
          rc == 2 and "3 sessions, last" in out and "- [Deploy](deploy.md) — port and order" in out, out)
    check("a file name with a space is counted", "(my note.md)" in out, out)
    check("one busy session, an old read, a write and a namesake elsewhere do not count",
          "quiet.md" not in out, out)
    check("a superseded note is named but not proposed", "not proposed: old.md (3 sessions)" in out
          and "[Old rule]" not in out, out)
    check("a broken transcript line is reported", "1 broken transcript line" in out, out)
    check("a preview writes nothing", before == {f: read(mem, f) for f in os.listdir(mem)})
    rc, out = focus("--min-sessions", "4")
    check("under the threshold nothing is proposed", rc == 0 and "nothing to propose" in out, out)

    rc, out = focus("--apply")
    check("--apply writes the hints and leaves both indexes alone",
          rc == 2 and b"(deploy.md)" in read(mem, "memory-focus-hints.md")
          and read(mem, "MEMORY.md") == before["MEMORY.md"]
          and read(mem, "MEMORY-archive.md") == before["MEMORY-archive.md"], out)

    # The pointer goes back to the index, then is archived again: old reads no longer count.
    write(mem, "MEMORY.md", INDEX + "- [Deploy](deploy.md) — port and order\n")
    rc, out = focus("--apply")
    check("a note that is in the index is not proposed", "[Deploy]" not in out, out)
    write(mem, "MEMORY.md", INDEX)
    rc, out = focus("--apply")
    check("a freshly archived note does not bounce back", "[Deploy]" not in out, out)

    sweep = "".join(call("Read", {"file_path": note("n%d.md" % i)}) for i in range(21))
    write(project, "s1.jsonl", sweep + call("Read", {"file_path": note("my note.md")}))
    rc, out = focus()
    check("a session that walks the whole folder is not use", "1 ignored as a sweep" in out
          and "(my note.md)" not in out, out)

    write(copy, "memory_pins.txt", "# rules\npinned\nstyle.md\nnot-on-this-machine\n")
    rc, out = focus()
    check("a pinned note without a line is reported, a pin without a note is not",
          rc == 2 and "- pinned.md" in out and "not-on-this-machine" not in out
          and "- style.md" not in out, out)

    write(copy, "memory_pins.txt", "c#-tips   # a name with the comment sign in it\n")
    write(mem, "c#-tips.md", "text\n")
    check("# inside a pinned name is not a comment", "- c#-tips.md" in focus()[1], focus()[1])
    os.remove(os.path.join(mem, "c#-tips.md"))

    # Another project's sessions count only when asked for.
    os.remove(os.path.join(copy, "memory_pins.txt"))
    write(os.path.join(tmp, "projects", "-app-tree"), "t1.jsonl", call("Read", {"file_path": note("quiet.md")}))
    check("other projects are not read by default", "quiet.md" not in focus("--min-sessions", "1")[1])
    rc, out = focus("--min-sessions", "1", "--all-projects")
    check("--all-projects reads them", rc == 2 and "[Quiet]" in out, out)

    import memory_focus
    composed, apart = "caf\u00e9.md", "cafe\u0301.md"
    path_re = memory_focus.note_path("-app")
    check("both spellings of an accent are one note", memory_focus.opened_notes(
        call("Read", {"file_path": "/p/-app/memory/" + apart}), "-app", path_re)[1] == {composed})
    for command, count in (('echo x > "/Users/Jo Smith/p/-app/memory/a.md"', 0), ("echo x >| /p/-app/memory/a.md", 0),
                           ('cat "/Users/Jo Smith/p/-app/memory/a.md" > out', 1),
                           ('cat "/p/-app/memory/my note.md"', 1), ('echo x > "/p/-app/memory/my note.md"', 0),
                           ("cat /p/-app/memory/a.md", 1), ("echo x > y; cat /p/-app/memory/a.md", 1)):
        got = memory_focus.opened_notes(call("Bash", {"command": command}), "-app", path_re)[1]
        check("%d note(s) opened by: %s" % (count, command), len(got) == count, got)
    # A pasted blob of 300 KB used to take minutes, because every character restarted the search.
    write(project, "s9.jsonl", call("Bash", {"command": "echo " + "A" * 300000 + " > x.md"}))
    try:
        subprocess.run([sys.executable, os.path.join(copy, "memory_focus.py"), "--dir", mem],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        check("a huge command does not stall the run", True)
    except subprocess.TimeoutExpired:
        check("a huge command does not stall the run", False)
    os.remove(os.path.join(project, "s9.jsonl"))
    rc, out = focus("--days", "inf")
    check("an endless window is refused in one line", rc == 1 and "Traceback" not in out, out)
    odd = os.path.join(tmp, "notes")
    write(odd, "MEMORY.md", INDEX)
    rc, out = run("memory_focus.py", "--dir", odd)
    check("a folder that is not a memory folder is an error, not a quiet one",
          rc == 1 and "not a Claude Code memory folder" in out, out)

    if os.name != "nt":
        # The nightly runner: only MEMORY_TIDY_FOCUS=1 may turn a quiet day into a working day.
        shutil.copy(os.path.join(_harness.ROOT, "prompt", "tidy_prompt.tmpl.md"), copy)
        write(copy, "memory_scope.json", json.dumps({"nodes": {"box": {"owns": "*"}}}))
        write(mem, "MEMORY-archive.md", ARCHIVE + "- [Pinned](pinned.md) — covered\n")
        write(project, "s1.jsonl", call("Read", {"file_path": note("my note.md")}))
        shell = dict(os.environ, MACHINE_KEY="box", MEMORY_TIDY_PY=sys.executable,
                     MEMORY_TIDY_BACKUP=os.path.join(tmp, "backup"))
        for value, word in (("0", "quiet day"), ("1", "tidy IS needed")):
            p = subprocess.run(["sh", os.path.join(copy, "memory_tidy.sh"), "--dry-run"],
                               env=dict(shell, MEMORY_TIDY_FOCUS=value), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
            check("runner with MEMORY_TIDY_FOCUS=%s says: %s" % (value, word),
                  p.returncode == 0 and word in p.stdout.decode(), p.stdout.decode())
        for script, focus_on in (("memory_guard.py", "0"), ("memory_focus.py", "1")):
            kept = read(copy, script)
            write(copy, script, "import sys\nsys.exit(1)\n")
            p = subprocess.run(["sh", os.path.join(copy, "memory_tidy.sh")],
                               env=dict(shell, MEMORY_TIDY_FOCUS=focus_on), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
            write(copy, script, kept)
            said = p.stdout.decode()
            check("runner with a failed %s: exit 1 and the log is named" % script, p.returncode == 1
                  and script in said and "_memory_tidy.log" in said and "quiet day:" not in said, said)
        check("the prompt names the focus command",
              b"- focus command: " + sys.executable.encode() in read(copy, "_tidy_prompt.rendered.md"))
        check("the prompt points at the hints of every folder, not only the largest one",
              b"<that index dir>/memory-focus-hints.md" in read(copy, "_tidy_prompt.rendered.md"))

    if os.name != "nt" and os.geteuid() != 0:
        hints = read(mem, "memory-focus-hints.md")
        os.chmod(os.path.join(project, "s2.jsonl"), 0)
        rc, out = focus("--apply")
        os.chmod(os.path.join(project, "s2.jsonl"), 0o644)
        check("a locked transcript is named and the old hints stay",
              rc == 1 and "FAILED: cannot read" in out and "s2.jsonl" in out
              and read(mem, "memory-focus-hints.md") == hints, out)
        os.chmod(os.path.join(project, "s3"), 0)
        rc, out = focus()
        os.chmod(os.path.join(project, "s3"), 0o755)
        check("a locked folder is named", rc == 1 and "FAILED" in out and "s3" in out, out)
    write(mem, "_memory_focus.json", "{broken")
    rc, out = focus("--apply")
    check("a damaged memory file stops the run", rc == 1 and "_memory_focus.json" in out, out)
finish()
