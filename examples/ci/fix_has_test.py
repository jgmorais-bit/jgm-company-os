#!/usr/bin/env python3
"""A fix only merges with a regression test.

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example; it is not the production code.

Usage: python3 fix_has_test.py BASE HEAD --title "pull request title"
  BASE and HEAD are git commits, never read as options; the title must not be empty. Any other form of the
  arguments ends with exit 2.
Exit 0 when fine; exit 1 with "fix without a regression test"; exit 2 when the arguments or git cannot be read.

The change is read from the version it started from (the merge base of BASE and HEAD) to HEAD. Its test files
are compared with every file the base and the version it started from ever had.

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- A change is a fix when its title or a commit message line has the word fix, fixes, fixed, fixing, bugfix or hotfix, in any case.
- A line that is exactly in the form git writes for a revert, Revert "...", is not a fix.
- A fix must add or change a test file: a file under tests/, test/ or __tests__/, or named test_*, *_test.*, *.test.* or *.spec.*.
- A test file counts only when its content is in no file of the base or of its history: a deleted, renamed or copied test, a test brought back from an older version, or a test whose permission alone changed, does not count.
- Only the commits of the change count: the change is read from the version it started from.
- A change made only of added or changed plain .md files is exempt, unless one sits in a folder that steers an agent or starts with a dot.
- Bad arguments or a git error end with exit 2, never with a pass.
"""
import re
import subprocess
import sys

RE_FIX = re.compile(r"\b(?:bug|hot)?fix(?:es|ed|ing)?\b", re.I)
RE_REVERT = re.compile(r'Revert ".*"')   # the whole line, in the form git writes: Revert "subject"
RE_TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|\.test\.[^/]+$|_test\.[^/]+$|\.spec\.[^/]+$", re.I)
RE_HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# a document that steers an agent, or is a rule, counts as behaviour, not as "just docs"
AGENT_FOLDERS = {"agents", "skills", "commands", "hooks", "rules", "prompts"}
AGENT_NAMES = ("claude", "skill", "agents", "rules_", "policy_")
STATUSES = ("A", "M", "D", "T")   # what `git diff --no-renames` reports; anything else is an error
FILE_MODES = ("100644", "100755")  # a regular file; a link or a submodule is not a test file


class Usage(Exception):
    pass


def is_fix(title, messages=()):
    """A title or commit message line that is a fix. A line that is exactly git's form Revert "..." is not."""
    return any(not RE_REVERT.fullmatch(t) and RE_FIX.search(t) for t in [title, *messages] if t)


def is_test_file(path):
    return bool(RE_TEST.search(path))


def only_plain_docs(files):
    """files: list of (status, path). True only if every file is a plain .md, added or modified."""
    if not files:
        return False
    for status, path in files:
        parts = path.lower().split("/")
        if status not in ("A", "M") or not path.lower().endswith(".md"):
            return False
        if any(p in AGENT_FOLDERS or p.startswith(".") for p in parts[:-1]) or parts[-1].startswith(AGENT_NAMES):
            return False
    return True


def verdict(title, messages, files, fresh):
    """None if it passes; the refusal text if not. fresh: the paths whose content is in no earlier file."""
    if not is_fix(title, messages):
        return None
    if only_plain_docs(files):
        return None
    if any(status in ("A", "M", "T") and is_test_file(path) and path in fresh for status, path in files):
        return None
    return "fix without a regression test"


def parse_args(argv):
    """(base, head, title). Raises Usage unless argv is exactly BASE HEAD --title TITLE."""
    if len(argv) != 4 or argv[2] != "--title" or not all(argv):
        raise Usage("usage: fix_has_test.py BASE HEAD --title TITLE")
    return argv[0], argv[1], argv[3]


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])} failed")
    return r.stdout.decode("utf-8")


def full_hash(output):
    value = output.strip()
    if not RE_HASH.fullmatch(value):
        raise RuntimeError("unexpected git output")
    return value


def changed_files(raw):
    """(status, path) from `git diff --name-status --no-renames -z`."""
    fields = raw.split("\x00")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        raise RuntimeError("unexpected git diff output")
    files = list(zip(fields[0::2], fields[1::2]))
    if any(status not in STATUSES or not path for status, path in files):
        raise RuntimeError("unexpected git diff output")
    return files


def tree(raw):
    """{path: (mode, object)} from `git ls-tree -r -z --full-tree`."""
    entries = {}
    for field in raw.split("\x00"):
        if not field:
            continue
        meta, sep, path = field.partition("\t")
        parts = meta.split(" ")
        if not sep or not path or len(parts) != 3:
            raise RuntimeError("unexpected git ls-tree output")
        entries[path] = (parts[0], parts[2])
    return entries


def main(argv):
    try:
        base, head, title = parse_args(argv)
        base = full_hash(git("rev-parse", "--verify", "--end-of-options", base + "^{commit}"))
        head = full_hash(git("rev-parse", "--verify", "--end-of-options", head + "^{commit}"))
        start = full_hash(git("merge-base", "--end-of-options", base, head))
        messages = [line for line in git("log", "--format=%B%x00", "--end-of-options", f"{base}..{head}")
                    .replace("\x00", "\n").splitlines() if line.strip()]
        files = changed_files(git("diff", "--name-status", "--no-renames", "-z", "--no-color",
                                  "--end-of-options", start, head))
        before = set(git("rev-list", "--objects", "--no-object-names", "--end-of-options", base, start).split())
        if not before or not all(RE_HASH.fullmatch(obj) for obj in before):
            raise RuntimeError("unexpected git rev-list output")
        after = tree(git("ls-tree", "-r", "-z", "--full-tree", "--end-of-options", head))
        fresh = {path for path, (mode, obj) in after.items() if mode in FILE_MODES and obj not in before}
    except Exception as exc:   # never passes silently
        print(f"error: {exc}", file=sys.stderr)
        return 2
    reason = verdict(title, messages, files, fresh)
    if reason:
        print("refused: " + reason)
        return 1
    print("ok: not a fix, or a fix with a test, or docs only")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
