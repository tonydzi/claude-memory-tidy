#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for what "covered by a pointer" means in the guard and in the orphan coverer."""
import contextlib
import io
import os
import tempfile

from _harness import check, finish, read, run, write
from memory_common import link_targets
from memory_guard import check_one

check("a link names exactly its file",
      link_targets("- [A](a.md) — x, see [B](b.md#part) and [C](<my note.md>) [D](my%20d.md)")
      == {"a.md", "b.md", "my note.md", "my d.md"})
check("brackets and a hash inside a file name do not break its link",
      link_targets("[p](plan (1).md) [c](c#-tips.md)") == {"plan (1).md", "c#-tips.md"})
check("paths, urls and wikilinks are not pointers to a sibling",
      link_targets("[x](../skills/SKILL.md) [y](https://example.com/y.md) [[z]]") == set())

with tempfile.TemporaryDirectory(prefix="mcov-") as tmp:
    env = {"MEMORY_TIDY_BACKUP": os.path.join(tmp, "backup")}
    mem = os.path.join(tmp, "projects", "demo", "memory")
    index = write(mem, "MEMORY.md", "# Index\n- [Old](old-deploy.md) — x\n- [Up](Upper.md) — x\n")
    write(mem, "old-deploy.md", "text\n")
    write(mem, "deploy.md", "a real orphan with a longer namesake\n")
    long_name = "n" * 142 + ".md"
    write(mem, long_name, "text\n")
    write(mem, "latin.md", b"caf\xe9\n")
    odd = ["plan (1).md", "c#-tips.md", "50%25.md", "odd).md"]
    for name in odd:
        write(mem, name, "text\n")

    rc, out = run("memory_orphan_cover.py", "--index", index, "--dryrun", **env)
    check("an unknown flag is refused before any write", rc == 1 and "Nothing was written" in out
          and not os.path.exists(os.path.join(mem, "MEMORY-archive.md")), out)
    rc, out = run("memory_orphan_cover.py", "--index", index, **env)
    archive = read(mem, "MEMORY-archive.md").decode("utf-8")
    check("a longer namesake does not hide an orphan", "(deploy.md)" in archive, archive)
    check("a long file name is never cut", "(%s)" % long_name in archive, archive)
    check("a note that is not UTF-8 gets a pointer without garbage",
          "(latin.md)" in archive and "\ufffd" not in archive, archive)
    rc, out = run("memory_orphan_cover.py", "--index", index, **env)
    check("the second run finds nothing", "0 orphans" in out, out)
    check("a file name with special characters is covered once, not again on every run",
          set(odd) <= link_targets(archive)
          and read(mem, "MEMORY-archive.md").decode("utf-8") == archive, archive)

    def guard():
        """Judge the invented index and return the report."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            check_one(index, False, False)
        return buf.getvalue()

    check("a dead pointer with capital letters is seen", "dead pointer(s): Upper.md" in guard(),
          guard())
    write(mem, "Upper.md", "text\n")
    write(mem, "MEMORY.sync-conflict-20260101-000000-AAAAAAA.md", "- [O](only-here.md) — x\n")
    check("a note named only in a conflict copy is called out",
          "named only in a conflict copy, merge before deleting it: only-here.md" in guard(), guard())
finish()
