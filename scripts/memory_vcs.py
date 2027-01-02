#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memory_vcs.py -- a private git history for a memory folder, kept OUTSIDE that folder.

WHY. An agent rewrites its notes in place, a sync tool replaces them, and the previous text is
gone. A .git inside the memory folder would be synced to other machines and corrupted there. So
the git directory lives elsewhere and only its work tree points at the memory folder: nothing is
added to the folder itself (during a restore a hidden temp file exists for a moment).

    memory_vcs.py snapshot [--dir DIR | --all] [--reason TEXT]   record what changed
    memory_vcs.py log      [NOTE]                                 list snapshots
    memory_vcs.py diff     NOTE [--rev REV]                       REV (default HEAD) vs disk
    memory_vcs.py show     NOTE --rev REV                         exact bytes of an old version
    memory_vcs.py restore  NOTE --rev REV [--apply]               preview, or bring it back

Without --dir a command uses the only memory folder that has notes; if there are several it asks
you to choose. restore writes only with --apply, and records the current text first.

Only top-level *.md files are tracked. No network, no remote, your own git config and hooks are
ignored. Needs git 2.25 or newer.

Env:  MEMORY_VCS_HOME (default ~/.local/share/memory-vcs),
      MEMORY_PROJECTS_ROOT (default ~/.claude/projects)
Exit: 0 done / 1 failed, with a reason.
"""
import argparse
import contextlib
import difflib
import hashlib
import os
import re
import subprocess
import sys
import time
import unicodedata

from memory_common import (CONFLICT_MARK, ArgParser, ToolError, is_dir_or_denied, index_lock, is_shelf_name, utf8_output,
                           write_bytes_atomic)

try:
    import fcntl
except ImportError:             # Windows has no fcntl; msvcrt gives the same exclusive lock
    fcntl = None
    import msvcrt

LOCK_WAIT = 10.0                # seconds to wait for another snapshot of the same folder
GIT_LIMIT = 120                 # seconds before a hung git is killed
READY = "memory-vcs-ready"      # written last, so a half-created history is simply redone


# ---------------------------------------------------------------- folders and names
def vcs_home():
    """Where all histories live."""
    return os.path.abspath(os.path.expanduser(
        os.environ.get("MEMORY_VCS_HOME") or "~/.local/share/memory-vcs"))


def repo_path(folder):
    """Git directory for a folder: a readable slug plus a hash, so two paths never merge."""
    real = os.path.normcase(folder)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", real).strip("-")[-60:]
    return os.path.join(vcs_home(), "%s-%s.git" % (
        slug, hashlib.sha256(real.encode("utf-8", "surrogatepass")).hexdigest()[:10]))


def has_repo(folder):
    """True when the history was created completely."""
    return os.path.exists(os.path.join(repo_path(folder), READY))


def is_note(name):
    """Tracked names: *.md, but no hidden files, no sync-conflict copies, no backups."""
    return (name.endswith(".md") and not name.startswith(".")
            and CONFLICT_MARK not in name and ".bak" not in name)


def is_plain(path):
    """A regular file. A symlink could point at content that is not a note, so it is skipped."""
    return os.path.isfile(path) and not os.path.islink(path)


def disk_notes(folder):
    """Notes present right now on the top level of the folder."""
    return {n for n in os.listdir(folder) if is_note(n) and is_plain(os.path.join(folder, n))}


def live_folders():
    """Memory folders worth tracking. Claude Code creates many empty ones; those are skipped."""
    root = os.path.expanduser(os.environ.get("MEMORY_PROJECTS_ROOT") or "~/.claude/projects")
    names_here = sorted(os.listdir(root)) if os.path.isdir(root) else []

    def exists(path):
        try:
            return is_dir_or_denied(path)
        except OSError:
            return True         # denied, not absent
    found = [os.path.join(root, n, "memory") for n in names_here if not n.startswith(".")]
    real = sorted({os.path.realpath(p) for p in found if exists(p)})

    def worth(folder):
        try:
            return disk_notes(folder) or has_repo(folder)
        except OSError:
            return True         # keep it: the command then reports this folder and does the others
    return [d for d in real if worth(d)]


def note_name(folder, note):
    """Turn `slug`, `slug.md` or a full path into the exact file name in this folder.

    macOS may store an accented letter as two code points while git compares bytes, so an exact
    match wins and otherwise one unique match after Unicode normalisation is accepted.
    """
    parent, name = os.path.split(note)
    if parent and os.path.realpath(parent) != folder:
        raise ToolError("%s is not in %s" % (note, folder))
    name = name if name.endswith(".md") else name + ".md"
    if not is_note(name) or "\\" in name:
        raise ToolError("not a memory note: %s" % note)
    known = disk_notes(folder)
    if has_repo(folder):
        known |= names(git(folder, ["log", "--format=", "--name-only", "-z"]))
    if name in known:
        return name
    want = unicodedata.normalize("NFC", name)
    alike = [n for n in known if unicodedata.normalize("NFC", n) == want]
    if len(alike) != 1:
        raise ToolError("no such note on disk or in the history: %s" % name)
    return alike[0]


# ---------------------------------------------------------------- git and the lock
def git(folder, args, stdin=b"", check=True):
    """Run git over the folder with the user's config, hooks and GIT_* variables cut off."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update({
        "GIT_DIR": repo_path(folder), "GIT_WORK_TREE": folder,
        # git before 2.32 does not know GIT_CONFIG_GLOBAL and reads ~/.gitconfig: move ~ away.
        "HOME": vcs_home(), "XDG_CONFIG_HOME": vcs_home(),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        "GIT_LITERAL_PATHSPECS": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",
        "GIT_AUTHOR_NAME": "memory-vcs", "GIT_AUTHOR_EMAIL": "memory-vcs@localhost",
        "GIT_COMMITTER_NAME": "memory-vcs", "GIT_COMMITTER_EMAIL": "memory-vcs@localhost"})
    cmd = ["git"]
    for item in ("commit.gpgsign=false", "gc.autoDetach=false", "maintenance.autoDetach=false",
                 "core.hooksPath=" + os.devnull, "core.excludesFile=" + os.devnull,
                 "core.attributesFile=" + os.devnull, "core.autocrlf=false",
                 "core.fileMode=false", "core.precomposeunicode=false",
                 "core.ignorecase=false", "core.longpaths=true", "core.fsmonitor=false"):
        cmd += ["-c", item]
    try:
        done = subprocess.run(cmd + args, input=stdin, env=env, cwd=folder, timeout=GIT_LIMIT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.TimeoutExpired:
        raise ToolError("git %s took longer than %d s" % (args[0], GIT_LIMIT))
    except OSError as err:
        raise ToolError("git did not start: %s" % err)
    if done.returncode == 0:
        return done.stdout
    if check:
        raise ToolError("git %s: %s" % (
            args[0], done.stderr.decode("utf-8", "replace").strip()[:500]))
    return None


def names(raw):
    """Split git's NUL-separated file list."""
    return {os.fsdecode(x) for x in raw.split(b"\0") if x}


@contextlib.contextmanager
def locked(folder):
    """One writer per history. The OS drops the lock with the process, so it cannot go stale."""
    home, repo = vcs_home(), repo_path(folder)
    if (os.path.realpath(home) + os.sep).startswith(folder + os.sep):
        raise ToolError("MEMORY_VCS_HOME is inside the memory folder; put it somewhere else")
    os.makedirs(home, mode=0o700, exist_ok=True)
    fd = os.open(repo[:-4] + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        until = time.monotonic() + LOCK_WAIT
        while True:
            try:
                if fcntl:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= until:
                    raise ToolError("the history is busy with another snapshot")
                time.sleep(0.03)
        # A git killed half way leaves its own lock files and every later run would fail. We
        # hold our lock, and no git of ours lives longer than GIT_LIMIT, so older ones are dead.
        for rel in ("index.lock", "HEAD.lock", os.path.join("refs", "heads", "main.lock")):
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(os.path.join(repo, rel)) > GIT_LIMIT + 5:
                    os.unlink(os.path.join(repo, rel))
        if not has_repo(folder):
            create_repo(folder, repo)
        yield
    finally:
        os.close(fd)


def create_repo(folder, repo):
    """Create the history with an empty first commit; the marker file goes last."""
    os.makedirs(repo, mode=0o700, exist_ok=True)
    git(folder, ["init", "-q", "--template="])
    git(folder, ["symbolic-ref", "HEAD", "refs/heads/main"])
    os.makedirs(os.path.join(repo, "info"), exist_ok=True)
    # Store bytes as they are, even if a .gitattributes ever lands in the memory folder.
    with open(os.path.join(repo, "info", "attributes"), "w", encoding="utf-8") as f:
        f.write("* -text -filter -ident -working-tree-encoding\n")
    if git(folder, ["rev-parse", "-q", "--verify", "HEAD"], check=False) is None:
        git(folder, ["commit", "-q", "--allow-empty", "-m", "history starts here"])
    with open(os.path.join(repo, READY), "w", encoding="utf-8") as f:
        f.write(folder + "\n")


# ---------------------------------------------------------------- operations
def unsaved(folder):
    """Notes whose state on disk differs from the last snapshot: new, edited or deleted."""
    # A note replaced by a symlink or a folder is left alone, not recorded as a deletion.
    odd = {n for n in os.listdir(folder)
           if is_note(n) and not is_plain(os.path.join(folder, n))}
    tracked = names(git(folder, ["ls-files", "-z"]))
    changed = names(git(folder, ["diff", "--name-only", "--no-renames", "-z", "HEAD"]))
    return sorted((changed | (disk_notes(folder) - tracked)) - odd)


def commit(folder, reason, only=None):
    """Under the lock: record all changed notes, or just `only`. -> (revision or None, files)."""
    files = [n for n in unsaved(folder) if only is None or n == only]
    if not files:
        return None, []
    spec = b"\0".join(os.fsencode(n) for n in files)
    stdin_spec = ["--pathspec-from-file=-", "--pathspec-file-nul"]
    git(folder, ["add", "-A", "-f"] + stdin_spec, spec)
    title = re.sub(r"\s+", " ", reason).strip()[:200] or "changed: " + ", ".join(files[:3]) + (
        " and %d more" % (len(files) - 3) if len(files) > 3 else "")
    git(folder, ["commit", "-q", "--only", "-m", title] + stdin_spec, spec)
    return git(folder, ["rev-parse", "HEAD"]).decode().strip(), files


def snapshot(folder, reason=""):
    """Record the current state of a folder."""
    with locked(folder):
        return commit(folder, reason)


def need_repo(folder):
    """Reading never creates a history; it says that there is none."""
    if not has_repo(folder):
        raise ToolError("no history yet for %s; run snapshot first" % folder)


def show(folder, name, rev):
    """Exact bytes of a note at a revision."""
    need_repo(folder)
    if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_~^]*$", rev):
        raise ToolError("not a revision: %s" % rev)
    data = git(folder, ["cat-file", "blob", os.fsencode(rev + ":" + name)], check=False)
    if data is None:
        raise ToolError("revision %s has no %s" % (rev, name))
    return data


def read_note(path):
    """Bytes on disk, or None when the note does not exist."""
    if not os.path.lexists(path):
        return None
    if not is_plain(path):
        raise ToolError("not a regular file: %s" % path)
    with open(path, "rb") as f:
        return f.read()


def text_diff(old, new, old_label, new_label):
    """Unified diff of two byte strings; None means the note does not exist on that side."""
    def lines(data):
        """Lines with a visible carriage return, so a line-ending change does not look empty."""
        text = (data or b"").decode("utf-8", "replace")
        return [x.replace("\r", "^M") for x in text.split("\n")] if text else []
    old_label += " (no such note)" if old is None else ""
    new_label += " (no such note)" if new is None else ""
    if old is None and new == b"" or new is None and old == b"":
        return "--- %s\n+++ %s\n(the note is empty)" % (old_label, new_label)
    return "\n".join(difflib.unified_diff(lines(old), lines(new), old_label, new_label,
                                          lineterm=""))


def restore(folder, name, rev, apply=False):
    """Bring a note back to a revision. -> (diff, revision holding the replaced text or None).

    With apply: snapshot the current text, prove that the history can return it byte for byte,
    swap the file, snapshot again. If any step before the swap fails, the note is not touched.
    """
    with index_lock(folder) if apply and is_shelf_name(name) else contextlib.nullcontext():
        return restore_locked(folder, name, rev, apply)


def restore_locked(folder, name, rev, apply):
    path = os.path.join(folder, name)
    target = show(folder, name, rev)        # read before our own snapshot moves HEAD
    if apply:
        rev = git(folder, ["rev-parse", "--short", rev]).decode().strip()   # "HEAD" ages badly
    current = read_note(path)
    diff = text_diff(current, target, "on disk now", "revision " + rev)
    if not apply or current == target:
        return diff, None
    with locked(folder):
        commit(folder, "before restoring %s to %s" % (name, rev), name)
        kept = read_note(path)
        saved = git(folder, ["rev-parse", "HEAD"]).decode().strip()
        if kept is not None and show(folder, name, "HEAD") != kept:
            raise ToolError("the note is being edited right now, nothing restored")

        def unchanged():
            """Last look before the swap: is the text on disk still the one we recorded?"""
            if read_note(path) != kept:
                raise ToolError("the note is being edited right now, nothing restored")

        write_bytes_atomic(path, target, unchanged)
        commit(folder, "restored %s to %s" % (name, rev), name)
    return diff, saved


# ---------------------------------------------------------------- command line
def pick_folder(args):
    """The folder from --dir, or the only one that has notes."""
    if args.dir:
        real = os.path.realpath(os.path.expanduser(args.dir))
        if not os.path.isdir(real):
            raise ToolError("no such folder: %s" % args.dir)
        return real
    found = live_folders()
    if len(found) == 1:
        return found[0]
    raise ToolError("found %d memory folders, choose one with --dir%s" % (
        len(found), "".join("\n  " + d for d in found)))


def run(args):
    """Execute one parsed command and return the exit code."""
    if args.cmd == "snapshot":
        code = 0
        folders = live_folders() if args.all else [pick_folder(args)]
        if not folders:
            raise ToolError("no memory folder with notes found, nothing was recorded")
        for folder in folders:
            try:
                rev, files = snapshot(folder, args.reason)
                print("%s  %d note(s)  %s" % (rev[:10] if rev else "no change ", len(files), folder))
            except (ToolError, OSError) as err:     # one bad folder must not stop the others
                code = 1
                print("FAILED: %s: %s" % (folder, err), file=sys.stderr)
        return code
    folder = pick_folder(args)
    need_repo(folder)
    if args.cmd == "log":
        tail = ["--", note_name(folder, args.note)] if args.note else ["-50"]
        out = git(folder, ["log", "--format=%h  %cd  %s", "--date=format:%Y-%m-%d %H:%M"] + tail)
        print(out.decode("utf-8", "replace"), end="")
        return 0
    name = note_name(folder, args.note)
    if args.cmd == "show":
        sys.stdout.buffer.write(show(folder, name, args.rev))
    elif args.cmd == "diff":
        print(text_diff(show(folder, name, args.rev), read_note(os.path.join(folder, name)),
                        "revision " + args.rev, "on disk now") or "no difference")
    else:
        diff, saved = restore(folder, name, args.rev, args.apply)
        print(diff or "no difference, nothing to restore")
        if saved:
            print("\nrestored. To undo: memory_vcs.py restore %s --rev %s --apply%s"
                  % (name, saved[:10], ' --dir "%s"' % folder if args.dir else ""))
        elif diff:
            print("\npreview only, nothing written; add --apply to restore")
    return 0


def main(argv=None):
    """Parse the command line. Reasons go to stderr as one line."""
    utf8_output()
    ap = ArgParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("snapshot", "log", "diff", "show", "restore"):
        p = sub.add_parser(cmd)
        p.add_argument("--dir", help="the memory folder")
        if cmd == "snapshot":
            p.add_argument("--all", action="store_true", help="every memory folder with notes")
            p.add_argument("--reason", default="", help="one line for the log")
        elif cmd == "log":
            p.add_argument("note", nargs="?")
        else:
            p.add_argument("note")
            p.add_argument("--rev", required=cmd != "diff", default="HEAD")
        if cmd == "restore":
            p.add_argument("--apply", action="store_true", help="really write the note")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except (ToolError, OSError) as err:
        print("FAILED: %s" % err, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
