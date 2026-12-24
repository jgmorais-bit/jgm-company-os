#!/usr/bin/env python3
"""Send gate: nothing leaves in the owner's name without his explicit "send" (Claude Code PreToolUse hook).

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Rules:
- A tool call counts as "sending" when its name matches SEND_TOOLS.
- It is allowed only if the owner's LAST message in the conversation is, in full, an order to send now
  ("send", "send it", "go ahead and send", "ship it"). Anything after that word withdraws it.
- Questions, conditions and future tense are not the word: "will you send it?", "send it tomorrow", "if it looks ok, send".
- When in doubt, deny, and tell the agent what the owner has to say.
- A hook input that is not a JSON object with a text tool name is denied, whatever the tool.
- A transcript that cannot be opened, decoded or parsed, line by line, is denied.
"""
import json
import re
import sys

SEND_TOOLS = re.compile(r"(?:^|__)(send_message|send_email|reply|forward|send_draft|post_message|create_invite)$")

# The whole message must be one of these (optionally with "now" and a short object).
SEND_WORD = re.compile(
    r"^\s*(?:ok[, ]+)?(?:go ahead and )?(?:send|ship|dispatch)(?: it| this| that| the (?:email|message|reply))?"
    r"(?: now)?\s*[.!]?\s*$",
    re.I,
)
NOT_AN_ORDER = re.compile(r"\?|\b(will|would|tomorrow|later|if|when|after|don't|do not|never)\b", re.I)

REFUSAL = ("Blocked by the send gate: this sends something in the owner's name. Show him the final text and wait "
           "until his latest message is just 'send'.")


def last_owner_message(transcript_path):
    """Text of the last message typed by the owner (role user, not a tool result).

    Raises ValueError on any line that is not a well-formed entry: a transcript it cannot fully read is never trusted."""
    last = None
    with open(transcript_path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            entry = json.loads(line)  # ValueError on a malformed line
            if not isinstance(entry, dict):
                raise ValueError(f"line {number} is not an object")
            msg = entry.get("message", {})
            if not isinstance(msg, dict):
                raise ValueError(f"line {number}: message is not an object")
            if entry.get("type") != "user" or msg.get("role") != "user":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                last = content
            elif isinstance(content, list):
                texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                if texts:
                    last = "\n".join(texts)
            else:
                raise ValueError(f"line {number}: content is neither text nor a list")
    return last


def is_send_word(text):
    return bool(text) and bool(SEND_WORD.match(text)) and not NOT_AN_ORDER.search(text)


def decide(tool_name, transcript_path):
    """Return None to allow, or the refusal reason."""
    if not SEND_TOOLS.search(tool_name or ""):
        return None
    try:
        last = last_owner_message(transcript_path)
    except (OSError, ValueError):
        return REFUSAL + " (the conversation could not be read)"
    return None if is_send_word(last) else REFUSAL


def read_event(stream):
    """The hook input as (tool_name, transcript_path). Raises ValueError when it is not what Claude Code sends."""
    event = json.load(stream)
    if not isinstance(event, dict):
        raise ValueError("hook input is not an object")
    tool_name, transcript_path = event.get("tool_name"), event.get("transcript_path", "")
    if not isinstance(tool_name, str) or not tool_name or not isinstance(transcript_path, str):
        raise ValueError("hook input has no usable tool name or transcript path")
    return tool_name, transcript_path


def main():
    try:
        reason = decide(*read_event(sys.stdin))
    except Exception as exc:  # in doubt, deny: a hook that crashes would let the call through
        reason = REFUSAL + f" (the hook input could not be read: {exc.__class__.__name__})"
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
