#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Every shelf writer shares the fold lock; previews still work."""
import os
import tempfile
from unittest.mock import patch

from _harness import check, finish, read, run, write
from memory_common import ToolError, append_lines, only_one

with tempfile.TemporaryDirectory(prefix="mlock-") as tmp:
    root = os.path.join(tmp, "projects")
    mem = os.path.join(root, "home", "memory")
    env = {"MEMORY_TIDY_BACKUP": os.path.join(tmp, "backup"),
           "MEMORY_VCS_HOME": os.path.join(tmp, "history")}
    index = write(mem, "MEMORY.md", "# Index\r\n")
    archive = write(mem, "MEMORY-archive.md", "# Archive\r\n")
    write(mem, "orphan.md", "keep me\n")
    hub = write(mem, "hub-demo.md", "---\nname: Demo\n---\n# Hub\n")
    write(mem, "MEMORY.sync-conflict-20260101-000000-AAAAAAA.md",
          "# Index\n- [Orphan](orphan.md) — keep\n")
    write(os.path.join(root, "source", "memory"), "stray.md", "another note\n")

    rc, out = run("memory_vcs.py", "snapshot", "--dir", mem, **env)
    check("history setup", rc == 0, out)
    write(mem, "MEMORY.md", "# Index\r\nextra text\r\n")
    before = {f: read(mem, f) for f in os.listdir(mem)}
    writers = [
        ("orphan", "memory_orphan_cover.py", ["--index", index]),
        ("harvest", "memory_harvest.py", ["--root", root, "--home", "home", "--apply"]),
        ("heal", "memory_conflict_heal.py", ["--dir", mem, "--apply", "--retire"]),
        ("restore", "memory_vcs.py", ["restore", "MEMORY.md", "--dir", mem, "--rev", "HEAD", "--apply"]),
        ("explicit shelf stamp", "memory_author_stamp.py", [hub, "--agent", "codex", "--model", "unknown", "--apply"]),
    ]
    with patch.dict(os.environ, env):
        with only_one(index):
            try:
                append_lines(archive, ["- [Bad](orphan.md)"])
                refused = False
            except ToolError as err:
                refused = "another run" in str(err)
            check("direct archive append refuses the fold lock", refused and read(archive) == before["MEMORY-archive.md"])
            for label, script, args in writers:
                rc, out = run(script, *args, **env)
                check(label + " refuses the fold lock", rc == 1 and "another run" in out
                      and "Traceback" not in out, out)
            check("locked writers preserve every file byte", before == {f: read(mem, f) for f in os.listdir(mem)})
            rc, out = run("memory_orphan_cover.py", "--index", index, "--dry-run", **env)
            check("preview remains available while locked", rc == 0, out)
        rc, out = run("memory_orphan_cover.py", "--index", index, **env)
        check("the lock releases and coverage appends once", rc == 0
              and read(archive).startswith(before["MEMORY-archive.md"])
              and read(archive).count(b"(orphan.md)") == 1, out)
finish()
