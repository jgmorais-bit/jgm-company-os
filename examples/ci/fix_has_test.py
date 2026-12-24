#!/usr/bin/env python3
"""A fix only merges with a regression test.

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example; it is not the production code.

If the pull request title or any commit message says it is a fix, the diff must add or change a test file. Single file,
standard library only, called from CI on pull_request.

Usage: python3 fix_has_test.py [BASE] [HEAD] [--title "pull request title"]
  BASE and HEAD are git commits (default: origin/main and HEAD); the title comes from --title or the PR_TITLE variable.
Exit 0 when fine; exit 1 with "fix without a regression test"; exit 2 if git could not be read (never passes silently).
"""
import os
import re
import subprocess
import sys

# starts with fix/bugfix/hotfix (with or without "type:" or "type(scope):" in front), or says "fixes"/"fixed";
# "fixture" and "prefix" do not match
RE_FIX = re.compile(r"^\s*(?:\w+(?:\([^)]*\))?:\s*)?(?:hot|bug)?fix\b|\bfix(?:es|ed)\b", re.I)
RE_REVERT = re.compile(r"^\s*revert\b", re.I)
RE_TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|\.test\.[^/]+$|_test\.[^/]+$|\.spec\.[^/]+$", re.I)
# a document that steers an agent, or is a rule, counts as behaviour, not as "just docs"
AGENT_FOLDERS = {"agents", "skills", "commands", "hooks", "rules", "prompts"}
AGENT_NAMES = ("claude", "skill", "agents", "rules_", "policy_")


def is_fix(title, messages=()):
    """A title or commit message that is a fix. A line starting with "Revert" is not."""
    return any(t and not RE_REVERT.search(str(t)) and RE_FIX.search(str(t)) for t in [title, *messages])


def is_test_file(path):
    return bool(RE_TEST.search(str(path or "")))


def only_plain_docs(files):
    """files: list of (status, path). True only if every file is a plain .md, added or modified (not deleted/renamed)."""
    if not files:
        return False
    for status, path in files:
        parts = str(path).lower().split("/")
        if status not in ("A", "M") or not str(path).lower().endswith(".md") or ".." in parts:
            return False
        if any(p in AGENT_FOLDERS or p.startswith(".") for p in parts[:-1]) or parts[-1].startswith(AGENT_NAMES):
            return False
    return True


def counts_as_test(files):
    """A deleted test does not count: only added (A), modified (M) or renamed/copied to the new name (R, C)."""
    return any(status[:1] in ("A", "M", "R", "C") and is_test_file(path) for status, path in files)


def verdict(title, messages, files):
    """None if it passes; the refusal text if not."""
    if not is_fix(title, messages):
        return None
    if only_plain_docs([(s[:1], p) for s, p in files]) or counts_as_test(files):
        return None
    return "fix without a regression test"


def _git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if r.returncode:
        print(f"error: git {' '.join(args[:2])} failed: {r.stderr.strip()[:200]}", file=sys.stderr)
        sys.exit(2)
    return r.stdout


def main(argv):
    title = os.environ.get("PR_TITLE", "")
    positional = []
    i = 0
    while i < len(argv):
        if argv[i] == "--title" and i + 1 < len(argv):
            title = argv[i + 1]
            i += 2
        else:
            positional.append(argv[i])
            i += 1
    base, head = (positional + ["origin/main", "HEAD"][len(positional):])[:2]
    messages = [line for block in _git("log", "--format=%s%n%b%x00", f"{base}..{head}").split("\x00")
                for line in block.splitlines() if line.strip()]
    files = []
    for line in _git("diff", "--name-status", "-M", "--no-color", f"{base}...{head}").splitlines():
        fields = line.split("\t")
        if len(fields) >= 2:
            files.append((fields[0], fields[-1]))   # renamed: the new name (last field) counts
    reason = verdict(title, messages, files)
    if reason:
        print("refused: " + reason)
        return 1
    print("ok: not a fix, or a fix with a test, or docs only")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
