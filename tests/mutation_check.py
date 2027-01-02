#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Do the tests notice broken code? Each row below breaks one safety property in a throwaway copy
of scripts/ and expects the matching test file to fail. A row that stays green is a hole in the
tests. Your working tree is not touched. Run: python3 tests/mutation_check.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# (test file, script, original text, broken text, what the break means)
MUTATIONS = [
    ("test_memory_vcs.py", "memory_vcs.py",
     'commit(folder, "before restoring %s to %s" % (name, rev), name)', "pass",
     "restore forgets to save the current text"),
    ("test_memory_vcs.py", "memory_vcs.py", "if not apply or current == target:",
     "if current == target:", "restore writes without --apply"),
    ("test_memory_vcs.py", "memory_vcs.py", '"* -text -filter', '"* text=auto -filter',
     "git rewrites line endings"),
    ("test_memory_conflict_heal.py", "memory_conflict_heal.py", "if add and self.apply:",
     "if add:", "preview writes the index"),
    ("test_memory_conflict_heal.py", "memory_conflict_heal.py", "        return not only\n",
     "        return True\n", "a disputed copy counts as absorbed"),
    ("test_memory_conflict_heal.py", "memory_conflict_heal.py",
     "if os.path.exists(os.path.join(self.backup, name)):", "if False:",
     "the second merge overwrites the backup"),
    ("test_memory_harvest.py", "memory_harvest.py",
     'r["status"], r["dest"] = "DIFFERENT", side', 'r["status"], r["dest"] = "NEW", twin',
     "a different namesake is treated as new"),
    ("test_memory_harvest.py", "memory_harvest.py", "elif len(versions[key]) > 1:", "elif False:",
     "two sources with one name are not seen as a clash"),
    ("test_memory_harvest.py", "memory_harvest.py", "elif brought and not recarry:", "elif False:",
     "resolved copies come back"),
    ("test_memory_inject_lint.py", "memory_inject_lint.py",
     'return text[:4] + "***"', "return text", "secrets are printed"),
    ("test_memory_inject_lint.py", "memory_inject_lint.py",
     'line = html.unescape(INVISIBLE.sub("", line))', "line = html.unescape(line)",
     "a zero-width character hides a phrase"),
    ("test_memory_inject_lint.py", "memory_inject_lint.py",
     "new = [text for key, text in findings if key not in known]",
     "new = [text for key, text in findings]", "the baseline is ignored"),
    ("test_memory_coverage.py", "memory_orphan_cover.py", "and f not in covered)",
     "and f not in str(covered))", "coverage is a substring test again"),
    ("test_memory_coverage.py", "memory_orphan_cover.py", "        return link_only(title, target)\n",
     '        return ("- [%s](%s)" % (title, target))[:MAX_LINE]\n', "a long file name is cut"),
    ("test_memory_coverage.py", "memory_guard.py", "- covered)\n    live",
     "- covered - covered) if False else []\n    live", "the guard ignores conflict-only notes"),
    ("test_memory_coverage.py", "memory_orphan_cover.py", "    target = link_name(fname)\n",
     "    target = fname\n", "an odd file name is covered again on every run"),
    ("test_memory_conflict_heal.py", "memory_common.py", "    path = os.path.realpath(path)\n", "",
     "a symlinked index is replaced by a plain file"),
    ("test_memory_inject_lint.py", "memory_inject_lint.py", "onerror=stop", "onerror=None",
     "a locked folder is skipped in silence"),
    ("test_memory_epistemic_statements.py", "memory_epistemic.py",
     "    hay = statement_text(text)\n", '    hay = text or ""\n', "code is read as a statement"),
    ("test_memory_focus.py", "memory_focus.py", "        if len(seen) > SWEEP:\n", "        if False:\n",
     "a cleanup that walks the folder counts as use"),
    ("test_memory_focus.py", "memory_focus.py", 'if not stamp or stamp >= state[name]["since"]]', "]",
     "a freshly archived note bounces back"),
    ("test_memory_focus.py", "memory_focus.py", 'if not INTO_RE.search(', "if not (lambda *a: None)(",
     "writing a note counts as opening it"),
    ("test_memory_focus.py", "memory_focus.py", "(?<![\\w.-])%s/memory/", "(?:)%s/memory/",
     "a namesake in another project counts"),
    ("test_memory_focus.py", "memory_focus.py",
     '            unreadable.append("%s: %s" % (path, err.strerror))\n    use, sweeps',
     "            pass\n    use, sweeps", "a locked transcript is skipped in silence"),
    ("test_memory_focus.py", "memory_focus.py", "    if not files:\n", "    if False:\n",
     "no transcripts looks like a quiet day"),
    ("test_memory_focus.py", "memory_focus.py", "    if args.apply and not unreadable:",
     "    if True:", "a preview writes"),
    ("test_memory_focus.py", "memory_focus.py",
     'if head.startswith("---") and CLOSED_RE.search(head):', "if False:",
     "a superseded note is proposed"),
    ("test_memory_focus.py", "memory_focus.py", 'if "declined_since" in state[name]:', "if False:",
     "declined proposals immediately bounce back"),
    ("test_memory_focus.py", "memory_tidy.sh", 'FOCUS="${MEMORY_TIDY_FOCUS:-0}"', "FOCUS=1",
     "the detector runs without being asked"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py",
     'if have.get("authored_by") or have.get("author"):', "if False:", "an author is signed over"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py",
     "created is not None and time.time() - created < FRESH", "True", "an old note gets a new author"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", '    if data.get("agent_id"):',
     '    if False:', "a subagent is signed with its parent's model"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", "    if not apply:\n",
     "    if False:\n", "a preview writes the note"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", "if not VALUE_RE.match(value):",
     "if False:", "a value breaks the header"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", " | 0o600)", ")",
     "a read-only note leaves a backup that blocks the next one"),
    ("test_memory_fold_budget.py", "memory_fold.py", "    if not args.apply:\n", "    if False:\n",
     "a fold preview writes"),
    ("test_memory_fold_budget.py", "memory_fold.py",
     'self.text.rstrip("\\n").split("\\n")', "self.text.splitlines()",
     "a line is cut at an unusual separator"),
    ("test_memory_fold_budget.py", "memory_fold.py", "for h in hubs if h not in linked]",
     "for h in hubs]", "a second line for the same hub"),
    ("test_memory_fold_budget.py", "memory_fold.py", "        if now != self.raw:\n",
     "        if False:\n", "an edit made meanwhile is overwritten"),
    ("test_memory_fold_budget.py", "memory_fold.py", "            if pinned:\n",
     "            if False:\n", "a pinned entry is folded"),
    ("test_memory_fold_budget.py", "memory_fold.py", "for x in sorted(before - after)]",
     "for x in []]", "a lost pointer is not noticed"),
    ("test_memory_fold_budget.py", "memory_fold.py", "            out[-1] += blank + [i]\n",
     "            pass\n", "nested lines lose their entry"),
    ('test_memory_focus.py', 'memory_focus.py',
     'command, max(0, m.start() - 1024), m.start())',
     'command[m.start():])', 'a write to a path with a space counts as opening'),
    ('test_memory_focus.py', 'memory_focus.py',
     'unicodedata.normalize("NFC", name)',
     'name', 'two spellings of an accent are two notes'),
    ('test_memory_focus.py', 'memory_focus.py',
     'r"(?<![\\w.-])%s/memory/(',
     'r"(?:[^\\s]*/)?(?<![\\w.-])%s/memory/(', 'a huge command stalls the run'),
    ('test_memory_focus.py', 'memory_focus.py',
     'if os.path.basename(folder) != "memory":',
     'if False:', 'a wrong folder looks quiet'),
    ('test_memory_focus.py', 'memory_common.py',
     'r"(?:^|\\s)#"',
     '"#"', '# cuts a pinned name'),
    ('test_memory_author_stamp.py', 'memory_author_stamp.py',
     '(?:(?<!>)>',
     '(?:>', 'appending counts as creating'),
    ('test_memory_author_stamp.py', 'memory_author_stamp.py',
     '(?!---[ \\t]*\\r?\\n)(.*?)',
     '(.*?)', 'an empty header reaches into the body'),
    ('test_memory_author_stamp.py', 'memory_author_stamp.py',
     '            os.lstat(os.path.join(folder, name))    #',
     '            #', 'a locked folder looks empty'),
    ('test_memory_author_stamp.py', 'memory_author_stamp.py',
     'if value and not have.get(key):',
     'if value:', 'a key is written twice'),
    ('test_memory_fold_budget.py', 'memory_fold.py',
     'not os.access(os.path.realpath(f.path), os.W_OK)',
     'False', 'a read-only index leaves lines in the hub'),
    ('test_memory_fold_budget.py', 'memory_fold.py',
     '<= max(2, level)',
     '<= 2', 'a neighbour subsection is folded'),
    ('test_memory_fold_budget.py', 'memory_fold.py',
     'return self.bom + text',
     'return text', 'the BOM is dropped'),
    ('test_memory_fold_budget.py', 'memory_fold.py',
     'if x.startswith("## ")), len(kept))',
     'if x.startswith("## ") or first_link(x)), len(kept))', 'the hub heading takes over loose entries'),
    ('test_memory_fold_budget.py', 'memory_fold.py', 'with index_lock(os.path.dirname(path)) if writes else',
     'with', 'two folds at once lose lines'),
    ("test_memory_index_lock.py", "memory_common.py",
     'return only_one(os.path.join(folder, "MEMORY.md"))',
     'return contextlib.nullcontext()', "other shelf writers ignore the fold lock"),
    ("test_memory_fold_budget.py", "memory_fold.py", 'if "\\n%s\\n" % e not in have]', "]",
     "a retry adds the same lines to the hub again"),
    ("test_memory_fold_budget.py", "memory_fold.py", "if protected:", "if False:",
     "the mapping moves a pinned note"),
    ("test_memory_focus.py", "memory_tidy.sh", 'if [ -n "$BAD" ]; then', "if false; then",
     "a failed detector looks like a quiet day"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", " and os.path.samefile(where, folder):", ":",
     "a namesake in another folder signs the note"),
    ("test_memory_author_stamp.py", "memory_author_stamp.py", " or MOVES_RE.search(command):", ":",
     "a relative path after cd is resolved in the wrong folder"),
    ("test_memory_epistemic_statements.py", "memory_epistemic.py", "n.slug in settled or ", "",
     "the heir is reported as an open twin"),
]


def main():
    """Run every mutation, return 1 if a test stayed green or a mutation no longer applies."""
    bad = 0
    for test, script, old, new, meaning in MUTATIONS:
        with tempfile.TemporaryDirectory(prefix="mut-") as tmp:
            copy = os.path.join(tmp, "scripts")
            shutil.copytree(os.path.join(HERE, "..", "scripts"), copy,
                            ignore=shutil.ignore_patterns("__pycache__"))
            path = os.path.join(copy, script)
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
            if text.count(old) != 1:
                bad += 1
                print("STALE   %s: %s" % (script, meaning))
                continue
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text.replace(old, new))
            p = subprocess.run([sys.executable, os.path.join(HERE, test)], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env=dict(os.environ,
                                                                  MEMORY_TIDY_SCRIPTS=copy))
            out = p.stdout.decode("utf-8", "replace")
            caught = p.returncode != 0 and "  FAIL " in out
            bad += not caught
            first = next((x[7:].split("  -- ")[0] for x in out.splitlines()
                          if x.startswith("  FAIL ")), out.strip()[-200:])
            print("%s %s: %s\n          red check: %s" % ("caught " if caught else "MISSED ",
                                                         script, meaning, first))
    print("\n%s" % ("RED: %d mutation(s) not caught" % bad if bad
                    else "GREEN: all %d mutations caught" % len(MUTATIONS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
