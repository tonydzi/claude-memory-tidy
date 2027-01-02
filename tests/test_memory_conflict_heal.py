#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for memory_conflict_heal.py: nothing unique may disappear, nothing is written unasked."""
import os
import tempfile

from _harness import check, finish, read, run, write

A, B = ".sync-conflict-20260101-000000-AAAAAAA.md", ".sync-conflict-20260102-000000-BBBBBBB.md"

with tempfile.TemporaryDirectory(prefix="mheal-") as tmp:
    mem = os.path.join(tmp, "projects", "demo", "memory")
    env = {"MEMORY_TIDY_BACKUP": os.path.join(tmp, "backup")}
    index = b"# Index\r\n\r\n- [Deploy](deploy.md) \xe2\x80\x94 port 8080\r\n"
    write(mem, "MEMORY.md", index)
    write(mem, "MEMORY-archive.md", "# Archive\n- [Archived](archived.md) — done\n")
    for note in ("archived", "backup-job", "second"):
        write(mem, note + ".md", "text\n")
    write(mem, "deploy.md", "one\ntwo\nthree\n")
    # A copy with: a known line, other wording, an archived pointer, a lost pointer, and a
    # pointer to a note that exists only as a conflict copy.
    write(mem, "MEMORY" + A, "# Index\n\n- [Deploy](deploy.md) — port 9090\n"
          "- [Archived](archived.md) — done\n- [Backup](backup-job.md) — nightly\n"
          "- [Lost](lost.md) — only a copy\n")
    write(mem, "MEMORY" + B, "# Index\n- [Second](second.md) — another lost line\n")
    write(mem, "deploy" + A, "one\nthree\n")
    write(mem, "lost" + A, "older\n")
    write(mem, "lost" + B, "newer\nolder\n")
    before = {f: read(mem, f) for f in os.listdir(mem)}

    rc, out = run("memory_conflict_heal.py", "--dir", mem, **env)
    check("preview exits 2 and writes nothing", rc == 2
          and before == {f: read(mem, f) for f in os.listdir(mem)}
          and not os.path.exists(env["MEMORY_TIDY_BACKUP"]), out)
    check("preview knows the lost note will be back", "NEEDS YOU" not in out, out)

    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", **env)
    now = read(mem, "MEMORY.md")
    check("apply finishes clean", rc == 0, out)
    check("every old byte of the index is still there", now.startswith(index), now)
    # Newest copy first: when two copies name one note, the newer wording wins.
    check("lost pointers are appended word for word, in the file's own line endings",
          now[len(index):].decode("utf-8") == "- [Second](second.md) — another lost line\r\n"
          "- [Backup](backup-job.md) — nightly\r\n- [Lost](lost.md) — only a copy\r\n", now)
    check("a vanished note returns from its newest copy", read(mem, "lost.md") == b"newer\nolder\n")
    check("no copy is deleted", all(os.path.exists(os.path.join(mem, f)) for f in before))
    saved = [os.path.join(d, f) for d, _, fs in os.walk(env["MEMORY_TIDY_BACKUP"])
             for f in fs if not f.startswith("lock-")]
    check("the backup holds the index as it was before the first merge",
          [read(p) for p in saved] == [index], saved)
    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", **env)
    check("a second run adds nothing", rc == 0 and read(mem, "MEMORY.md") == now, out)

    write(mem, "deploy" + B, "one\ntwo\nfour, only here\n")
    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", "--retire", **env)
    check("a real disagreement is shown and exits 2", rc == 2 and "four, only here" in out, out)
    check("the disputed copy stays, the note is untouched",
          os.path.exists(os.path.join(mem, "deploy" + B))
          and read(mem, "deploy.md") == b"one\ntwo\nthree\n")
    left = [f for f in os.listdir(mem) if "sync-conflict" in f]
    check("--retire moves only the absorbed copies", left == ["deploy" + B], left)
    saved = {f: read(d, f) for d, _, fs in os.walk(env["MEMORY_TIDY_BACKUP"]) for f in fs}
    check("retired copies are in the backup, byte for byte",
          all(saved.get(f) == before[f] for f in before if "sync-conflict" in f), sorted(saved))

    write(mem, "deploy" + B, b"\xff\xfe broken\n")
    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", "--retire", **env)
    check("a copy that is not UTF-8 is never called absorbed", rc == 2 and "not valid UTF-8" in out
          and os.path.exists(os.path.join(mem, "deploy" + B)), out)
    os.remove(os.path.join(mem, "deploy" + B))
    write(mem, "MEMORY" + A, "# Index\nA rule written as prose.\n- [Gone](gone.md) — no file\n")
    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", **env)
    check("prose and dead pointers of an index copy need you", rc == 2 and "as prose" in out
          and "not on disk" in out and read(mem, "MEMORY.md") == now, out)
    if os.name != "nt" and os.geteuid() != 0:       # symlinks and mode bits as on POSIX
        write(mem, "MEMORY" + A, "- [Extra](extra.md) \u2014 x\n")
        write(mem, "extra.md", "text\n")
        os.chmod(os.path.join(mem, "MEMORY.md"), 0o444)
        rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", **env)
        check("a read-only index is not changed", rc == 2 and "read-only" in out
              and read(mem, "MEMORY.md") == now, out)
        os.chmod(os.path.join(mem, "MEMORY.md"), 0o644)
        real = os.path.join(tmp, "elsewhere.md")
        os.rename(os.path.join(mem, "MEMORY.md"), real)
        os.symlink(real, os.path.join(mem, "MEMORY.md"))
        rc, out = run("memory_conflict_heal.py", "--dir", mem, "--apply", **env)
        check("a symlinked index stays a link and its target gets the line", rc == 0
              and os.path.islink(os.path.join(mem, "MEMORY.md")) and b"extra.md" in read(real), out)
    rc, out = run("memory_conflict_heal.py", "--dir", mem, "--aply", **env)
    check("a typo exits 1, not 2", rc == 1, out)
finish()
