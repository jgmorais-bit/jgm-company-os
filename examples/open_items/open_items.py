#!/usr/bin/env python3
"""Open-items ledger: nothing the owner asked for disappears when the conversation is compacted.

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code. Long agent sessions get compacted (summarised) to fit the context window, and a
summary drops details: a request made two hours ago can silently vanish. The ledger keeps every request outside the
conversation and hands the full list back after each compaction.

The ledger is one append-only JSON Lines file, kept OUTSIDE git (OPEN_ITEMS_DIR, default ./.open_items). Line types:
    {"t": "open",  "id": ..., "at": ..., "text": ...}
    {"t": "close", "id": ..., "at": ..., "proof": ...}
Lines are never rewritten; the state is the sum of the lines. Opening the same text again after it was closed reopens it.

Commands:
    open "text"                    add an item
    close ID --proof "..."         close it; the proof is CHECKED (an existing file, a git commit that exists in this
                                   repository, or a github.com link); anything else is refused with exit 2
    list                           print the open items
    hook-prompt                    UserPromptSubmit hook: every owner message that is not a short reply opens an item
    hook-compact                   SessionStart(compact) hook: re-inject every open item into the new context

Bookkeeping never blocks work: a hook that fails exits 0, but prints a visible warning instead of failing silently.
"""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys

SHORT_REPLIES = {"ok", "yes", "no", "sure", "go", "1", "2", "3", "done", "thanks"}   # closed list: these do not open items
INJECT_LIMIT = 6000      # characters re-injected after compaction; the rest is pointed to by path


def ledger_path():
    folder = os.environ.get("OPEN_ITEMS_DIR", ".open_items")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return os.path.join(folder, "open_items.jsonl")


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def item_id(text):
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()[:8]


def append(entry):
    path = ledger_path()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    os.chmod(path, 0o600)


def read_state():
    """Return (open items as {id: entry} in insertion order, number of unreadable lines)."""
    items, bad = {}, 0
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    bad += 1
                    continue
                if e.get("t") == "open":
                    items[e["id"]] = e
                elif e.get("t") == "close":
                    items.pop(e.get("id"), None)
    except FileNotFoundError:
        pass
    return items, bad


def open_item(text):
    text = text.strip()
    if not text:
        return None
    iid = item_id(text)
    items, _ = read_state()
    if iid not in items:
        append({"t": "open", "id": iid, "at": now(), "text": text[:8000]})
    return iid


def proof_is_valid(proof):
    proof = (proof or "").strip()
    if not proof:
        return False
    if re.match(r"^https://github\.com/\S+$", proof):
        return True
    if os.path.exists(proof):
        return True
    if re.fullmatch(r"[0-9a-f]{7,40}", proof):
        r = subprocess.run(["git", "cat-file", "-e", proof + "^{commit}"], capture_output=True)
        return r.returncode == 0
    return False


def close_item(iid, proof):
    items, _ = read_state()
    if iid not in items:
        raise SystemExit(f"no open item {iid}")
    if not proof_is_valid(proof):
        print("refused: the proof must be an existing file, an existing commit or a github.com link", file=sys.stderr)
        raise SystemExit(2)
    append({"t": "close", "id": iid, "at": now(), "proof": proof})


def render(items, bad, limit=INJECT_LIMIT):
    lines = [f"OPEN ITEMS ({len(items)}), newest first. Read before answering; close only with proof."]
    if bad:
        lines.append(f"warning: {bad} unreadable line(s) in the ledger")
    used = len(lines[0])
    for e in reversed(list(items.values())):
        row = f"- [{e['id']}] {e['text'][:200]}"
        if used + len(row) > limit:
            lines.append(f"... more items: read the full ledger at {ledger_path()}")
            break
        lines.append(row)
        used += len(row)
    return "\n".join(lines)


def hook_prompt(event):
    text = (event.get("prompt") or "").strip()
    if text and text.lower().strip(".!") not in SHORT_REPLIES:
        open_item(text)


def hook_compact(_event):
    items, bad = read_state()
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                             "additionalContext": render(items, bad)}}))


def main(argv):
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd in ("hook-prompt", "hook-compact"):
        try:
            event = json.load(sys.stdin)
            (hook_prompt if cmd == "hook-prompt" else hook_compact)(event)
        except Exception as exc:                      # never block the session, never fail silently
            print(json.dumps({"systemMessage": f"open-items ledger failed: {exc.__class__.__name__}: {exc}"}))
        return 0
    if cmd == "open" and len(argv) > 1:
        print(open_item(" ".join(argv[1:])))
    elif cmd == "close" and len(argv) >= 4 and argv[2] == "--proof":
        close_item(argv[1], argv[3])
    elif cmd == "list":
        print(render(*read_state(), limit=10**9))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
