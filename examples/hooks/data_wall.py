#!/usr/bin/env python3
"""Data wall: a session opened in one company's folder never touches another company's folder (PreToolUse hook).

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Configuration: a JSON file (path in DATA_WALL_CONFIG, default ./companies.json) mapping company -> root folder:
    {"holding": "~/work/holding", "client-a": "~/work/client-a", "client-b": "~/work/client-b"}
A session belongs to the company whose root contains its working directory. A session outside every company root
(the "method" workspace) may read the method, but never a company folder.

A config file that is missing, cannot be read or parsed, is empty, or does not map names to folders denies the call.
A hook input that is not what Claude Code sends (an object with a text cwd and an object tool_input) denies the call.
"""
import json
import os
import re
import shlex
import sys

PATH_KEYS = ("file_path", "path", "notebook_path")


def load_companies(config_path):
    """company -> real root folder. Raises ValueError when the file is not a non-empty map of names to folders."""
    with open(config_path, encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict) or not raw:
        raise ValueError("config is not a non-empty object")
    for name, root in raw.items():
        if not name or not isinstance(root, str) or not root.strip():
            raise ValueError("config maps a name to something that is not a folder")
    return {name: os.path.realpath(os.path.expanduser(root)) for name, root in raw.items()}


def company_of(path, companies):
    real = os.path.realpath(os.path.expanduser(path))
    for name, root in companies.items():
        if real == root or real.startswith(root + os.sep):
            return name
    return None


def paths_in(tool_input):
    """Paths a tool call touches: explicit path fields, plus anything that looks like a path in a shell command.

    Raises ValueError when a path field or the command is present but is not text."""
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    for key in (*PATH_KEYS, "command"):
        if key in tool_input and not isinstance(tool_input[key], str):
            raise ValueError(f"{key} is not text")
    found = [tool_input[k] for k in PATH_KEYS if k in tool_input]
    command = tool_input.get("command")
    if isinstance(command, str):
        try:
            words = shlex.split(command)
        except ValueError:
            words = command.split()
        found += [w for w in words if re.match(r"^(~|/|\.\.?/)", w)]
    return found


def decide(cwd, tool_input, companies):
    """Return None to allow, or the refusal reason."""
    if not isinstance(cwd, str) or not cwd:
        raise ValueError("cwd is not text")
    mine = company_of(cwd, companies)
    for p in paths_in(tool_input):
        target = company_of(p if os.path.isabs(os.path.expanduser(p)) else os.path.join(cwd, p), companies)
        if target is not None and target != mine:
            where = f"company '{mine}'" if mine else "the shared method workspace"
            return (f"Blocked by the data wall: this session belongs to {where} and the call touches "
                    f"company '{target}'. Open a session in that company's folder instead.")
    return None


def main():
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise ValueError("hook input is not an object")
        companies = load_companies(os.environ.get("DATA_WALL_CONFIG", "companies.json"))
        reason = decide(event.get("cwd", os.getcwd()), event.get("tool_input", {}), companies)
    except Exception as exc:  # in doubt, deny: a hook that crashes would let the call through
        reason = f"Blocked by the data wall: could not decide ({exc.__class__.__name__}); call denied."
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
