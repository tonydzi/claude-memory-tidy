#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_common.py -- the few definitions every tool in this folder has to agree on.

WHY ONE FILE. "Is this note covered by a pointer?" was answered separately by the guard and by
the orphan coverer, and both answered with `filename in index_text`. That is a substring test:
an index that only points at `old-deploy.md` also "covered" `deploy.md`, so a real orphan stayed
invisible for as long as its longer namesake existed. The definition lives here once.

Not a command. Imported by the other scripts, so copy it together with them.
"""
import argparse
import contextlib
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
CONFLICT_MARK = ".sync-conflict-"
# A markdown link target: `](file.md)`, `](<my file.md>)`, `](file.md#part)`, `](file.md "title")`,
# `](plan (1).md)`: one pair of brackets inside the name is part of it.
LINK_RE = re.compile(r"\]\(\s*(?:<([^>\n]+)>|((?:[^()\n]|\([^()\n]*\))+?))(?:\s+\"[^\"\n]*\")?\s*\)")
SHELVES = ("MEMORY.md", "MEMORY-archive.md")


class ToolError(Exception):
    """A refusal with a reason a human can act on. Printed as one line, never a traceback."""


class ArgParser(argparse.ArgumentParser):
    """argparse exits 2 on a typo, but 2 means "found something" here. A typo exits 1."""

    def error(self, message):
        """Print usage and the reason, then exit 1."""
        self.print_usage(sys.stderr)
        self.exit(1, "%s: error: %s\n" % (self.prog, message))


def is_dir_or_denied(path):
    """Like os.path.isdir, but raises when access is denied instead of answering "no such folder"."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def utf8_output():
    """Make printing safe on consoles whose default encoding is not UTF-8 (old Windows)."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")


def read_text(path):
    """Text for judging, never for writing back: a BOM is dropped and bad bytes are replaced."""
    with io.open(path, encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def link_targets(text):
    """Every sibling file the text links to, as an exact file name.

    A target with a path separator points into another folder and covers nothing here. A URL is
    dropped by the same rule. `%20` is decoded. A [[wikilink]] is not a pointer: Claude writes
    those for notes that may not exist yet, so counting them would invent dead pointers.
    """
    out = set()
    for m in LINK_RE.finditer(text):
        name = (m.group(1) or m.group(2)).strip()
        if not name.endswith(".md"):        # `a.md#part` has an anchor, `c#-tips.md` is a name
            name = name.split("#", 1)[0].strip()
        name = unquote(name)
        name = name[2:] if name.startswith("./") else name
        if name.endswith(".md") and "/" not in name and "\\" not in name:
            out.add(name)
    return out


def shelf_files(mem_dir):
    """Files whose pointers count: the live index, the archive and every hub-*.md."""
    return [f for f in sorted(os.listdir(mem_dir))
            if (f in SHELVES or (f.startswith("hub-") and f.endswith(".md")))
            and CONFLICT_MARK not in f and os.path.isfile(os.path.join(mem_dir, f))]


def covered_notes(mem_dir):
    """Names of all notes some shelf of this folder links to."""
    out = set()
    for f in shelf_files(mem_dir):
        out |= link_targets(read_text(os.path.join(mem_dir, f)))
    return out


def load_pins():
    """Names of notes that must keep their line in MEMORY.md: memory_pins.txt next to the scripts,
    one per line, `.md` optional. No file means no pins. A # starts a comment at the beginning of a
    line or after a space; inside a name it belongs to the name, as in `c#-tips.md`."""
    path = os.path.join(HERE, "memory_pins.txt")
    if not os.path.exists(path):
        return set()
    names = {re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip() for line in read_text(path).splitlines()}
    return {n if n.endswith(".md") else n + ".md" for n in names if n}


def backup_root():
    """A local-only folder for backups: a .bak beside a note would ride along with your sync."""
    if os.environ.get("MEMORY_TIDY_BACKUP"):
        return os.path.abspath(os.path.expanduser(os.environ["MEMORY_TIDY_BACKUP"]))
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.path.expanduser("~/.local/state")
    return os.path.join(base, "claude-memory-backups")


@contextlib.contextmanager
def only_one(path):
    """Hold a lock for changing `path` and the files that go with it, or raise ToolError if another
    run holds it. The system drops the lock when the process ends, so a crash leaves nothing to clean.

    The lock file is empty and lives in the backup folder: next to the notes it would be synced. It
    guards against a second run on this machine, not against an editor or another machine."""
    path = os.path.normcase(os.path.realpath(path))
    folder = backup_root()
    os.makedirs(folder, exist_ok=True)
    name = "lock-%s" % hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()[:16]
    with open(os.path.join(folder, name), "ab") as f:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise ToolError("another run is changing %s (%s). Nothing written; run again" % (
                path, err.strerror))
        yield


def index_lock(folder):
    """The fold lock also guards every shelf in this folder, including the archive and hubs."""
    return only_one(os.path.join(folder, "MEMORY.md"))


def is_shelf_name(name):
    """Names of index files which share the fold lock."""
    return name in SHELVES or (name.startswith("hub-") and name.endswith(".md"))


def write_bytes_atomic(path, data, check=None):
    """Write through a temp file in the same folder and os.replace.

    check() runs when the temp file is already on disk, right before the swap, so a caller can
    refuse if somebody edited the target meanwhile. The window left is tiny, not zero.
    os.replace would turn a symlink into a plain file and ignore a read-only flag, so the link is
    followed first and a read-only file is refused.
    """
    path = os.path.realpath(path)
    if os.path.exists(path) and not os.access(path, os.W_OK):
        raise ToolError("%s is read-only, not changed" % path)
    fd, tmp = tempfile.mkstemp(prefix=".memtidy-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644
        os.chmod(tmp, mode)
        if check:
            check()
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)      # only still there if the swap did not happen


def append_lines(path, lines, header=b""):
    """Append lines under the shared index lock."""
    with index_lock(os.path.dirname(path)):
        append_lines_locked(path, lines, header)


def append_lines_locked(path, lines, header=b""):
    """Append text lines to a file without touching a byte already in it.

    Caller holds the folder's index_lock from the first read. Keeps the file's own line ending,
    and refuses if the file changed while we worked.
    """
    before = None
    if os.path.exists(path):
        with open(path, "rb") as f:
            before = f.read()
    old = header if before is None else before
    eol = b"\r\n" if b"\r\n" in old else b"\n"
    body = b"".join(line.encode("utf-8") + eol for line in lines)
    gap = b"" if not old or old.endswith(b"\n") else eol

    def unchanged():
        """Refuse to overwrite an edit that landed after we read the file."""
        now = None
        if os.path.exists(path):
            with open(path, "rb") as f:
                now = f.read()
        if now != before:
            raise ToolError("%s changed while this ran, nothing written to it; run again" % path)

    write_bytes_atomic(path, old + gap + body, unchanged)


def owned_dirs():
    """Memory folders this machine may write, as declared in memory_scope.json."""
    p = subprocess.run([sys.executable, os.path.join(HERE, "memory_scope.py"), "--list"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise ToolError(p.stderr.decode("utf-8", "replace").strip()
                        + "\n(or name one folder yourself with --dir)")
    return [os.path.dirname(line) for line in os.fsdecode(p.stdout).splitlines() if line.strip()]
