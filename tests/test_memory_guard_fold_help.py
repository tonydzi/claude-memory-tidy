#!/usr/bin/env python3
"""Guard and fold must show help before checking ownership or requiring inputs."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "scripts"
TOOLS = ("memory_guard.py", "memory_fold.py")
env = dict(os.environ, MACHINE_KEY="test-machine")
fails = []


def check(name, expected, *args):
    p = subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)
    ok = p.returncode == expected and "Usage:" in p.stdout and not p.stderr
    print(("  ok   " if ok else "  FAIL ") + name)
    if not ok:
        print(f"    exit {p.returncode}, stdout={p.stdout[:80]!r}, stderr={p.stderr[:80]!r}")
        fails.append(name)


with tempfile.TemporaryDirectory() as tmp:
    scripts = Path(tmp) / "scripts"
    scripts.mkdir()
    for script in (*TOOLS, "memory_scope.py"):
        shutil.copy(SRC / script, scripts)

    for state, nodes in (
        ("fresh clone", None),
        ("undeclared", {}),
        ("declared", {"test-machine": {"owns": "*"}}),
    ):
        if nodes is not None:
            (scripts / "memory_scope.json").write_text(json.dumps({"nodes": nodes}), encoding="utf-8")
        if state == "declared":
            # A real guard run would flag this dead pointer.
            memory = Path(tmp) / "projects" / "demo" / "memory"
            memory.mkdir(parents=True)
            (memory / "MEMORY.md").write_text("- [Missing](missing.md)\n", encoding="utf-8")
        for script in TOOLS:
            for flag in ("--help", "-h"):
                check(f"{state}: {script} {flag}", 0, scripts / script, flag)

    check("memory_fold.py without arguments still exits 1", 1, scripts / "memory_fold.py")

print("GREEN: all tests pass" if not fails else "RED: %d check(s) failed" % len(fails))
sys.exit(1 if fails else 0)
