#!/usr/bin/env python3
"""Data wall: a session opened in one company's folder never touches another company's folder (PreToolUse hook).

Simplified from the production lock. In production the same rule also covers connectors (mail, drive, CRM accounts),
published pages and the account the session is logged into; this one shows the folder rule.

Configuration: a JSON file (path in DATA_WALL_CONFIG, default ./companies.json) mapping company -> root folder:
    {"holding": "~/work/holding", "client-a": "~/work/client-a", "client-b": "~/work/client-b"}
A session belongs to the company whose root contains its working directory. A session outside every company root
(the "method" workspace) may read the method, but never a company folder.

Fails closed: unreadable config, or a path that cannot be resolved, denies the call.
"""
import json
import os
import re
import shlex
import sys

PATH_KEYS = ("file_path", "path", "notebook_path")


def load_companies(config_path):
    with open(config_path, encoding="utf-8") as f:
        raw = json.load(f)
    return {name: os.path.realpath(os.path.expanduser(root)) for name, root in raw.items()}


def company_of(path, companies):
    real = os.path.realpath(os.path.expanduser(path))
    for name, root in companies.items():
        if real == root or real.startswith(root + os.sep):
            return name
    return None


def paths_in(tool_input):
    """Paths a tool call touches: explicit path fields, plus anything that looks like a path in a shell command."""
    found = [tool_input[k] for k in PATH_KEYS if isinstance(tool_input.get(k), str)]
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
    mine = company_of(cwd, companies)
    for p in paths_in(tool_input or {}):
        target = company_of(p if os.path.isabs(os.path.expanduser(p)) else os.path.join(cwd, p), companies)
        if target is not None and target != mine:
            where = f"company '{mine}'" if mine else "the shared method workspace"
            return (f"Blocked by the data wall: this session belongs to {where} and the call touches "
                    f"company '{target}'. Open a session in that company's folder instead.")
    return None


def main():
    try:
        event = json.load(sys.stdin)
        companies = load_companies(os.environ.get("DATA_WALL_CONFIG", "companies.json"))
        reason = decide(event.get("cwd") or os.getcwd(), event.get("tool_input") or {}, companies)
    except (OSError, ValueError) as exc:
        reason = f"Blocked by the data wall: could not decide ({exc.__class__.__name__}); failing closed."
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
