#!/usr/bin/env python3
"""A fix only merges with a regression test.

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example; it is not the production code.

Usage: python3 fix_has_test.py BASE HEAD --title "pull request title"
  BASE and HEAD are git commits, never read as options; the title must not be empty. Any other form of the
  arguments ends with exit 2.
Exit 0 when fine; exit 1 with "fix without a regression test"; exit 2 when the arguments or git cannot be read.

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- A change is a fix when its title or a commit message line has the word fix, fixes, fixed, fixing, bugfix or hotfix, in any case.
- A line that starts with Revert is not a fix.
- A fix must add or change a test file: a file under tests/, test/ or __tests__/, or named test_*, *_test.*, *.test.* or *.spec.*.
- A deleted test, or a test renamed or copied without a change, does not count.
- A change made only of added or changed plain .md files is exempt, unless one sits in a folder that steers an agent or starts with a dot.
- Bad arguments or a git error end with exit 2, never with a pass.
"""
import re
import subprocess
import sys

RE_FIX = re.compile(r"\b(?:bug|hot)?fix(?:es|ed|ing)?\b", re.I)
RE_REVERT = re.compile(r"^\s*revert\b", re.I)
RE_TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|\.test\.[^/]+$|_test\.[^/]+$|\.spec\.[^/]+$", re.I)
# a document that steers an agent, or is a rule, counts as behaviour, not as "just docs"
AGENT_FOLDERS = {"agents", "skills", "commands", "hooks", "rules", "prompts"}
AGENT_NAMES = ("claude", "skill", "agents", "rules_", "policy_")
UNCHANGED_COPY = ("R100", "C100")   # renamed or copied with no change in the content


class Usage(Exception):
    pass


def is_fix(title, messages=()):
    """A title or commit message line that is a fix. A line starting with "Revert" is not."""
    return any(not RE_REVERT.search(t) and RE_FIX.search(t) for t in [title, *messages] if t)


def is_test_file(path):
    return bool(RE_TEST.search(path))


def only_plain_docs(files):
    """files: list of (status, path). True only if every file is a plain .md, added or modified (not deleted/renamed)."""
    if not files:
        return False
    for status, path in files:
        parts = path.lower().split("/")
        if status not in ("A", "M") or not path.lower().endswith(".md"):
            return False
        if any(p in AGENT_FOLDERS or p.startswith(".") for p in parts[:-1]) or parts[-1].startswith(AGENT_NAMES):
            return False
    return True


def counts_as_test(files):
    """Added (A), modified (M), or renamed or copied with a change (R or C under 100) test files count."""
    return any(status[:1] in "AMRC" and status not in UNCHANGED_COPY and is_test_file(path)
               for status, path in files)


def verdict(title, messages, files):
    """None if it passes; the refusal text if not."""
    if not is_fix(title, messages):
        return None
    if only_plain_docs([(s[:1], p) for s, p in files]) or counts_as_test(files):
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


def changed_files(raw):
    """(status, path) from `git diff --name-status -z`; a rename or copy keeps its new name."""
    fields = raw.split("\x00")
    if fields and fields[-1] == "":
        fields.pop()
    files, i = [], 0
    while i < len(fields):
        status = fields[i]
        width = 2 if status[:1] in ("R", "C") else 1
        if not status or i + width >= len(fields):
            raise RuntimeError("unexpected git diff output")
        files.append((status, fields[i + width]))
        i += 1 + width
    return files


def main(argv):
    try:
        base, head, title = parse_args(argv)
        messages = [line for line in git("log", "--format=%B%x00", "--end-of-options", f"{base}..{head}").replace("\x00", "\n").splitlines()
                    if line.strip()]
        files = changed_files(git("diff", "--name-status", "-z", "-M", "--no-color", "--end-of-options", f"{base}...{head}"))
    except Exception as exc:   # never passes silently
        print(f"error: {exc}", file=sys.stderr)
        return 2
    reason = verdict(title, messages, files)
    if reason:
        print("refused: " + reason)
        return 1
    print("ok: not a fix, or a fix with a test, or docs only")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
