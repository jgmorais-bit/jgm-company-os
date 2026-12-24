#!/usr/bin/env python3
"""Send gate: a send tool runs only after the owner's explicit order to send (Claude Code PreToolUse hook).

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Closed input format. A hook input outside it is denied, whatever the tool. The transcript is read only for a send
tool: any other tool passes even when the transcript is missing or damaged.
- hook input on stdin: at most MAX_EVENT_BYTES of UTF-8 JSON; one object with "hook_event_name" equal to
  "PreToolUse", a "tool_name" made of letters, digits, "_", "-" or "." and a non-empty absolute "transcript_path".
  Other keys are not read. A duplicate key, NaN or Infinity is not accepted as JSON here.
- transcript: a regular file of at most MAX_TRANSCRIPT_BYTES of UTF-8 JSON Lines; every line is an object with a
  non-empty text "type".
read_event checks the hook input before anything else runs; read_transcript checks the transcript as it reads it.

The gate skips only the entries it knows carry no new word from the owner: the agent's speech (type assistant, role
assistant), tool results, and the records in PROGRAM_RECORDS. The first entry it does not skip, reading from the end,
decides. In the real sessions we measured, the program wrote such an entry after every owner message, so as
published this gate refuses practically every send, even right after the order. It shows the decision; it is not
ready to use.

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- A tool named exactly one of SEND_NAMES, alone or after a server prefix ending in __, needs the owner's order; any other name passes, even sendMessage or send-email.
- The entry that decides is the last one that is not the agent's speech, a tool result or a record from PROGRAM_RECORDS.
- An owner message is an entry with type user and role user, without isMeta, isSidechain or isCompactSummary, and with no origin or a human one.
- An entry whose content is only tool results is not a message from the owner.
- Any other entry, such as a message the owner typed during the turn, decides the call and is not an order.
- An order is the whole message: send, ship or dispatch, optionally after ok or go ahead and, optionally followed by it, this, that, the email, the message or the reply, then now, in plain ASCII letters.
- A question, a condition, a negation or a later time is not an order.
- A message longer than MAX_ORDER_CHARS is not an order, and the order pattern only reads text within that limit.
- A message whose promptSource is present and is not typed, such as sdk for a prompt a program passed in, is not an order.
- Words written by the agent never count as the owner's order.
- One order allows every send until the owner's next message.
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
    re.I | re.ASCII,   # ASCII: a look-alike letter from another alphabet is not the word
)

REFUSAL = ("Blocked by the send gate: this sends something in the owner's name, and the latest entry of the "
           "conversation is not his explicit order to send. Show him the final text and ask for his order. In this "
           "example, a record the program writes after the order also refuses, so it is not ready to use.")

PROGRAM_RECORDS = ("file-history-snapshot",)   # entry types the program writes with no one's words in them
OWNER_MARKS = ("isMeta", "isSidechain", "isCompactSummary")   # absent or false on a message the owner typed
HUMAN_ORIGIN = {"kind": "human"}
TYPED = "typed"   # the only promptSource accepted when the key is there; sdk is a prompt a program passed in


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


def _message(entry, entry_type, role):
    """The message of an entry with this type and role, or None."""
    message = entry.get("message")
    if entry.get("type") != entry_type or not isinstance(message, dict) or message.get("role") != role:
        return None
    return message


def is_skipped(entry):
    """True for an entry that carries no new word from the owner: agent speech, tool results, a program record."""
    if _message(entry, "assistant", "assistant") is not None:
        return True
    if entry.get("type") in PROGRAM_RECORDS and "message" not in entry:
        return True
    message = _message(entry, "user", "user")
    content = message.get("content") if message is not None else None
    return (isinstance(content, list) and len(content) > 0
            and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def owner_said(entry):
    """The text of a message the owner typed, or None for anything else."""
    message = _message(entry, "user", "user")
    if message is None:
        return None
    if any(entry.get(mark, False) is not False for mark in OWNER_MARKS):
        return None
    if "origin" in entry and entry["origin"] != HUMAN_ORIGIN:
        return None
    if "promptSource" in entry and entry["promptSource"] != TYPED:
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
            isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content):
        return "\n".join(b["text"] for b in content)
    return None


def read_transcript(path):
    """The entry that decides: the last one that is not skipped, or None. Raises outside the closed format."""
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
        if not is_skipped(entry):
            last = entry
    return last


def is_order(text):
    if not isinstance(text, str) or len(text) > MAX_ORDER_CHARS:
        return False
    return ORDER.fullmatch(text.strip()) is not None


def decide(tool_name, transcript_path):
    """None to allow, or the refusal reason. Raises when the transcript is outside the closed format."""
    if not SEND_TOOL.fullmatch(tool_name):
        return None
    last = read_transcript(transcript_path)
    return None if last is not None and is_order(owner_said(last)) else REFUSAL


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
