"""Exercise the fold CLI against invented notes; the dry run must not change any file."""
import json
import tempfile
from pathlib import Path

from _harness import check, finish, run

MARKER = "## 🗂 Hubs\n"
SPOKE = "- [A](a.md)\n"
HOOK = "synthetic note detail"
HUB_LINE = "- [Demo](hub-demo.md) — " + HOOK + "\n"


def preview(name, index, expected_counts=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "MEMORY.md").write_bytes(index)
        (root / "a.md").write_bytes(b"synthetic note body")
        mapping = {"hubs": {"hub-demo.md": {"title": "Demo", "hook": HOOK, "slugs": ["a"]}}}
        (root / "map.json").write_text(json.dumps(mapping), encoding="utf-8")

        def snapshot():
            return {p.name: p.read_bytes() for p in root.iterdir()}

        before = snapshot()
        rc, output = run("memory_fold.py", "--index", str(root / "MEMORY.md"),
                         "--map", str(root / "map.json"), "--dry-run")
        warnings = [line for line in output.splitlines() if line.startswith("advisory:")]
        expected = ["advisory: MEMORY.md would grow to %s. Later entries may not load at session start."
                    % expected_counts] if expected_counts else []
        check(name, rc == 0 and "dry-run: nothing written" in output and before == snapshot()
              and warnings == expected
              and HOOK not in output and "synthetic note body" not in output, output)


# One spoke becomes one hub line. A new hub section adds two more lines.
preview("exactly 200 lines stays quiet", ("x\n" * 197 + SPOKE).encode())
preview("crossing 200 lines warns", ("x\n" * 198 + SPOKE).encode(), "201 lines (limit: 200)")
preview("an existing overflow growing warns", ("x\n" * 200 + SPOKE).encode(), "203 lines (limit: 200)")
preview("unchanged overflow stays quiet", (MARKER + "x\n" * 201).encode())
preview("shorter but still overflowing stays quiet",
        (MARKER + "x\n" * 201 + (SPOKE.rstrip() + " extra synthetic text\n") * 3).encode())

preview("trailing blank lines removed by the fold do not trigger a warning",
        ("x\n" * 197 + SPOKE + "\n" * 4).encode())
big = ("界" * 8400 + "\n" + "x\n" * 197 + SPOKE).encode()
projected = len(big) - len(SPOKE.encode()) + len(("\n" + MARKER + HUB_LINE).encode())
preview("both increasing limits appear in one advisory", big,
        "201 lines (limit: 200); %d UTF-8 bytes (limit: 25000)" % projected)
# Collapsing multiple spokes can still grow bytes if the hub pointer is longer.
mixed = (MARKER + "x\n" * 200 + SPOKE * 2 + "界" * 8400 + "\n").encode()
projected = len(mixed) - 2 * len(SPOKE.encode()) + len(HUB_LINE.encode())
preview("ignore shrinking line overflow when the byte overflow grows", mixed,
        "%d UTF-8 bytes (limit: 25000)" % projected)

# Use UTF-8 bytes, not characters: with an existing section the line count stays fixed.
def sized_index(projected_bytes):
    overhead = len((MARKER + HUB_LINE + "\n").encode())
    count, rest = divmod(projected_bytes - overhead, 3)
    return (MARKER + SPOKE + "界" * count + "x" * rest + "\n").encode()


preview("exactly 25,000 bytes stays quiet", sized_index(25000))
preview("crossing 25,000 bytes warns", sized_index(25001), "25001 UTF-8 bytes (limit: 25000)")
# Current writer preserves CRLF and BOM. Count exactly the bytes it would write.
crlf = b"\xef\xbb\xbf" + sized_index(24995).replace(b"\n", b"\r\n")
preview("CRLF and BOM count toward the startup byte budget", crlf,
        "25001 UTF-8 bytes (limit: 25000)")
preview("Unicode line separators in notes are not new physical lines",
        ("x\u2028x\n" * 100 + SPOKE).encode())
preview("discarding existing trailing blanks does not count as growth",
        ("x\n" * 198 + SPOKE + "\n" * 4).encode())
finish()
