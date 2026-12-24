#!/usr/bin/env python3
"""Data wall: the file tools of a session in one company's folder never touch another company's folder (PreToolUse).

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Covers the file tools in TOOLS (Read, Edit, Write, NotebookEdit, Grep, Glob). It does not read shell commands: a
command has many ways to reach a file, and walling those off is a job for the operating system's own permissions.

Usage: data_wall.py CONFIG, where CONFIG is the absolute path of a JSON file mapping company -> root folder:
    {"holding": "/work/holding", "client-a": "/work/client-a"}

Closed input format. Anything else is denied:
- configuration: a regular file of at most MAX_CONFIG_BYTES of UTF-8 JSON; an object with 1 to MAX_COMPANIES entries;
  each name is lowercase letters, digits and "-"; each root is an absolute path to an existing folder that is not
  "/"; no two names or roots are the same and no root sits inside another.
- hook input on stdin: at most MAX_EVENT_BYTES of UTF-8 JSON; one object with "hook_event_name" equal to
  "PreToolUse", a "tool_name" from TOOLS, an absolute "cwd" that is an existing folder and a "tool_input" object.
  Other top-level keys are not read.
- tool_input: only the keys TOOLS lists for that tool, each with its type; every required key present; no empty text;
  no negative number. A duplicate key, NaN or Infinity is not accepted as JSON here.
load_companies and read_event check everything before decide runs.

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- A session belongs to the company whose root folder contains its working directory.
- A session may touch its own company's folder and folders outside every company.
- A session never touches another company's folder, and a session outside every company touches no company folder.
- Paths are compared after resolving ~, relative paths, .., symbolic links and letter case.
- A search whose folder contains another company's folder is denied.
- Grep and Glob without a path search the working directory.
- A Glob pattern or a Grep glob is relative and uses only letters, digits, spaces and the marks * ? . _ - /, without ..
- A tool outside TOOLS is denied.
- A configuration outside the closed format is denied.
- A hook input outside the closed format is denied.
- An unexpected error while deciding is denied.
"""
import json
import os
import re
import stat
import sys
import unicodedata

MAX_EVENT_BYTES = 1024 * 1024
MAX_CONFIG_BYTES = 64 * 1024
MAX_COMPANIES = 64

PATH, GLOB, TEXT, COUNT, FLAG = "path", "glob", "text", "count", "flag"
# tool -> {key: (kind, required)}
TOOLS = {
    "Read": {"file_path": (PATH, True), "offset": (COUNT, False), "limit": (COUNT, False), "pages": (TEXT, False)},
    "Write": {"file_path": (PATH, True), "content": (TEXT, True)},
    "Edit": {"file_path": (PATH, True), "old_string": (TEXT, True), "new_string": (TEXT, True),
             "replace_all": (FLAG, False)},
    "NotebookEdit": {"notebook_path": (PATH, True), "new_source": (TEXT, True), "cell_id": (TEXT, False),
                     "cell_type": (TEXT, False), "edit_mode": (TEXT, False)},
    "Grep": {"pattern": (TEXT, True), "path": (PATH, False), "glob": (GLOB, False), "type": (TEXT, False),
             "output_mode": (TEXT, False), "-i": (FLAG, False), "-n": (FLAG, False), "-A": (COUNT, False),
             "-B": (COUNT, False), "-C": (COUNT, False), "context": (COUNT, False), "head_limit": (COUNT, False),
             "offset": (COUNT, False), "multiline": (FLAG, False)},
    "Glob": {"pattern": (GLOB, True), "path": (PATH, False)},
}
SEARCH_TOOLS = ("Grep", "Glob")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
SAFE_GLOB = re.compile(r"(?!/)(?!.*\.\.)[\w*?. /-]+")


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _no_constant(name):
    raise ValueError("not JSON: " + name)


def parse_json(data):
    text = data.decode("utf-8")
    return json.loads(text, parse_constant=_no_constant, object_pairs_hook=_strict_object)


def read_bytes(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input is larger than the limit")
    return data


def same_form(real):
    """The form two paths are compared in: one Unicode form, one letter case."""
    return unicodedata.normalize("NFC", real).casefold()


def load_companies(config_path):
    """company -> comparable real root. Raises ValueError outside the closed format."""
    if not isinstance(config_path, str) or not os.path.isabs(config_path):
        raise ValueError("the configuration path is not absolute")
    if not stat.S_ISREG(os.stat(config_path).st_mode):
        raise ValueError("the configuration is not a regular file")
    with open(config_path, "rb") as f:
        raw = parse_json(read_bytes(f, MAX_CONFIG_BYTES))
    if not isinstance(raw, dict) or not 1 <= len(raw) <= MAX_COMPANIES:
        raise ValueError("the configuration is not an object with 1 to MAX_COMPANIES entries")
    companies = {}
    for name, root in raw.items():
        if not NAME.fullmatch(name):
            raise ValueError("a company name is not in the closed format")
        if not isinstance(root, str) or not os.path.isabs(root) or not os.path.isdir(root):
            raise ValueError("a root is not an absolute path to an existing folder")
        real = same_form(os.path.realpath(root))
        if real == "/":
            raise ValueError("a root is /")
        companies[name] = real
    roots = list(companies.values())
    for i, a in enumerate(roots):
        for j, b in enumerate(roots):
            if i != j and (a == b or b.startswith(a + "/")):
                raise ValueError("two roots are the same, or one sits inside another")
    return companies


def check_value(kind, value):
    if kind == FLAG:
        return type(value) is bool
    if kind == COUNT:
        return type(value) is int and value >= 0
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    return kind != GLOB or SAFE_GLOB.fullmatch(value) is not None


def read_event(data):
    """(tool_name, cwd, tool_input) from the raw hook input. Raises ValueError outside the closed format."""
    event = parse_json(data)
    if not isinstance(event, dict):
        raise ValueError("hook input is not an object")
    for key in ("hook_event_name", "tool_name", "cwd", "tool_input"):
        if key not in event:
            raise ValueError("missing key: " + key)
    if event["hook_event_name"] != "PreToolUse":
        raise ValueError("not a PreToolUse event")
    tool, cwd, tool_input = event["tool_name"], event["cwd"], event["tool_input"]
    if not isinstance(tool, str) or tool not in TOOLS:
        raise ValueError("a tool this wall does not cover")
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        raise ValueError("cwd is not an absolute path to an existing folder")
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    schema = TOOLS[tool]
    for key, value in tool_input.items():
        if key not in schema or not check_value(schema[key][0], value):
            raise ValueError("tool_input key outside the closed format: " + key[:40])
    for key, (_kind, required) in schema.items():
        if required and key not in tool_input:
            raise ValueError("missing tool_input key: " + key)
    return tool, cwd, tool_input


def resolve(path, cwd):
    expanded = os.path.expanduser(path)
    if expanded.startswith("~"):
        raise ValueError("a home folder that cannot be resolved")
    return same_form(os.path.realpath(os.path.join(cwd, expanded)))   # join keeps an absolute path as it is


def company_of(real, companies):
    for name, root in companies.items():
        if real == root or real.startswith(root + "/"):
            return name
    return None


def decide(tool, cwd, tool_input, companies):
    """None to allow, or the refusal reason."""
    mine = company_of(resolve(cwd, cwd), companies)
    where = f"company '{mine}'" if mine else "the shared method workspace"
    targets = [tool_input[k] for k, (kind, _) in TOOLS[tool].items() if kind == PATH and k in tool_input]
    if tool in SEARCH_TOOLS and not targets:
        targets = [cwd]
    for raw in targets:
        real = resolve(raw, cwd)
        touched = {company_of(real, companies)}
        if tool in SEARCH_TOOLS:   # a search also reads every company folder below its folder
            touched |= {name for name, root in companies.items() if root.startswith(real.rstrip("/") + "/")}
        for target in sorted(t for t in touched if t is not None and t != mine):
            return (f"Blocked by the data wall: this session belongs to {where} and the call touches "
                    f"company '{target}'. Open a session in that company's folder instead.")
    return None


def main():
    argv = sys.argv[1:]
    try:
        if len(argv) != 1:
            raise ValueError("usage: data_wall.py CONFIG")
        companies = load_companies(argv[0])
        reason = decide(*read_event(read_bytes(sys.stdin.buffer, MAX_EVENT_BYTES)), companies)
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
