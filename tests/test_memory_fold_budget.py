#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for memory_fold.py: folding a section to budget, and what the mapping mode must not do."""
import json
import os
import shutil
import tempfile

import _harness
from _harness import check, finish, read, run, write

with tempfile.TemporaryDirectory(prefix="mfold-") as tmp:
    copy = os.path.join(tmp, "scripts")
    shutil.copytree(_harness.SCRIPTS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    _harness.SCRIPTS = copy
    env = {"MEMORY_TIDY_BACKUP": os.path.join(tmp, "backup")}
    mem = os.path.join(tmp, "projects", "-app", "memory")
    LINES = ["- [Note %d](n%d.md) — hook number %d" % (i, i, i) for i in range(8)]
    LINES[1] += "\n  - a detail under note 1"
    LINES[2] += "\u2028same line"
    INDEX = "# Index\n\n## Rules\n- [Style](Style.md) — short\n\n## Inbox\n" + "\n".join(LINES) + "\n"
    index = os.path.join(mem, "MEMORY.md")

    def reset(text=INDEX):
        """A fresh memory folder."""
        shutil.rmtree(mem, ignore_errors=True)
        write(mem, "MEMORY.md", text)
        for n in ["Style"] + ["n%d" % i for i in range(8)]:
            write(mem, n + ".md", "text\n")

    def fold(*args):
        """Run in budget mode with a limit of 12 non-blank lines (the invented index has 13)."""
        return run("memory_fold.py", "--index", index, "--section", "## Inbox", "--max-lines", "12",
                   "--hub", "hub-spill.md", *args, **env)

    reset()
    rc, out = fold()
    check("a preview exits 2 and writes nothing", rc == 2 and read(index) == INDEX.encode()
          and not os.path.exists(os.path.join(mem, "hub-spill.md")), out)
    rc, out = fold("--apply")
    new, hub = read(index).decode(), read(mem, "hub-spill.md").decode()
    check("entries leave from the top, only as many as needed", rc == 0 and "3 of 8" in out
          and "(n2.md)" not in new and "(n3.md)" in new, out + new)
    check("lines arrive word for word, with what was nested under them",
          "\n".join(LINES[:3]) in hub, hub)
    check("the index keeps the other section and links the hub once",
          "## Rules\n- [Style](Style.md) — short\n" in new and new.count("(hub-spill.md)") == 1
          and new.index("Hubs") < new.index("## Rules"), new)
    saved = [os.path.join(b, f) for b, _, fs in os.walk(env["MEMORY_TIDY_BACKUP"]) for f in fs
             if not f.startswith("lock-")]
    check("the old index is in the backup", len(saved) == 1 and read(saved[0]) == INDEX.encode(), saved)
    state = read(index), read(mem, "hub-spill.md")
    rc, out = fold("--apply")
    check("a second run has nothing to do", rc == 0 and "nothing to fold" in out
          and state == (read(index), read(mem, "hub-spill.md")), out)
    write(mem, "n9.md", "text\n")
    write(mem, "MEMORY.md", new + "- [Note 9](n9.md) — late\n- [Again](n9.md) — late\n")
    rc, out = fold("--apply")
    check("the next fold adds to the same hub without a second hub line", rc == 0
          and read(index).decode().count("(hub-spill.md)") == 1
          and "\n".join(LINES[:3]) in read(mem, "hub-spill.md").decode()
          and "(n3.md)" in read(mem, "hub-spill.md").decode(), out)

    reset()
    fold("--apply", "--newest-first")
    check("--newest-first takes from the bottom", "(n7.md)" not in read(index).decode()
          and "(n0.md)" in read(index).decode())
    reset()
    write(copy, "memory_pins.txt", "n0\n")
    os.remove(os.path.join(mem, "n1.md"))
    rc, out = fold("--apply")
    os.remove(os.path.join(copy, "memory_pins.txt"))
    check("a pinned entry and a dead pointer stay, and are named", rc == 0
          and "(n0.md)" in read(index).decode() and "(n1.md)" in read(index).decode()
          and "n0.md (pinned)" in out and "n1.md (dead pointer" in out, out)
    reset()
    rc, out = fold("--apply", "--max-lines", "3")
    check("a section too small to help is refused", rc == 1 and "RED: still" in out
          and read(index) == INDEX.encode(), out)
    rc, out = run("memory_fold.py", "--index", index, "--section", "## Inbx", **env)
    check("a misspelled section lists the real ones", rc == 1 and "'## Inbox'" in out, out)
    reset(INDEX.replace("\n", "\r\n"))
    fold("--apply")
    check("CRLF stays CRLF", read(index).count(b"\n") == read(index).count(b"\r\n"))

    reset("\ufeff" + INDEX)
    fold("--apply")
    check("a BOM stays", read(index).startswith(b"\xef\xbb\xbf# Index"), read(index)[:20])

    # A pointer nested under an entry leaves with it, so it is judged like the entry itself.
    write(copy, "memory_pins.txt", "n6\n")
    NESTED = INDEX.replace(LINES[6] + "\n", "").replace(LINES[0], LINES[0] + "\n  " + LINES[6])
    reset(NESTED)
    rc, out = fold("--apply")
    os.remove(os.path.join(copy, "memory_pins.txt"))
    check("a pinned pointer nested in an entry stays", rc == 0 and "(n6.md)" in read(index).decode()
          and "n6.md (pinned)" in out, out)
    reset(NESTED)
    os.remove(os.path.join(mem, "n6.md"))
    rc, out = fold("--apply")
    check("a dead nested pointer keeps its entry and does not block the rest", rc == 0
          and "(n0.md)" in read(index).decode() and "n6.md (dead" in out, out)
    if os.name != "nt" and os.geteuid() != 0:
        reset()
        os.chmod(index, 0o444)
        rc, out = fold("--apply")
        os.chmod(index, 0o644)
        check("a read-only index is refused before the hub is written", rc == 1 and "read-only" in out
              and not os.path.exists(os.path.join(mem, "hub-spill.md")), out)

    # Two runs at once used to lose lines: both read the hub, and the second swap dropped the first.
    import memory_common
    reset()
    os.environ.update(env)
    with memory_common.only_one(index):
        rc, out = fold("--apply")
        check("a second run at the same time is refused", rc == 1 and "another run" in out
              and read(index) == INDEX.encode()
              and not os.path.exists(os.path.join(mem, "hub-spill.md")), out)
        check("a preview does not need the lock", fold()[0] == 2)
    check("the lock is free again afterwards", fold("--apply")[0] == 0)

    import memory_fold
    three = "### A\n- [a](a.md)\n\n  more about a\n### B\n- [b](b.md)\n".split("\n")
    check("`### A` does not reach into `### B`, a paragraph after a blank line goes with its entry",
          memory_fold.entries_of(three, "### A") == [[1, 2, 3]], memory_fold.entries_of(three, "### A"))
    flat = memory_fold.with_hub_lines(["# I", "- [a](a.md)"], ["- [h](hub-h.md)"], memory_fold.MARKER)
    check("an index without sections keeps its entries out of the hub section",
          flat.index("- [a](a.md)") < flat.index(memory_fold.MARKER), flat)
    reset()
    source = memory_fold.TextFile(index)
    lost = memory_fold.problems_of(source, "# Index\n", {}, {})
    check("a pointer that would vanish is a reason to refuse", "no pointer left to n0.md" in lost, lost)
    write(mem, "MEMORY.md", INDEX + "- [New](n0.md) — written meanwhile\n")
    try:
        source.write("x")
        check("an index edited meanwhile is not overwritten", False)
    except memory_fold.ToolError:
        check("an index edited meanwhile is not overwritten", b"meanwhile" in read(index))

    # The disk fills up between the hub and the index. The next run must finish, not add lines twice.
    def interrupted(argv):
        """Run in this process with an index that cannot be replaced, then again without the fault."""
        real_write = memory_fold.write_bytes_atomic

        def full(path, data, guard=None):
            """write_bytes_atomic that fails for the index."""
            if path == index:
                raise OSError("disk full")
            real_write(path, data, guard)
        memory_fold.write_bytes_atomic = full
        try:
            first = memory_fold.main(argv)
        finally:
            memory_fold.write_bytes_atomic = real_write
        return first, memory_fold.main(argv)

    reset()
    codes = interrupted(["--index", index, "--section", "## Inbox", "--max-lines", "12", "--hub",
                         "hub-spill.md", "--apply"])
    hub = read(mem, "hub-spill.md").decode()
    check("--section after a failed index write adds nothing twice", codes == (1, 0)
          and "(n0.md)" not in read(index).decode() and "\n".join(LINES[:3]) in hub
          and all(hub.count("(n%d.md)" % i) == 1 for i in range(3)) and hub.count("## From") == 1, hub)
    detail = "\n  - a detail under note 3\n\n    more about note 3"
    reset(INDEX.replace(LINES[3], LINES[3] + detail))
    spec = {"hubs": {"hub-t.md": {"title": "Topic", "hook": "things", "slugs": ["n3", "n4"]}}}
    mapping = write(tmp, "map.json", json.dumps(spec))
    codes = interrupted(["--index", index, "--map", mapping])
    hub = read(mem, "hub-t.md").decode()
    check("--map after a failed index write adds nothing twice", codes == (1, 0)
          and "(n3.md)" not in read(index).decode() and hub.count("(n3.md)") == hub.count("(n4.md)") == 1, hub)
    check("--map takes all the indented detail with its note, even on retry",
          LINES[3] + detail in hub and hub.count("a detail under note 3") == 1
          and "note 3" not in read(index).decode() and LINES[5] in read(index).decode(), hub)

    nested = LINES[3] + "\n  " + LINES[6]
    reset(INDEX.replace(LINES[6] + "\n", "").replace(LINES[3], nested))
    write(copy, "memory_pins.txt", "n6\n")
    rc, out = run("memory_fold.py", "--index", index, "--map", mapping, **env)
    os.remove(os.path.join(copy, "memory_pins.txt"))
    check("--map keeps the entire entry when a nested note is pinned",
          rc == 0 and nested in read(index).decode() and "n6.md (pinned)" in out, out)

    reset()
    write(copy, "memory_pins.txt", "n3\n")
    rc, out = run("memory_fold.py", "--index", index, "--map", mapping, **env)
    os.remove(os.path.join(copy, "memory_pins.txt"))
    check("--map leaves a pinned note in the index and names it", rc == 0 and "n3.md (pinned)" in out
          and "(n3.md)" in read(index).decode() and "(n4.md)" in read(mem, "hub-t.md").decode()
          and "(n3.md)" not in read(mem, "hub-t.md").decode(), out)

    # The limit itself is not good enough: memory_guard.py --soft asks for a tidy from there on.
    import memory_guard
    size = len(INDEX.encode())
    for limit, code in ((size, 2), (size + 1, 0)):
        reset()
        rc, out = run("memory_fold.py", "--index", index, "--section", "## Inbox", "--max-bytes", str(limit), **env)
        memory_guard.SOFT_BYTES = limit
        check("an index of %d bytes with limit %d: same verdict as the guard" % (size, limit),
              rc == code == memory_guard.check_one(index, True, True), out)
    rc, out = run("memory_fold.py", "--help", **env)
    out = " ".join(out.split())         # argparse wraps to the width of the terminal
    check("--help explains the limits and the marker", rc == 0 and "default 15000" in out
          and "default 110" in out and "[--marker HEADING]" in out, out)

    # Mapping mode.
    reset("# Index\n\n## Inbox\n- [Style](Style.md) — short\n- [N](n0.md) — zero\n")
    spec = {"hubs": {"hub-t.md": {"title": "Topic", "hook": "things", "slugs": ["Style"]}}}
    mapping = write(tmp, "map.json", json.dumps(spec))
    rc, out = run("memory_fold.py", "--index", index, "--map", mapping, "--dryrun", **env)
    check("a mistyped flag writes nothing", rc == 1 and b"(Style.md)" in read(index), out)
    rc, out = run("memory_fold.py", "--index", index, "--map", mapping, **env)
    check("a capital letter in a file name is no obstacle", rc == 0
          and b"(Style.md)" in read(mem, "hub-t.md"), out)
    check("a new hub heading does not take over a section",
          b"## Inbox\n- [N](n0.md)" in read(index), read(index))
    spec["hubs"]["hub-t.md"]["slugs"] = ["n0"]
    write(tmp, "map.json", json.dumps(spec))
    run("memory_fold.py", "--index", index, "--map", mapping, **env)
    check("folding into an existing hub adds no duplicate hub line",
          read(index).count(b"(hub-t.md)") == 1 and b"(n0.md)" in read(mem, "hub-t.md"), read(index))
    write(tmp, "map.json", "{}")
    rc, out = run("memory_fold.py", "--index", index, "--map", mapping, **env)
    check("a bad mapping is one readable line", rc == 1 and "FAILED" in out and "Traceback" not in out, out)
finish()
