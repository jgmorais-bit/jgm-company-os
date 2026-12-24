#!/usr/bin/env python3
"""Send gate: a send tool runs only right after the owner's explicit order to send (Claude Code PreToolUse hook).

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Closed input format. Anything else is denied, whatever the tool:
- hook input on stdin: at most MAX_EVENT_BYTES of UTF-8 JSON; one object with "hook_event_name" equal to
  "PreToolUse", a "tool_name" made of letters, digits, "_", "-" or "." and a non-empty absolute "transcript_path".
  Other keys are not read. A duplicate key, NaN or Infinity is not accepted as JSON here.
- transcript: a regular file of at most MAX_TRANSCRIPT_BYTES of UTF-8 JSON Lines; every line is an object with a
  non-empty text "type".
read_event checks the hook input before anything else runs; read_transcript checks the transcript as it reads it.

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- A tool whose name ends in one of SEND_NAMES, on any server, needs the owner's order; any other tool passes.
- The owner's last message is the last transcript entry with type user and role user.
- An entry whose content is only tool results is not a message from the owner.
- An order is the whole message: send, send it, go ahead and send, ship it, optionally with now.
- A question, a condition, a negation or a later time is not an order.
- A message longer than MAX_ORDER_CHARS is not an order, and the order pattern only reads text within that limit.
- Words written by the agent never count as the owner's order.
- A last owner message that is an image, an empty list, a block without a type, or anything but text is not an order.
- A user entry without a message, a role, or content is not an order.
- A hook input outside the closed format is denied, whatever the tool.
- A transcript that cannot be read, is too large, is not UTF-8, or has a line that is not an object with a type, is denied.
- An unexpected error while reading the input or the transcript is denied.
"""
import json
import os
import re
import stat
import sys

MAX_EVENT_BYTES = 64 * 1024
MAX_TRANSCRIPT_BYTES = 32 * 1024 * 1024
MAX_ORDER_CHARS = 200

SEND_NAMES = ("send_message", "send_email", "reply", "forward", "send_draft", "post_message", "create_invite")
TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,256}")
SEND_TOOL = re.compile(r"(?:.*__)?(?:" + "|".join(SEND_NAMES) + r")")

# The whole message, trimmed, must match this (fullmatch): no question mark, no other word.
ORDER = re.compile(
    r"(?:ok[, ]+)?(?:go ahead and )?(?:send|ship|dispatch)(?: it| this| that| the (?:email|message|reply))?"
    r"(?: now)?[.!]?",
    re.I,
)

REFUSAL = ("Blocked by the send gate: this sends something in the owner's name. Show him the final text and wait "
           "until his latest message is just 'send'.")

TOOL_RESULTS_ONLY = object()   # marker: an entry that is not something the owner said


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _no_constant(name):
    raise ValueError("not JSON: " + name)


def parse_json(text):
    return json.loads(text, object_pairs_hook=_strict_object, parse_constant=_no_constant)


def read_bytes(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input is larger than the limit")
    return data


def read_event(data):
    """(tool_name, transcript_path) from the raw hook input. Raises ValueError outside the closed format."""
    event = parse_json(data.decode("utf-8"))
    if not isinstance(event, dict):
        raise ValueError("hook input is not an object")
    for key in ("hook_event_name", "tool_name", "transcript_path"):
        if key not in event:
            raise ValueError("missing key: " + key)
        if not isinstance(event[key], str):
            raise ValueError("not a text: " + key)
    if event["hook_event_name"] != "PreToolUse":
        raise ValueError("not a PreToolUse event")
    if not TOOL_NAME.fullmatch(event["tool_name"]):
        raise ValueError("tool name has unexpected characters")
    if not os.path.isabs(event["transcript_path"]):
        raise ValueError("transcript path is not absolute")
    return event["tool_name"], event["transcript_path"]


def owner_said(entry):
    """What a type-user entry says: its text, None when it is not plain text, or TOOL_RESULTS_ONLY."""
    message = entry.get("message")
    if not isinstance(message, dict) or message.get("role") != "user":
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content:
        if all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return TOOL_RESULTS_ONLY
        if all(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content):
            return "\n".join(b["text"] for b in content)
    return None


def read_transcript(path):
    """The owner's last message (text, or None when it is not plain text). Raises outside the closed format."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise ValueError("transcript is not a regular file")
    with open(path, "rb") as f:
        text = read_bytes(f, MAX_TRANSCRIPT_BYTES).decode("utf-8")
    last = None
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        entry = parse_json(line)
        if not isinstance(entry, dict) or not isinstance(entry.get("type"), str) or not entry["type"]:
            raise ValueError(f"line {number} is not an object with a type")
        if entry["type"] != "user":
            continue
        said = owner_said(entry)
        if said is not TOOL_RESULTS_ONLY:
            last = said
    return last


def is_order(text):
    if not isinstance(text, str) or len(text) > MAX_ORDER_CHARS:
        return False
    return ORDER.fullmatch(text.strip()) is not None


def decide(tool_name, transcript_path):
    """None to allow, or the refusal reason. Raises when the transcript is outside the closed format."""
    if not SEND_TOOL.fullmatch(tool_name):
        return None
    return None if is_order(read_transcript(transcript_path)) else REFUSAL


def main():
    try:
        reason = decide(*read_event(read_bytes(sys.stdin.buffer, MAX_EVENT_BYTES)))
    except Exception as exc:  # in doubt, deny: a hook that crashes would let the call through
        reason = REFUSAL + f" (could not decide: {exc.__class__.__name__})"
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
