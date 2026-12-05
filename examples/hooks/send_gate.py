#!/usr/bin/env python3
"""Send gate: nothing leaves in the owner's name without his explicit "send" (Claude Code PreToolUse hook).

Simplified from the production lock. The production version also covers calendar invites with outside guests, file
shares, outbound HTTP writes from the terminal and browser clicks on send buttons; this one shows the core idea.

Rules:
- A tool call counts as "sending" when its name matches SEND_TOOLS.
- It is allowed only if the owner's LAST message in the conversation is, in full, an order to send now
  ("send", "send it", "go ahead and send", "ship it"). Anything after that word withdraws it.
- Questions, conditions and future tense are not the word: "will you send it?", "send it tomorrow", "if it looks ok, send".
- When in doubt, deny, and tell the agent what the owner has to say.
- If the transcript cannot be read, deny (fail closed).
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
    """Text of the last message typed by the owner (role user, not a tool result)."""
    last = None
    with open(transcript_path, encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            msg = entry.get("message") or {}
            if entry.get("type") != "user" or msg.get("role") != "user":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                last = content
            elif isinstance(content, list):
                texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                if texts:
                    last = "\n".join(texts)
    return last


def is_send_word(text):
    return bool(text) and bool(SEND_WORD.match(text)) and not NOT_AN_ORDER.search(text)


def decide(tool_name, transcript_path):
    """Return None to allow, or the refusal reason."""
    if not SEND_TOOLS.search(tool_name or ""):
        return None
    try:
        last = last_owner_message(transcript_path)
    except OSError:
        return REFUSAL + " (the conversation could not be read)"
    return None if is_send_word(last) else REFUSAL


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    reason = decide(event.get("tool_name", ""), event.get("transcript_path", ""))
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
