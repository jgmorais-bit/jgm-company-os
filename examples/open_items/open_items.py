#!/usr/bin/env python3
"""Open-items ledger: nothing the owner asked for disappears when the conversation is compacted.

Incomplete on purpose. Do not rely on it to protect anything.
A teaching example written for this page; it is not the production code.

Long agent sessions get compacted (summarised) to fit the context window, and a summary drops details: a request
made two hours ago can silently vanish. The ledger keeps every request outside the conversation and hands the list
back after each compaction.

The ledger is one append-only JSON Lines file, in ./.open_items by default; add it to .gitignore or set
OPEN_ITEMS_DIR outside the repository. Line types:
    {"t": "open",  "id": ..., "at": ..., "text": ...}
    {"t": "close", "id": ..., "at": ..., "proof": ...}
Lines are never rewritten; the state is the sum of the lines. Opening the same text again after it was closed reopens it.

Commands:
    open "text"                    add an item
    close ID --proof "..."         close it; the proof is CHECKED (an existing file, not a folder; a git commit
                                   that exists in this repository; or a github.com link); anything else is refused
                                   with exit 2
    list                           print the open items
    hook-prompt                    UserPromptSubmit hook: every owner message that is not a short reply opens an item
    hook-compact                   SessionStart(compact) hook: re-inject every open item into the new context

Rules (each sentence is the docstring of a test in tests/test_examples.py):
- An item closes only with proof: an existing file (not a folder), a commit in this repository, or a github.com link.
- Every owner message that is not a short reply opens an item.
- A request that is already open adds no new line; one that was closed opens again.
- An item is written whole to the ledger, however long.
- The ledger file can be read only by its owner, and a folder the ledger creates can be opened only by its owner.
- After a compaction every open item is handed back, up to INJECT_LIMIT characters, then the path of the full ledger.
- An item longer than ITEM_CHARS is handed back cut, and says it was cut.
- A hook input that is not a UTF-8 JSON object with a non-empty text prompt gives a visible warning.
- A ledger folder that cannot be used, such as an empty OPEN_ITEMS_DIR, gives a visible warning, never an empty list.
- A damaged ledger line, even one that is not UTF-8, is nested too deep or has no line end, gives a visible warning and does not stop the rest from being read or written.
- A hook never blocks the session: it exits 0.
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
ITEM_CHARS = 200         # characters of one item handed back; a longer item says it was cut
MAX_EVENT_BYTES = 1024 * 1024


def make_private_folders(folder):
    """Create folder and every missing folder above it, each one open only to its owner."""
    missing, path = [], os.path.abspath(folder)
    while not os.path.isdir(path):
        missing.append(path)
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    for path in reversed(missing):
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)   # mkdir's mode is reduced by the umask


def ledger_path():
    folder = os.environ.get("OPEN_ITEMS_DIR", ".open_items")
    if not folder:
        raise ValueError("OPEN_ITEMS_DIR is empty")
    make_private_folders(folder)
    return os.path.join(folder, "open_items.jsonl")


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def item_id(text):
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()[:8]


def append(entry):
    path = ledger_path()
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+b") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(size - 1, 0))
        cut = size > 0 and f.read(1) != b"\n"            # a last line cut short must not swallow this one
        f.write((b"\n" if cut else b"") + (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
    os.chmod(path, 0o600)


def well_formed(line):
    """The entry on a ledger line, or None when the line is damaged."""
    try:
        e = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(e, dict) or e.get("t") not in ("open", "close") or not isinstance(e.get("id"), str):
        return None
    if e["t"] == "open" and not (isinstance(e.get("text"), str) and e["text"]):
        return None
    return e


def read_state():
    """Return (open items as {id: entry} in insertion order, number of unreadable lines)."""
    items, bad = {}, 0
    path = ledger_path()   # outside the try: a folder that cannot be used is an error, not an empty ledger
    try:
        with open(path, "rb") as f:
            for raw in f:
                if not raw.strip():
                    continue
                try:
                    line = raw.decode("utf-8")
                except UnicodeDecodeError:
                    bad += 1
                    continue
                e = well_formed(line)
                if e is None:
                    bad += 1
                elif e["t"] == "open":
                    items[e["id"]] = e
                else:
                    items.pop(e["id"], None)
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
        append({"t": "open", "id": iid, "at": now(), "text": text})   # whole: the hook input is capped at 1 MB
    return iid


def proof_is_valid(proof):
    proof = (proof or "").strip()
    if not proof:
        return False
    if re.match(r"^https://github\.com/\S+$", proof):
        return True
    if os.path.isfile(proof):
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
        text = e["text"]
        if len(text) > ITEM_CHARS:
            text = f"{text[:ITEM_CHARS]} (cut: {len(text) - ITEM_CHARS} more characters)"
        row = f"- [{e['id']}] {text}"
        if used + len(row) > limit:
            lines.append(f"... more items: read the full ledger at {ledger_path()}")
            break
        lines.append(row)
        used += len(row)
    return "\n".join(lines)


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _no_constant(name):
    raise ValueError("not JSON: " + name)


def read_event(data):
    """The hook input as an object. Raises ValueError when it is not UTF-8 JSON of an object within the limit."""
    if len(data) > MAX_EVENT_BYTES:
        raise ValueError("hook input is larger than the limit")
    text = data.decode("utf-8")
    event = json.loads(text, parse_constant=_no_constant, object_pairs_hook=_strict_object)
    if not isinstance(event, dict):
        raise ValueError("hook input is not an object")
    return event


def hook_prompt(event):
    """Open an item for the prompt. Returns the warnings to show (empty when all went well)."""
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("hook input has no non-empty text prompt")
    text = prompt.strip()
    if text.lower().strip(".!") not in SHORT_REPLIES:
        open_item(text)
    _, bad = read_state()
    return [f"{bad} damaged line(s) in the open-items ledger at {ledger_path()}"] if bad else []


def hook_compact(warning=None):
    items, bad = read_state()
    text = render(items, bad)
    if warning:
        text = f"warning: {warning}\n" + text
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))


def main(argv):
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "hook-compact":                         # hand the items back even when the input is bad
        try:
            read_event(sys.stdin.buffer.read(MAX_EVENT_BYTES + 1))
            warning = None
        except Exception as exc:
            warning = f"open-items ledger could not read the hook input: {exc.__class__.__name__}"
        try:
            hook_compact(warning)
        except Exception as exc:                      # never block the session, never fail silently
            print(json.dumps({"systemMessage": f"open-items ledger failed: {exc.__class__.__name__}: {exc}"}))
        return 0
    if cmd == "hook-prompt":
        try:
            warnings = hook_prompt(read_event(sys.stdin.buffer.read(MAX_EVENT_BYTES + 1)))
        except Exception as exc:                      # never block the session, never fail silently
            warnings = [f"open-items ledger failed: {exc.__class__.__name__}: {exc}"]
        if warnings:
            print(json.dumps({"systemMessage": "; ".join(warnings)}))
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
