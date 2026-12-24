"""Tests for the showcase examples. Run: python3 -m unittest discover -s tests

Every rule written at the top of an example, and every line of the README section "What these examples do", is the
docstring of exactly one test below (RulesAndTests checks both ways). Every test cleans up its own temporary files.
"""
import ast
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("examples/hooks", "examples/ci", "examples/open_items"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import data_wall      # noqa: E402
import fix_has_test   # noqa: E402
import open_items     # noqa: E402
import send_gate      # noqa: E402

SEND = "mcp__mail__send_message"
EXAMPLES = {
    "send_gate": "examples/hooks/send_gate.py",
    "data_wall": "examples/hooks/data_wall.py",
    "fix_has_test": "examples/ci/fix_has_test.py",
    "open_items": "examples/open_items/open_items.py",
}
RULES_HEADER = "Rules (each sentence is the docstring of a test in tests/test_examples.py):"


# ---------------------------------------------------------------------------------------------------- helpers

class FakeStdin:
    def __init__(self, data):
        self.buffer = io.BytesIO(data)


def run_in_process(main, data, argv=()):
    """(exit code, stdout) of an example's main(), with data as stdin and argv as its arguments."""
    out = io.StringIO()
    with mock.patch.object(sys, "stdin", FakeStdin(data)), mock.patch.object(sys, "argv", ["example", *argv]), \
            contextlib.redirect_stdout(out):
        code = main()
    return code, out.getvalue()


def decision(code, out):
    """'allow', 'deny', or 'broken' (anything a PreToolUse hook should never print)."""
    if code != 0:
        return "broken"
    if not out.strip():
        return "allow"
    hook = json.loads(out).get("hookSpecificOutput", {})
    refused = hook.get("hookEventName") == "PreToolUse" and hook.get("permissionDecision") == "deny"
    return "deny" if refused else "broken"


def gate(data):
    return decision(*run_in_process(send_gate.main, data))


def wall(data, *argv):
    return decision(*run_in_process(data_wall.main, data, argv))


def ledger_hook(command, data):
    """(exit code, parsed stdout or None) of open_items main([command]) with data on stdin."""
    code, out = run_in_process(lambda: open_items.main([command]), data)
    return code, (json.loads(out) if out.strip() else None)


def fix_verdict(title, messages, files):
    """fix_has_test.verdict, with every listed file taken as new content."""
    return fix_has_test.verdict(title, messages, files, {path for _, path in files})


def as_bytes(value):
    return json.dumps(value).encode("utf-8")


def run_script(path, data, *args, env=None):
    """Run an example as Claude Code or CI would: a new process, data on stdin."""
    return subprocess.run([sys.executable, "-I", os.path.join(ROOT, path), *args], input=data,
                          capture_output=True, timeout=60, env=dict(os.environ, **(env or {})))


def owner(content):
    return {"type": "user", "message": {"role": "user", "content": content}}


def agent(text, entry_type="assistant", role="assistant"):
    return {"type": entry_type, "message": {"role": role, "content": [{"type": "text", "text": text}]}}


TOOL_RESULT = {"type": "user", "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "toolu_x", "content": "done"}]}}

OTHER_TYPES = [None, True, 7, -1, 1.5, "text", [], {}, ["text"]]


def _paths(node, path=()):
    if isinstance(node, dict):
        for key, value in node.items():
            yield path + (key,), value
            yield from _paths(value, path + (key,))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield path + (i,), value
            yield from _paths(value, path + (i,))


def _changed(root, path, new=None, remove=False):
    copy = json.loads(json.dumps(root))
    parent = copy
    for step in path[:-1]:
        parent = parent[step]
    if remove:
        del parent[path[-1]]
    else:
        parent[path[-1]] = new
    return copy


def variations(root):
    """(label, variant): every key removed, every value given each other type, every value emptied, one at a time;
    and the whole value replaced by each other type."""
    for other in OTHER_TYPES:
        if type(other) is not type(root):
            yield f"whole value -> {other!r}", other
    for path, value in _paths(root):
        yield f"remove {path}", _changed(root, path, remove=True)
        for other in OTHER_TYPES:
            if type(other) is not type(value):
                yield f"{path} -> {other!r}", _changed(root, path, other)
        empty = {str: "", list: [], dict: {}}.get(type(value))
        if empty is not None and value != empty:
            yield f"{path} emptied", _changed(root, path, empty)


def byte_variations(good):
    """(label, raw bytes) built from the good input: not UTF-8, a byte order mark, NaN, a duplicate key, trailing text,
    and too large."""
    text = json.dumps(good)
    first_key = next(iter(good))
    yield "not UTF-8", text.encode("utf-8").replace(b'"', b'"\xff', 1)
    yield "byte order mark", b"\xef\xbb\xbf" + text.encode("utf-8")
    yield "NaN", text[:-1].encode("utf-8") + b', "extra": NaN}'
    yield "duplicate key", text[:-1].encode("utf-8") + (', ' + json.dumps(first_key) + ': "x"}').encode("utf-8")
    yield "trailing text", text.encode("utf-8") + b" x"
    yield "too large", text.encode("utf-8") + b" " * (2 * 1024 * 1024)


class Case(unittest.TestCase):
    def tmp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return os.path.realpath(folder.name)

    def write(self, path, data):
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def transcript(self, *entries):
        lines = [e if isinstance(e, bytes) else (e if isinstance(e, str) else json.dumps(e)).encode("utf-8")
                 for e in entries]
        return self.write(os.path.join(self.tmp(), "transcript.jsonl"), b"".join(line + b"\n" for line in lines))

    def send(self, *entries, tool=SEND):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "transcript_path": self.transcript(*entries)}
        return gate(as_bytes(event))


class WallCase(Case):
    def setUp(self):
        self.base = self.tmp()
        self.dirs = {}
        for name in ("holding", "client-a", "shared", "nobody"):
            self.dirs[name] = os.path.join(self.base, name)
            os.makedirs(self.dirs[name])
        self.config = self.write_config({"companies": {"holding": self.dirs["holding"],
                                                       "client-a": self.dirs["client-a"]},
                                         "shared": [self.dirs["shared"]]})

    def write_config(self, value, raw=None):
        path = os.path.join(self.tmp(), "companies.json")
        return self.write(path, raw if raw is not None else json.dumps(value))

    def event(self, tool, tool_input, cwd=None):
        return {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": cwd or self.dirs["client-a"],
                "tool_input": tool_input}

    def call(self, tool, tool_input, cwd=None, config=None):
        return wall(as_bytes(self.event(tool, tool_input, cwd)), config or self.config)

    def path_in(self, company, name="notes.md"):
        return os.path.join(self.dirs[company], name)

    def minimal_inputs(self, path):
        """The smallest valid tool_input of every covered tool, aimed at path."""
        return {"Read": {"file_path": path}, "Write": {"file_path": path, "content": "x"},
                "Edit": {"file_path": path, "old_string": "a", "new_string": "b"},
                "NotebookEdit": {"notebook_path": path, "new_source": "x"},
                "Grep": {"pattern": "x", "path": path}, "Glob": {"pattern": "*.md", "path": path}}


# ---------------------------------------------------------------------------------------------------- notice

class Notice(unittest.TestCase):
    def test_every_example_opens_with_the_incomplete_notice(self):
        for path in EXAMPLES.values():
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                head = f.read(600)
            self.assertIn("Incomplete on purpose. Do not rely on it to protect anything.", head, path)

    def test_send_refusal_says_the_example_also_refuses_after_the_order(self):
        self.assertNotIn("until his latest message is just", send_gate.REFUSAL)
        self.assertIn("a record the program writes after the order also refuses", send_gate.REFUSAL)

    def test_no_example_promises_to_fail_closed(self):
        for path in EXAMPLES.values():
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                text = " ".join(f.read().split()).lower()
            for promise in ("fail closed", "fails closed", "failing closed"):
                self.assertNotIn(promise, text, path)


# ---------------------------------------------------------------------------------------------------- send gate

SNAPSHOT = {"type": "file-history-snapshot", "messageId": "m", "snapshot": {}, "isSnapshotUpdate": False}
QUEUED = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "wait, do not send"}}


class SendGateRules(Case):
    def test_send_tools(self):
        """A tool named exactly one of SEND_NAMES, alone or after a server prefix ending in __, needs the owner's order; any other name passes, even sendMessage or send-email."""
        names = ("send_message", "send_email", "reply", "forward", "send_draft", "post_message", "create_invite")
        self.assertEqual(send_gate.SEND_NAMES, names)
        for name in names:
            for tool in (name, "mcp__mail__" + name, "mcp__claude_ai_Chat__" + name):
                self.assertEqual(self.send(owner("looks good"), tool=tool), "deny", tool)
                self.assertEqual(self.send(owner("send it"), tool=tool), "allow", tool)
        for tool in ("Read", "Bash", "mcp__mail__list_messages", "mcp__mail__get_draft", "send_message_status",
                     "sendMessage", "send-email", "mcp__mail__sendMessage", "my_send_message", "Send_Message"):
            self.assertEqual(self.send(owner("looks good"), tool=tool), "allow", tool)

    def test_the_entry_that_decides(self):
        """The entry that decides is the last one that is not the agent's speech, a tool result or a record from PROGRAM_RECORDS."""
        self.assertEqual(send_gate.PROGRAM_RECORDS, ("file-history-snapshot",))
        self.assertEqual(self.send(owner("draft it"), agent("Draft ready."), owner("send it")), "allow")
        self.assertEqual(self.send(owner("send it"), agent("Sending now."), TOOL_RESULT, SNAPSHOT, agent("Next.")),
                         "allow")
        self.assertEqual(self.send(owner("send it"), owner("wait, change the subject")), "deny")
        self.assertEqual(self.send(owner("send it"), agent("Sending now."), {"type": "system", "content": "x"}), "deny")
        self.assertEqual(self.send(owner("send it"), dict(SNAPSHOT, message={"role": "user", "content": "x"})),
                         "deny")

    def test_owner_message_marks(self):
        """An owner message is an entry with type user and role user, without isMeta, isSidechain or isCompactSummary, and with no origin or a human one."""
        for entry in (owner("send it"), dict(owner("send it"), origin={"kind": "human"}),
                      dict(owner("send it"), isMeta=False, isSidechain=False, isCompactSummary=False)):
            self.assertEqual(self.send(owner("draft it"), entry), "allow", entry)
        for mark in ({"isMeta": True}, {"isSidechain": True}, {"isCompactSummary": True}, {"isMeta": "yes"},
                     {"isSidechain": 1}, {"isCompactSummary": None}, {"origin": {"kind": "task-notification"}},
                     {"origin": {"kind": "peer", "from": "another-agent"}}, {"origin": {"kind": "auto-continuation"}},
                     {"origin": "human"}, {"origin": {"kind": "human", "from": "x"}}, {"origin": {}},
                     {"origin": None}, {"origin": {"kind": "Human"}}):
            entry = dict(owner("send it"), **mark)
            self.assertEqual(self.send(owner("draft it"), entry), "deny", mark)
            self.assertEqual(self.send(owner("send it"), entry), "deny", mark)
            self.assertIsNone(send_gate.owner_said(entry), mark)

    def test_tool_results_are_not_the_owner(self):
        """An entry whose content is only tool results is not a message from the owner."""
        self.assertEqual(self.send(owner("send it"), TOOL_RESULT, TOOL_RESULT), "allow")
        mixed = owner([{"type": "tool_result", "tool_use_id": "toolu_x", "content": "done"},
                       {"type": "text", "text": "send it"}])
        self.assertEqual(self.send(owner("send it"), mixed), "deny")

    def test_unknown_entry_decides(self):
        """Any other entry, such as a message the owner typed during the turn, decides the call and is not an order."""
        typed = dict(QUEUED, attachment={"type": "queued_command", "prompt": "send it"})
        for entry in (QUEUED, typed, {"type": "queue-operation", "operation": "enqueue", "content": "stop"},
                      {"type": "summary", "summary": "send it"}, {"type": "system", "subtype": "informational"},
                      {"type": "attachment", "attachment": {"type": "hook_success"}}, {"type": "progress"},
                      {"type": "last-prompt", "lastPrompt": "send it"}, {"type": "assistant"},
                      {"type": "assistant", "message": {"role": "user", "content": "send it"}},
                      {"type": "user", "message": {"role": "assistant", "content": "send it"}}):
            self.assertEqual(self.send(owner("send it"), agent("Sending."), entry), "deny", entry)
            self.assertEqual(self.send(owner("send it"), entry, agent("Sending."), TOOL_RESULT), "deny", entry)

    def test_what_an_order_is(self):
        """An order is the whole message: send, ship or dispatch, optionally after ok or go ahead and, optionally followed by it, this, that, the email, the message or the reply, then now, in plain ASCII letters."""
        for text in ("send", "send it", "Send it now.", "go ahead and send", "ship it", "ok, send it",
                     "send the email", "dispatch", "  send it!  ", "ship", "send that", "ok send this",
                     "go ahead and dispatch the reply now"):
            self.assertEqual(self.send(owner(text)), "allow", text)
            self.assertEqual(self.send(owner([{"type": "text", "text": text}])), "allow", text)
        for text in ("send it please", "please send it", "send it to everyone", "sent", "looks good, send",
                     "\u017fend", "o\u212a, send", "d\u0131spatch", "\uff53end", "ship \u0131t"):
            self.assertEqual(self.send(owner(text)), "deny", text)

    def test_not_an_order(self):
        """A question, a condition, a negation or a later time is not an order."""
        for text in ("send it?", "will you send it?", "if ok, send", "don't send", "do not send it",
                     "send it tomorrow", "send it later", "send it when ready", "never send it"):
            self.assertEqual(self.send(owner(text)), "deny", text)

    def test_long_message(self):
        """A message longer than MAX_ORDER_CHARS is not an order, and the order pattern only reads text within that limit."""
        self.assertEqual(send_gate.MAX_ORDER_CHARS, 200)
        self.assertEqual(self.send(owner("send it" + " " * 193)), "allow")
        self.assertEqual(self.send(owner("send it" + " " * 194)), "deny")
        for text in ("send" + " " * 200000, " " * 200000 + "send"):
            start = time.monotonic()
            self.assertFalse(send_gate.is_order(text))
            self.assertLess(time.monotonic() - start, 0.5)
        with mock.patch.object(send_gate, "ORDER") as pattern:
            send_gate.is_order("send" + " " * 5000)
            pattern.fullmatch.assert_not_called()

    def test_program_prompt(self):
        """A message whose promptSource is present and is not typed, such as sdk for a prompt a program passed in, is not an order."""
        self.assertEqual(self.send(owner("draft it"), dict(owner("send it"), promptSource="typed")), "allow")
        sdk = dict(owner("send it"), promptSource="sdk", entrypoint="sdk-cli")   # what claude -p "send it" writes
        self.assertEqual(self.send(owner("draft it"), sdk), "deny")
        self.assertIsNone(send_gate.owner_said(sdk))
        for value in ("sdk", "system", "queued", "Typed", "", None, 7, ["typed"]):
            entry = dict(owner("send it"), promptSource=value)
            self.assertEqual(self.send(owner("draft it"), entry), "deny", value)
            self.assertIsNone(send_gate.owner_said(entry), value)

    def test_agent_words(self):
        """Words written by the agent never count as the owner's order."""
        self.assertEqual(self.send(owner("draft it"), agent("send it")), "deny")
        self.assertEqual(self.send(owner("draft it"), agent("send it", "user", "assistant")), "deny")
        self.assertEqual(self.send(owner("draft it"), agent("send it", "assistant", "user")), "deny")
        self.assertEqual(self.send(owner("draft it"), {"type": "assistant", "message": {"role": "user",
                                                                                        "content": "send it"}}), "deny")
        self.assertEqual(self.send(owner("draft it"), dict(owner("send it"), isMeta=True)), "deny")

    def test_one_order_many_sends(self):
        """One order allows every send until the owner's next message."""
        path = self.transcript(owner("send it"), agent("first"), TOOL_RESULT, agent("second"), TOOL_RESULT)
        event = as_bytes({"hook_event_name": "PreToolUse", "tool_name": SEND, "transcript_path": path})
        self.assertEqual(gate(event), "allow")
        self.assertEqual(gate(event), "allow")
        with open(path, "ab") as f:
            f.write(as_bytes(owner("thanks")) + b"\n")
        self.assertEqual(gate(event), "deny")

    def test_last_message_not_text(self):
        """A last owner message that is an image, an empty list, a block without a type, or anything but text is not an order."""
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
        for content in ([image], [], [{"text": "send it"}], [{"type": "text", "text": "send it"}, image],
                        [{"type": "text", "text": 7}], [{"type": "text"}], ["send it"], {"text": "send it"}, 7, None,
                        True):
            self.assertEqual(self.send(owner("send it"), owner(content)), "deny", repr(content))
            self.assertIsNone(send_gate.owner_said(owner(content)), repr(content))

    def test_user_entry_missing_parts(self):
        """A user entry without a message, a role, or content is not an order."""
        for entry in ({"type": "user"}, {"type": "user", "message": "send it"},
                      {"type": "user", "message": {"content": "send it"}},
                      {"type": "user", "message": {"role": 7, "content": "send it"}},
                      {"type": "user", "message": {"role": "", "content": "send it"}},
                      {"type": "user", "message": {"role": "user"}}):
            self.assertEqual(self.send(owner("send it"), entry), "deny", repr(entry))
            self.assertIsNone(send_gate.owner_said(entry), repr(entry))

    def test_bad_hook_input(self):
        """A hook input outside the closed format is denied, whatever the tool."""
        self.assertEqual(send_gate.MAX_EVENT_BYTES, 64 * 1024)
        good = {"hook_event_name": "PreToolUse", "tool_name": "Read",
                "transcript_path": self.transcript(owner("send it"))}
        self.assertEqual(gate(as_bytes(good)), "allow")
        bad = [b"", b"not json", b"[]", b'"text"', b"17", b"null"]
        for key in good:
            bad.append(as_bytes({k: v for k, v in good.items() if k != key}))
            bad.append(as_bytes(dict(good, **{key: ""})))
            bad.append(as_bytes(dict(good, **{key: 7})))
        for key, value in (("hook_event_name", "PostToolUse"), ("tool_name", "Read now"), ("tool_name", "Read\n"),
                           ("tool_name", "x" * 257), ("transcript_path", "transcript.jsonl")):
            bad.append(as_bytes(dict(good, **{key: value})))
        bad.append(as_bytes(good)[:-1] + b' , "tool_name": "Read"}')
        bad.append(as_bytes(good)[:-1] + b' , "x": NaN}')
        bad.append(as_bytes(good).replace(b"Read", b"Re\xffad"))
        bad.append(as_bytes(dict(good, session_id="abc"))[:-1].replace(b'"abc"', b'"a\xffc"') + b"}")
        bad.append(as_bytes(good) + b" " * send_gate.MAX_EVENT_BYTES)
        bad.append(as_bytes(list(good)))
        for data in bad:
            self.assertEqual(gate(data), "deny", data[:120])
            if len(data) <= send_gate.MAX_EVENT_BYTES:
                with self.assertRaises(ValueError, msg=data[:120]):
                    send_gate.read_event(data)

    def test_bad_transcript(self):
        """A transcript that cannot be read, is too large, is not UTF-8, or has a line that is not an object with a type, is denied."""
        word = json.dumps(owner("send it"))
        folder = self.tmp()
        for path in (os.path.join(folder, "missing.jsonl"), folder):
            event = {"hook_event_name": "PreToolUse", "tool_name": SEND, "transcript_path": path}
            self.assertEqual(gate(as_bytes(event)), "deny", path)
        for bad in ("{not json", "[", '["send it"]', '"send it"', "17", "null", '{"message": {}}', '{"type": ""}',
                    '{"type": 7}', '{"type": "user", "type": "user"}', '{"type": "user", "x": NaN}', '["type"]'):
            self.assertEqual(self.send(word, bad), "deny", bad)
            with self.assertRaises(ValueError, msg=bad):
                send_gate.read_transcript(self.transcript(word, bad))
        with self.assertRaises(ValueError):
            send_gate.read_transcript(folder)
        self.assertEqual(self.send(word.encode("utf-8"), b'{"type": "assistant", "x": "\xff"}'), "deny")
        with mock.patch.object(send_gate, "MAX_TRANSCRIPT_BYTES", 200):
            self.assertEqual(self.send(word), "allow")
            self.assertEqual(self.send(word, "", " " * 200), "deny")
        self.assertEqual(send_gate.MAX_TRANSCRIPT_BYTES, 32 * 1024 * 1024)

    def test_unexpected_error(self):
        """An unexpected error while reading the input or the transcript is denied."""
        good = as_bytes({"hook_event_name": "PreToolUse", "tool_name": "Read",
                         "transcript_path": self.transcript(owner("send it"))})
        self.assertEqual(gate(good), "allow")
        for name in ("decide", "read_event"):
            with mock.patch.object(send_gate, name, side_effect=RuntimeError("boom")):
                self.assertEqual(gate(good), "deny", name)


# ---------------------------------------------------------------------------------------------------- data wall

class DataWallRules(WallCase):
    def test_session_company(self):
        """The session's own folder is the folder of the company that contains its working directory; outside every company it has none."""
        sub = os.path.join(self.dirs["holding"], "deep", "sub")
        os.makedirs(sub)
        companies, _ = data_wall.load_companies(self.config)
        self.assertEqual(data_wall.own_folder(sub, companies), self.dirs["holding"])
        self.assertEqual(self.call("Read", {"file_path": self.path_in("holding")}, cwd=sub), "allow")
        self.assertEqual(self.call("Read", {"file_path": self.path_in("client-a")}, cwd=sub), "deny")
        for cwd in (self.dirs["nobody"], self.dirs["shared"], self.base):
            self.assertIsNone(data_wall.own_folder(cwd, companies), cwd)
            for folder in ("holding", "client-a", "nobody"):
                self.assertEqual(self.call("Read", {"file_path": self.path_in(folder)}, cwd=cwd), "deny", (cwd, folder))
            self.assertEqual(self.call("Read", {"file_path": self.path_in("shared")}, cwd=cwd), "allow", cwd)

    def test_only_own_and_shared(self):
        """It allows only paths inside the session's own folder (or a declared shared folder); everything else is denied."""
        for folder, expected in (("client-a", "allow"), ("shared", "allow"), ("holding", "deny"), ("nobody", "deny")):
            for tool, tool_input in self.minimal_inputs(self.path_in(folder)).items():
                self.assertEqual(self.call(tool, tool_input), expected, (folder, tool))
            for tool in ("Grep", "Glob"):
                self.assertEqual(self.call(tool, self.minimal_inputs(self.dirs[folder])[tool]), expected, (folder, tool))
        archive = os.path.join(self.base, "client-a-archive")
        os.makedirs(archive)
        for path in (os.path.join(archive, "x.md"), self.base, "/", os.path.dirname(self.base),
                     os.path.join(self.base, "missing", "x.md"), os.path.join(self.dirs["client-a"] + "x", "y")):
            self.assertEqual(self.call("Read", {"file_path": path}), "deny", path)
            self.assertEqual(self.call("Grep", {"pattern": "x", "path": path}), "deny", path)

    def test_plain_paths(self):
        """A path is read only as written: absolute, ~ or starting with ~/, or a plain relative path; never .., ~name, a control character, a backslash, or a space at either end."""
        own, other = self.path_in("client-a"), self.path_in("holding")
        deep = os.path.join(self.dirs["client-a"], "a", "b")
        os.makedirs(deep)
        os.symlink(deep, os.path.join(self.dirs["client-a"], "link"))
        link = os.path.join(self.dirs["client-a"], "link")
        forms = []
        for target in (own, other):
            forms += [" " + target, "\t" + target, "\n" + target, target + " ", target + "\n", "\u00a0" + target,
                      "/tmp/.." + target, "/var/.." + target, "~root/../.." + target, target.replace("/", "\\"),
                      target + "\u200b", target[:4] + "\x01" + target[4:], target + "/..", target + "/../notes.md"]
        forms += [link + "/../../../holding/notes.md", "link/../../../holding/notes.md", "../holding/notes.md",
                  "./../holding/notes.md", "a/../notes.md", "~root/x", "~nobody-here-at-all/x", "~root",
                  "notes\u2028.md", "notes\\.md"]
        with mock.patch.dict(os.environ, {"HOME": self.dirs["client-a"]}):
            for path in forms:
                for tool, tool_input in self.minimal_inputs(path).items():
                    self.assertEqual(self.call(tool, tool_input), "deny", (tool, path))
                with self.assertRaises(ValueError, msg=path):
                    data_wall.resolve(path, self.dirs["client-a"])
            for path in (own, "notes.md", "./notes.md", "a/b/notes.md", "link/notes.md", "...", "notes 1.md",
                         "~/notes.md", "~", self.dirs["client-a"] + "/", "a//b/./notes.md"):
                for tool, tool_input in self.minimal_inputs(path).items():
                    self.assertEqual(self.call(tool, tool_input), "allow", (tool, path))
            with mock.patch.object(os.path, "expanduser", side_effect=lambda p: p):   # a home that cannot be found
                for path in ("~/notes.md", "~"):
                    self.assertEqual(self.call("Read", {"file_path": path}), "deny", path)

    def test_paths_followed_letter_for_letter(self):
        """A path is compared after following symbolic links, letter for letter, so any other spelling of an allowed folder is denied."""
        to_holding = os.path.join(self.dirs["client-a"], "to-holding")
        os.symlink(self.dirs["holding"], to_holding)
        to_own = os.path.join(self.dirs["nobody"], "to-own")
        os.symlink(self.dirs["client-a"], to_own)
        for path in (os.path.join(to_holding, "plan.md"), "to-holding/plan.md", to_holding,
                     os.path.join(self.base, "HOLDING", "plan.md"), os.path.join(self.base, "CLIENT-A", "notes.md"),
                     os.path.join(self.base, "Client-A"), "/System/Volumes/Data" + self.path_in("client-a"),
                     "/System/Volumes/Data" + self.path_in("holding"), "/.vol/1/2"):
            self.assertEqual(self.call("Read", {"file_path": path}), "deny", path)
            self.assertEqual(self.call("Grep", {"pattern": "x", "path": path}), "deny", path)
        self.assertEqual(self.call("Read", {"file_path": os.path.join(to_own, "notes.md")}), "allow")
        accented = os.path.join(self.base, unicodedata.normalize("NFC", "ação"))
        os.makedirs(accented)
        config = self.write_config({"companies": {"acao": accented}, "shared": []})
        composed = os.path.join(accented, "x.md")
        decomposed = os.path.join(self.base, unicodedata.normalize("NFD", "ação"), "x.md")
        self.assertEqual(self.call("Read", {"file_path": composed}, cwd=accented, config=config), "allow")
        self.assertEqual(self.call("Read", {"file_path": decomposed}, cwd=accented, config=config), "deny")

    def test_search_without_path(self):
        """Grep and Glob without a path search the working directory."""
        for tool, tool_input in (("Grep", {"pattern": "x"}), ("Glob", {"pattern": "**/*.md"})):
            self.assertEqual(self.call(tool, tool_input), "allow", tool)
            self.assertEqual(self.call(tool, tool_input, cwd=self.base), "deny", tool)
            self.assertEqual(self.call(tool, tool_input, cwd=self.dirs["nobody"]), "deny", tool)
            self.assertEqual(self.call(tool, tool_input, cwd=self.dirs["shared"]), "allow", tool)

    def test_glob_patterns(self):
        """A Glob pattern or a Grep glob is relative and uses only letters, digits, spaces and the marks * ? . _ - /, without .."""
        for pattern in ("**/*.py", "src/*.md", "notes 1.md", "ação/*.md", "a?c_d-e.txt"):
            self.assertEqual(self.call("Glob", {"pattern": pattern}), "allow", pattern)
            self.assertEqual(self.call("Grep", {"pattern": "x", "glob": pattern}), "allow", pattern)
        for pattern in ("/abs/*", "../holding/*", "a/../../x", "*/..", "~/x", "{a,b}", "[.][.]/x", "a\\b", "a\x00b",
                        "", "a\nb"):
            self.assertEqual(self.call("Glob", {"pattern": pattern}), "deny", pattern)
            self.assertEqual(self.call("Grep", {"pattern": "x", "glob": pattern}), "deny", pattern)

    def test_tool_outside(self):
        """A tool outside TOOLS is denied."""
        self.assertEqual(set(data_wall.TOOLS), {"Read", "Edit", "Write", "NotebookEdit", "Grep", "Glob"})
        for tool in ("Bash", "read", "Task", "mcp__files__read", "WebFetch", ""):
            self.assertEqual(self.call(tool, {"file_path": self.path_in("client-a")}), "deny", tool)
            with self.assertRaises(ValueError, msg=tool):
                data_wall.read_event(as_bytes(self.event(tool, {"file_path": self.path_in("client-a")})))

    def test_bad_configuration(self):
        """A configuration outside the closed format is denied."""
        good = self.event("Read", {"file_path": self.path_in("client-a")})
        a_file = self.write(os.path.join(self.base, "a-file"), "x")
        nested = os.path.join(self.dirs["holding"], "inner")
        os.makedirs(nested)
        h, c, s = self.dirs["holding"], self.dirs["client-a"], self.dirs["shared"]
        for i in range(data_wall.MAX_FOLDERS + 1):
            os.makedirs(os.path.join(self.base, "many", str(i)))
        many = [os.path.join(self.base, "many", str(i)) for i in range(data_wall.MAX_FOLDERS + 1)]

        def config(companies, shared=()):
            return {"companies": companies, "shared": list(shared)}

        configs = [[h], "holding", 17, None, {}, {"companies": {"client-a": c}}, {"shared": [s]},
                   dict(config({"client-a": c}), extra=1), {"client-a": c},
                   config({}), config({"holding": 17}), config({"holding": ""}), config({"holding": [h]}),
                   config({"": h}), config({"Holding": h}), config({"a b": h}), config({"-x": h}),
                   config({"holding": " " + h}), config({"holding": h + " "}), config({"holding": "work/holding"}),
                   config({"holding": "~/holding"}), config({"holding": h + "-typo"}), config({"holding": "/"}),
                   config({"holding": a_file}), config({"holding": h, "client-a": h}),
                   config({"holding": h, "inner": nested}),
                   config({"holding": h, "client-a": os.path.join(self.base, "HOLDING")}),
                   config({"client-a": c}, [h, h]), config({"holding": h}, [h]), config({"holding": h}, [nested]),
                   config({"holding": nested}, [h]), config({"client-a": c}, [self.base]), config({"client-a": c}, ["/"]),
                   config({"client-a": c}, ["shared"]), config({"client-a": c}, [7]), config({"client-a": c}, [""]),
                   {"companies": {"client-a": c}, "shared": s}, {"companies": {"client-a": c}, "shared": None},
                   {"companies": [c], "shared": []},
                   config({"c%d" % i: path for i, path in enumerate(many)}), config({"client-a": c}, many)]
        self.assertEqual(wall(as_bytes(good), self.config), "allow")
        for value in configs:
            path = self.write_config(value)
            self.assertEqual(wall(as_bytes(good), path), "deny", repr(value)[:120])
            with self.assertRaises(ValueError, msg=repr(value)[:120]):
                data_wall.load_companies(path)
        with self.assertRaises(ValueError):
            data_wall.load_companies(self.base)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(os.path.dirname(self.config))
        self.assertEqual(wall(as_bytes(good), os.path.basename(self.config)), "deny")
        os.chdir(self.base)
        relative_root = self.write_config(config({"client-a": "client-a"}))
        self.assertEqual(wall(as_bytes(self.event("Read", {"file_path": self.path_in("holding")})), relative_root),
                         "deny")
        with self.assertRaises(ValueError):
            data_wall.load_companies(relative_root)
        os.chdir(here)
        good_text = json.dumps(config({"client-a": c}))
        for raw in (b"", b"{not json", b'{"companies": ', b'{"companies": "\xff"}', b"\xef\xbb\xbf" + good_text.encode(),
                    good_text[:-1].encode() + b', "shared": []}', good_text[:-1].encode() + b', "x": NaN}',
                    good_text.encode() + b" " * (64 * 1024)):
            self.assertEqual(wall(as_bytes(good), self.write_config(None, raw)), "deny", raw[:60])
        for argv in ((), (self.config, self.config), ("companies.json",), (os.path.join(self.base, "missing"),),
                     (self.base,)):
            self.assertEqual(wall(as_bytes(good), *argv), "deny", argv)
        self.assertEqual(data_wall.MAX_FOLDERS, 64)
        self.assertEqual(data_wall.MAX_EVENT_BYTES, 1024 * 1024)
        self.assertEqual(data_wall.MAX_CONFIG_BYTES, 64 * 1024)

    def test_bad_hook_input(self):
        """A hook input outside the closed format is denied."""
        good = self.event("Read", {"file_path": self.path_in("client-a")})
        a_file = self.write(os.path.join(self.base, "a-file"), "x")
        bad = [b"", b"not json", b"[]", b'"text"', b"17", b"null"]
        for key in good:
            bad.append(as_bytes({k: v for k, v in good.items() if k != key}))
        for key, value in (("hook_event_name", "PostToolUse"), ("tool_name", 7), ("cwd", 7), ("cwd", ""),
                           ("cwd", "client-a"), ("cwd", os.path.join(self.base, "missing")), ("cwd", a_file),
                           ("cwd", " " + self.dirs["client-a"]), ("cwd", self.dirs["client-a"] + "/../client-a"),
                           ("tool_input", "cat notes.md"), ("tool_input", ["x"]), ("tool_input", {}),
                           ("tool_input", None)):
            bad.append(as_bytes(dict(good, **{key: value})))
        p = self.path_in("client-a")
        for tool_input in ({"file_path": p, "command": "cat x"}, {"file_path": p, "unknown": 1}, {"file_path": 7},
                           {"file_path": ""}, {"file_path": p + "\x00x"}, {"file_path": p, "offset": -1},
                           {"file_path": p, "offset": True}, {"file_path": p, "offset": "1"},
                           {"file_path": p, "offset": 1.5}, {"file_path": p, "pages": ""}, {"path": p},
                           {"file_path": " " + p}, {"file_path": p + "/../notes.md"},
                           {"file_path": p, "allow_large": True}):
            bad.append(as_bytes(dict(good, tool_input=tool_input)))
        for tool, tool_input in (("Edit", {"file_path": p, "old_string": "a", "new_string": "b", "replace_all": 1}),
                                 ("Edit", {"file_path": p, "old_string": "a"}),
                                 ("Grep", {"pattern": "x", "-i": "yes"}), ("Grep", {"pattern": ""}),
                                 ("Grep", {"pattern": "x", "-o": True}), ("Glob", {"pattern": "**/*.{ts,tsx}"}),
                                 ("Glob", {"pattern": "*", "path": 7}), ("NotebookEdit", {"new_source": "x"})):
            bad.append(as_bytes(self.event(tool, tool_input)))
        bad.append(as_bytes(good).replace(b"Read", b"Re\xffad"))
        bad.append(as_bytes(dict(good, session_id="abc")).replace(b'"abc"', b'"a\xffc"'))
        bad.append(as_bytes(good)[:-1] + b', "tool_name": "Read"}')
        bad.append(as_bytes(good)[:-1] + b', "x": NaN}')
        bad.append(as_bytes(good) + b" " * data_wall.MAX_EVENT_BYTES)
        bad.append(as_bytes(list(good)))
        self.assertEqual(wall(as_bytes(good), self.config), "allow")
        for data in bad:
            self.assertEqual(wall(data, self.config), "deny", data[:160])
            if len(data) <= data_wall.MAX_EVENT_BYTES:
                with self.assertRaises(ValueError, msg=data[:160]):
                    data_wall.read_event(data)

    def test_unexpected_error(self):
        """An unexpected error while deciding is denied."""
        good = as_bytes(self.event("Read", {"file_path": self.path_in("client-a")}))
        self.assertEqual(wall(good, self.config), "allow")
        for name in ("decide", "read_event", "load_companies"):
            with mock.patch.object(data_wall, name, side_effect=RuntimeError("boom")):
                self.assertEqual(wall(good, self.config), "deny", name)


# ---------------------------------------------------------------------------------------------------- fix check

class GitRepo(Case):
    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="t",
                   GIT_AUTHOR_EMAIL="t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True, env=env)

    def make_repo(self):
        self.repo = self.tmp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.filemode", "true")
        for path, text in (("app/total.py", "x = 1\n"), ("tests/test_total.py", "def test():\n    assert 1\n")):
            os.makedirs(os.path.dirname(os.path.join(self.repo, path)), exist_ok=True)
            self.write(os.path.join(self.repo, path), text)
        self.git("add", "app", "tests")
        self.git("commit", "-q", "-m", "start")
        self.git("checkout", "-q", "-b", "work")

    def commit_all(self, message):
        self.git("add", "app", "tests")
        self.git("commit", "-q", "-m", message)

    def check(self, *args):
        result = subprocess.run([sys.executable, "-I", os.path.join(ROOT, EXAMPLES["fix_has_test"]), *args],
                                cwd=self.repo, capture_output=True, text=True, timeout=180)
        return result.returncode


class FixHasTestRules(GitRepo):
    def test_what_a_fix_is(self):
        """A change is a fix when its title or a commit message line has the word fix, fixes, fixed, fixing, bugfix or hotfix, in any case."""
        code = [("M", "app/total.py")]
        for title in ("fix: total", "small fix for the total", "Bug fix: total", "[fix] total", "feat!: fix total",
                      "fixing total", "this is a fix", "Fixes #12", "HOTFIX", "bugfix: x", "fixed the total",
                      "fix(app): total", "total fix."):
            self.assertIsNotNone(fix_verdict(title, [], code), title)
            self.assertIsNotNone(fix_verdict("feat: x", ["first line", title], code), title)
        for title in ("add fixture loader", "prefixed names", "suffix", "fix_total helper", "feat: new screen"):
            self.assertIsNone(fix_verdict(title, [title], code), title)

    def test_revert(self):
        """A line that is exactly in the form git writes for a revert, Revert "...", is not a fix."""
        code = [("M", "app/total.py")]
        self.assertIsNone(fix_verdict('Revert "fix: total"', ['Revert "fix: total"', "This reverts commit abc."], code))
        for line in ('Revert "a" and fix the login crash', 'Revert "a"; fix the crash', 'Revert "fix: a'):
            self.assertIsNotNone(fix_verdict(line, [], code), line)
            self.assertIsNotNone(fix_verdict("feat: x", [line], code), line)
        for title in ("Revert bad merge and fix the crash", "revert and fix x", "  revert fix x", 'revert "fix: x"'):
            self.assertIsNotNone(fix_verdict(title, [], code), title)
        self.assertIsNotNone(fix_verdict('Revert "fix: a"', ["fix: b"], code))
        self.assertIsNotNone(fix_verdict("fix: undo the revert", [], code))

    def test_what_a_test_file_is(self):
        """A fix must add or change a test file: a file under tests/, test/ or __tests__/, or named test_*, *_test.*, *.test.* or *.spec.*."""
        code = ("M", "app/total.py")
        for path in ("tests/x.py", "test/x.py", "a/__tests__/x.js", "a/test_x.py", "a/x_test.go", "a/x.test.ts",
                     "a/x.spec.js", "TESTS/X.PY"):
            self.assertIsNone(fix_verdict("fix: total", [], [code, ("A", path)]), path)
        for path in ("a/testing.py", "a/contest.py", "latest/x.py", "a/attest_x.py", "a/x_tests.py"):
            self.assertIsNotNone(fix_verdict("fix: total", [], [code, ("A", path)]), path)
        self.assertIsNotNone(fix_verdict("fix: total", [], [code]))

    def test_test_that_does_not_count(self):
        """A test file counts only when its content is in no file of the base or of its history: a deleted, renamed or copied test, a test brought back from an older version, or a test whose permission alone changed, does not count."""
        self.make_repo()
        self.git("checkout", "-q", "main")
        self.write(os.path.join(self.repo, "tests/test_total.py"), "def test():\n    assert 10\n")
        self.commit_all("second version of the test")

        def copy(source, target):
            with open(os.path.join(self.repo, source), "rb") as f:
                self.write(os.path.join(self.repo, target), f.read())

        changes = {
            "deleted": lambda: os.remove(os.path.join(self.repo, "tests/test_total.py")),
            "renamed": lambda: self.git("mv", "tests/test_total.py", "tests/test_renamed.py"),
            "copied": lambda: copy("tests/test_total.py", "tests/test_copy.py"),
            "copied from a file that is not a test": lambda: self.write(os.path.join(self.repo, "tests/test_app.py"),
                                                                        "x = 1\n"),
            "permission": lambda: os.chmod(os.path.join(self.repo, "tests/test_total.py"), 0o755),
            "renamed and permission": lambda: (self.git("mv", "tests/test_total.py", "tests/test_moved.py"),
                                               os.chmod(os.path.join(self.repo, "tests/test_moved.py"), 0o755)),
            "link": lambda: os.symlink("test_total.py", os.path.join(self.repo, "tests/test_link.py")),
            "brought back": lambda: self.write(os.path.join(self.repo, "tests/test_total.py"),
                                               "def test():\n    assert 1\n"),
        }
        for label, change in changes.items():
            self.git("checkout", "-q", "-f", "-B", "work", "main")
            self.git("clean", "-q", "-fdx")
            self.write(os.path.join(self.repo, "app/total.py"), "x = 2\n")
            change()
            self.commit_all("fix: total")
            self.assertEqual(self.check("main", "HEAD", "--title", "fix: total"), 1, label)
        self.write(os.path.join(self.repo, "tests/test_moved.py"), "def test():\n    assert 2\n")
        self.commit_all("test for the total")
        self.assertEqual(self.check("main", "HEAD", "--title", "fix: total"), 0)

    def test_only_the_change_counts(self):
        """Only the commits of the change count: the change is read from the version it started from."""
        self.make_repo()
        self.write(os.path.join(self.repo, "app/total.py"), "x = 2\n")
        self.commit_all("fix: total")
        self.git("checkout", "-q", "main")
        self.write(os.path.join(self.repo, "tests/test_total.py"), "def test():\n    assert 3\n")
        self.write(os.path.join(self.repo, "app/total.py"), "x = 3\n")
        self.commit_all("work on main after the change started")
        self.git("checkout", "-q", "-b", "docs", "HEAD~1")
        self.write(os.path.join(self.repo, "README.md"), "# Total\n")
        self.git("add", "README.md")
        self.git("commit", "-q", "-m", "fix typo")
        self.git("checkout", "-q", "-b", "moved", "HEAD~1")
        self.git("mv", "tests/test_total.py", "tests/test_moved.py")
        self.write(os.path.join(self.repo, "app/total.py"), "x = 4\n")
        self.commit_all("fix: total")
        self.assertEqual(self.check("main", "work", "--title", "fix: total"), 1)
        self.assertEqual(self.check("main", "moved", "--title", "fix: total"), 1)
        self.git("checkout", "-q", "-b", "copier", "main~1")
        self.write(os.path.join(self.repo, "tests/test_copy.py"), "def test():\n    assert 3\n")
        self.write(os.path.join(self.repo, "app/total.py"), "x = 5\n")
        self.commit_all("fix: total")
        self.assertEqual(self.check("main", "copier", "--title", "fix: total"), 1)
        self.assertEqual(self.check("main", "docs", "--title", "fix typo"), 0)

    def test_plain_docs(self):
        """A change made only of added or changed plain .md files is exempt, unless one sits in a folder that steers an agent or starts with a dot."""
        self.assertIsNone(fix_verdict("fix typo", [], [("M", "docs/guide.md"), ("A", "README.md")]))
        for files in ([("M", "agents/reviewer.md")], [("M", "skills/x.md")], [("M", ".github/x.md")],
                      [("M", "CLAUDE.md")], [("D", "docs/guide.md")], [("T", "docs/guide.md")],
                      [("M", "docs/guide.md"), ("M", "app/total.py")], [("M", "docs/../x.md")], []):
            self.assertIsNotNone(fix_verdict("fix typo", [], files), files)

    def test_bad_arguments_and_git(self):
        """Bad arguments or a git error end with exit 2, never with a pass."""
        self.make_repo()
        for args in ((), ("main",), ("main", "HEAD"), ("main", "HEAD", "--title"), ("main", "HEAD", "--title", ""),
                     ("-x", "HEAD", "--title", "t"), ("main", "-x", "--title", "t"),
                     ("main", "HEAD", "--title", "t", "extra"), ("main", "HEAD", "--name", "t")):
            self.assertEqual(self.check(*args), 2, args)
        self.assertEqual(self.check("no-such-branch", "HEAD", "--title", "fix: total"), 2)
        out = os.path.join(self.tmp(), "out")
        self.assertEqual(self.check("--output=" + out, "HEAD", "--title", "feat: nothing"), 2)
        self.assertFalse(os.path.exists(out + "..HEAD"))
        self.assertEqual(self.check("main", "HEAD", "--title", "feat: nothing"), 0)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.repo)
        calls, real = [], fix_has_test.git
        with mock.patch.object(fix_has_test, "git", side_effect=lambda *a: calls.append(a) or real(*a)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fix_has_test.main(["main", "HEAD", "--title", "fix: total"]), 1)
        self.assertGreaterEqual(len(calls), 5)
        for call in calls:
            after = call[call.index("--end-of-options") + 1:]
            self.assertTrue(after and not any(a.startswith("-") for a in after), call)
        for raw in ("R100\x00tests/a.py\x00tests/b.py\x00", "C100\x00a\x00b\x00", "M\x00", "X\x00a\x00", "M\x00\x00"):
            with self.assertRaises(RuntimeError, msg=raw):
                fix_has_test.changed_files(raw)
        for raw in ("100644 blob abc", "100644 blob\ttests/a.py\x00", "100644 blob abc\t\x00"):
            with self.assertRaises(RuntimeError, msg=raw):
                fix_has_test.tree(raw)
        def odd_list(*args):
            return {"rev-parse": "a" * 40, "merge-base": "a" * 40, "rev-list": "not-an-object-id"}.get(args[0], "")

        def odd_commit(*args):
            return {"rev-parse": "not-a-commit-id", "merge-base": "a" * 40, "rev-list": "a" * 40}.get(args[0], "")

        for fake in (odd_list, odd_commit):
            with mock.patch.object(fix_has_test, "git", side_effect=fake), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fix_has_test.main(["main", "HEAD", "--title", "fix: t"]), 2, fake.__name__)
        for output in ("", "not a commit\n", "x" * 40 + "\n"):
            with mock.patch.object(fix_has_test, "git", return_value=output), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fix_has_test.main(["main", "HEAD", "--title", "t"]), 2, output)
        with mock.patch.object(fix_has_test, "git", side_effect=RuntimeError("boom")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(fix_has_test.main(["main", "HEAD", "--title", "t"]), 2)
        os.chdir(here)


# ---------------------------------------------------------------------------------------------------- ledger

class LedgerCase(Case):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": self.tmp()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def ledger_lines(self):
        with open(open_items.ledger_path(), "rb") as f:
            return f.read().splitlines()


class OpenItemsRules(LedgerCase):
    def test_close_with_proof(self):
        """An item closes only with proof: an existing file (not a folder), a commit in this repository, or a github.com link."""
        iid = open_items.open_item("Prepare the weekly report")
        folder = os.environ["OPEN_ITEMS_DIR"]
        for proof in ("trust me", "", "https://example.com/x", "0000000", ".", "/", folder, folder + "/",
                      os.path.join(folder, "missing.md")):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                open_items.close_item(iid, proof)
        self.assertIn(iid, open_items.read_state()[0])
        open_items.close_item(iid, self.write(os.path.join(folder, "report.md"), "x"))
        self.assertNotIn(iid, open_items.read_state()[0])
        other = open_items.open_item("Second item")
        open_items.close_item(other, "https://github.com/example/showcase/pull/7")
        self.assertNotIn(other, open_items.read_state()[0])

    def test_messages_open_items(self):
        """Every owner message that is not a short reply opens an item."""
        self.assertEqual(ledger_hook("hook-prompt", as_bytes({"prompt": "Prepare the weekly report"})), (0, None))
        self.assertEqual(ledger_hook("hook-prompt", as_bytes({"prompt": "ok"})), (0, None))
        texts = [e["text"] for e in open_items.read_state()[0].values()]
        self.assertEqual(texts, ["Prepare the weekly report"])

    def test_same_request_once(self):
        """A request that is already open adds no new line; one that was closed opens again."""
        iid = open_items.open_item("Prepare the weekly report")
        self.assertEqual(open_items.open_item("  prepare the   WEEKLY report "), iid)
        self.assertEqual(len(self.ledger_lines()), 1)
        open_items.close_item(iid, "https://github.com/example/showcase/pull/7")
        open_items.open_item("Prepare the weekly report")
        self.assertEqual(len(self.ledger_lines()), 3)
        self.assertIn(iid, open_items.read_state()[0])

    def test_private_ledger(self):
        """The ledger file can be read only by its owner, and a folder the ledger creates can be opened only by its owner."""
        folder = os.path.join(self.tmp(), "new-folder")
        with mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": folder}):
            open_items.open_item("Prepare the weekly report")
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(open_items.ledger_path()).st_mode & 0o777, 0o600)
        top = os.path.join(self.tmp(), "x")
        with mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": os.path.join(top, "y", "z")}):
            open_items.open_item("Prepare the weekly report")
        for folder in (top, os.path.join(top, "y"), os.path.join(top, "y", "z")):
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700, folder)
        top = os.path.join(self.tmp(), "strict")
        old_mask = os.umask(0o277)   # a umask that takes write from the owner: each folder must still be 0700
        try:
            with mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": os.path.join(top, "y")}):
                open_items.open_item("Prepare the weekly report")
        finally:
            os.umask(old_mask)
        for folder in (top, os.path.join(top, "y")):
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700, folder)
        folder = os.path.join(self.tmp(), "created-private")
        with mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": folder}), mock.patch.object(open_items.os, "chmod"):
            open_items.open_item("Prepare the weekly report")   # private from the moment it is created
            self.assertEqual(os.stat(open_items.ledger_path()).st_mode & 0o777, 0o600)

    def test_compaction(self):
        """After a compaction every open item is handed back, up to INJECT_LIMIT characters, then the path of the full ledger."""
        for i in range(3):
            open_items.open_item(f"item {i}")
        code, out = ledger_hook("hook-compact", as_bytes({"hook_event_name": "SessionStart"}))
        text = out["hookSpecificOutput"]["additionalContext"]
        for i in range(3):
            self.assertIn(f"item {i}", text)
        for i in range(200):
            open_items.open_item(f"long item {i} " + "x" * 100)
        text = open_items.render(*open_items.read_state())
        self.assertLessEqual(len(text), open_items.INJECT_LIMIT + 400)
        self.assertIn(open_items.ledger_path(), text)

    def test_long_item(self):
        """An item longer than ITEM_CHARS is handed back cut, and says it was cut."""
        self.assertEqual(open_items.ITEM_CHARS, 200)
        open_items.open_item("short item")
        open_items.open_item("a" * 150 + "b" * 100)
        text = open_items.render(*open_items.read_state())
        self.assertIn("a" * 150 + "b" * 50 + " (cut: 50 more characters)", text)
        self.assertNotIn("b" * 51, text)
        self.assertEqual(text.splitlines()[-1][-len("] short item"):], "] short item")
        self.assertEqual(text.count("(cut:"), 1)

    def test_item_written_whole(self):
        """An item is written whole to the ledger, however long."""
        text = "Request " + "x" * 8805
        iid = open_items.open_item(text)
        self.assertEqual(open_items.read_state()[0][iid]["text"], text)
        self.assertIn(f"(cut: {len(text) - open_items.ITEM_CHARS} more characters)",
                      open_items.render(*open_items.read_state()))
        ledger_hook("hook-prompt", as_bytes({"prompt": "Another " + "y" * 9000}))
        self.assertIn("Another " + "y" * 9000, [e["text"] for e in open_items.read_state()[0].values()])

    def test_ledger_not_found(self):
        """A ledger folder that cannot be used, such as an empty OPEN_ITEMS_DIR, gives a visible warning, never an empty list."""
        open_items.open_item("still open")
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.tmp())
        with mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": ""}):
            for command, data in (("hook-compact", b"{}"), ("hook-prompt", as_bytes({"prompt": "Do it"}))):
                code, out = ledger_hook(command, data)
                self.assertFalse(code, command)
                self.assertIn("open-items ledger failed", out.get("systemMessage", ""), command)
                self.assertNotIn("OPEN ITEMS (0)", json.dumps(out), command)
            with self.assertRaises(ValueError):
                open_items.read_state()
        self.assertEqual(os.listdir("."), [])

    def test_bad_hook_input(self):
        """A hook input that is not a UTF-8 JSON object with a non-empty text prompt gives a visible warning."""
        for data in (b"", b"not json", b"[]", b"17", b"{}", as_bytes({"prompt": 7}), as_bytes({"prompt": ""}),
                     as_bytes({"prompt": "   "}), as_bytes({"prompt": None}), b'{"prompt": "a\xff"}',
                     as_bytes({"prompt": "x"}) + b" " * (open_items.MAX_EVENT_BYTES + 1)):
            code, out = ledger_hook("hook-prompt", data)
            self.assertEqual(code, 0)
            self.assertIn("open-items ledger failed", (out or {}).get("systemMessage", ""), data[:40])
            self.assertEqual(open_items.read_state()[0], {}, data[:40])
            with self.assertRaises(ValueError, msg=data[:40]):
                open_items.hook_prompt(open_items.read_event(data[:open_items.MAX_EVENT_BYTES + 1]))
        open_items.open_item("still here")
        code, out = ledger_hook("hook-compact", b"not json")
        self.assertIn("warning:", out["hookSpecificOutput"]["additionalContext"])
        self.assertIn("still here", out["hookSpecificOutput"]["additionalContext"])

    def test_damaged_line(self):
        """A damaged ledger line, even one that is not UTF-8, is nested too deep or has no line end, gives a visible warning and does not stop the rest from being read or written."""
        open_items.open_item("one")
        for i, damaged in enumerate((b"{broken", b"[]", b'{"t": "open"}', b'{"t": "open", "id": "x"}',
                                     b'{"t": "other", "id": "x"}', b'{"t": "close", "id": 7}', b"\xff\xfe{",
                                     b'{"t": "open", "id": "y", "text": "\xc3"}', b"\x00", b"[" * 200000)):
            before = open_items.read_state()[1]
            with open(open_items.ledger_path(), "ab") as f:
                f.write(damaged + b"\n")
            items, bad = open_items.read_state()
            self.assertEqual(bad, before + 1, damaged)
            code, out = ledger_hook("hook-prompt", as_bytes({"prompt": f"Another request {i}"}))
            self.assertEqual(code, 0)
            self.assertIn("damaged line", (out or {}).get("systemMessage", ""), damaged)
            texts = [e["text"] for e in open_items.read_state()[0].values()]
            self.assertIn("one", texts, damaged)
            self.assertIn(f"Another request {i}", texts, damaged)
            code, out = ledger_hook("hook-compact", b"{}")
            context = out["hookSpecificOutput"]["additionalContext"]
            self.assertIn("warning:", context, damaged)
            self.assertIn("one", context, damaged)
            self.assertIn(f"Another request {i}", context, damaged)
        iid = open_items.open_item("closed after a cut line")
        with open(open_items.ledger_path(), "ab") as f:
            f.write(b'{"t": "op')                                # a last line with no line end
        open_items.close_item(iid, "https://github.com/example/showcase/pull/7")
        self.assertNotIn(iid, open_items.read_state()[0])
        open_items.open_item("written after a cut line")
        texts = [e["text"] for e in open_items.read_state()[0].values()]
        self.assertIn("written after a cut line", texts)

    def test_never_blocks(self):
        """A hook never blocks the session: it exits 0."""
        not_a_folder = self.write(os.path.join(os.environ["OPEN_ITEMS_DIR"], "file"), "x")
        for hook_name in ("hook-prompt", "hook-compact"):
            for data, folder in ((b"not json", os.environ["OPEN_ITEMS_DIR"]),
                                 (as_bytes({"prompt": "Do it"}), os.path.join(not_a_folder, "x"))):
                result = run_script(EXAMPLES["open_items"], data, hook_name, env={"OPEN_ITEMS_DIR": folder})
                self.assertEqual(result.returncode, 0, (hook_name, data))
                self.assertTrue(result.stdout.strip(), (hook_name, data))


# ---------------------------------------------------------------------------------------------------- README

class ReadmePromises(WallCase):
    def test_send_gate_promise(self):
        """The send gate allows a send tool only when the latest entry it does not skip is the owner's explicit order to send."""
        for entries, expected in (([owner("looks good")], b"deny"), ([owner("send it")], b""),
                                  ([owner("send it"), agent("Sending."), TOOL_RESULT], b""),
                                  ([owner("send it"), agent("Sending."), QUEUED], b"deny")):
            event = {"hook_event_name": "PreToolUse", "tool_name": SEND, "transcript_path": self.transcript(*entries)}
            result = run_script(EXAMPLES["send_gate"], as_bytes(event))
            self.assertEqual(result.returncode, 0)
            self.assertIn(expected, result.stdout)
            self.assertEqual(bool(result.stdout.strip()), bool(expected))

    def test_data_wall_promise(self):
        """The data wall allows only paths inside the session's own folder (or a declared shared folder); everything else is denied."""
        for folder in ("holding", "nobody"):
            for tool, tool_input in self.minimal_inputs(self.path_in(folder)).items():
                result = run_script(EXAMPLES["data_wall"], as_bytes(self.event(tool, tool_input)), self.config)
                self.assertIn(b'"deny"', result.stdout, (folder, tool))
        for folder in ("client-a", "shared"):
            result = run_script(EXAMPLES["data_wall"], as_bytes(self.event("Read", {"file_path": self.path_in(folder)})),
                                self.config)
            self.assertEqual(result.stdout.strip(), b"", folder)

    def test_closed_format_promise(self):
        """The send gate and the data wall deny any input outside their closed format, and any error while deciding."""
        for script, args in (("send_gate", ()), ("data_wall", (self.config,)), ("data_wall", ())):
            for data in (b"not json", b"{}", b"\xff"):
                result = run_script(EXAMPLES[script], data, *args)
                self.assertEqual(result.returncode, 0)
                self.assertIn(b'"deny"', result.stdout, (script, data))

    def test_fix_check_promise(self):
        """The CI check refuses a fix that adds or changes no test file, unless it changes only plain .md files, and this repository runs it on its own pull requests."""
        self.assertIsNotNone(fix_verdict("fix: total", [], [("M", "app/total.py")]))
        self.assertIsNone(fix_verdict("fix: typo", [], [("M", "README.md")]))
        self.assertIsNone(fix_verdict("fix: total", [], [("M", "app/total.py"), ("M", "tests/test_t.py")]))
        steps = Workflow.steps()
        self.assertTrue(any("examples/ci/fix_has_test.py" in s.get("run", "") for s in steps))

    def test_ledger_promise(self):
        """The open-items ledger never blocks work: when it fails, it says so in a visible message."""
        result = run_script(EXAMPLES["open_items"], b"not json", "hook-prompt", env={"OPEN_ITEMS_DIR": self.tmp()})
        self.assertEqual(result.returncode, 0)
        self.assertIn("open-items ledger failed", json.loads(result.stdout)["systemMessage"])

    def test_rules_have_tests(self):
        """Each example lists its rules at the top of its file, and every rule is the docstring of a test."""
        for name, rules in RulesAndTests.example_rules().items():
            self.assertGreaterEqual(len(rules), 6, name)
            for rule in rules:
                self.assertIn(rule, RulesAndTests.all_docstrings(), rule)


# ---------------------------------------------------------------------------------------------------- whole-input check

class ClosedInputVariations(WallCase):
    """The good input of each hook, changed one thing at a time, never gets through."""

    def good_send(self):
        return {"hook_event_name": "PreToolUse", "tool_name": SEND,
                "transcript_path": self.transcript(owner("send it"))}

    def test_send_gate_variations(self):
        good = self.good_send()
        self.assertEqual(gate(as_bytes(good)), "allow")
        count = 0
        for label, variant in variations(good):
            self.assertEqual(gate(as_bytes(variant)), "deny", label)
            count += 1
        for label, data in byte_variations(good):
            self.assertEqual(gate(data), "deny", label)
            count += 1
        entry = owner("send it")
        for label, variant in variations(entry):
            self.assertEqual(self.send(variant), "deny", "transcript " + label)
            self.assertEqual(self.send(entry, variant), "deny", "transcript, after the order: " + label)
            count += 2
        self.assertGreater(count, 100)

    def test_data_wall_variations(self):
        count = 0
        for tool, tool_input in self.minimal_inputs(self.path_in("client-a")).items():
            if tool in ("Grep", "Glob"):
                tool_input = {k: v for k, v in tool_input.items() if k != "path"}
            good = self.event(tool, tool_input)
            self.assertEqual(wall(as_bytes(good), self.config), "allow", tool)
            for label, variant in variations(good):
                self.assertEqual(wall(as_bytes(variant), self.config), "deny", f"{tool}: {label}")
                count += 1
            for key, (kind, required) in data_wall.TOOLS[tool].items():
                if required:
                    continue
                for other in OTHER_TYPES + [""]:
                    fits = {data_wall.FLAG: type(other) is bool, data_wall.COUNT: type(other) is int and other >= 0,
                            data_wall.TEXT: isinstance(other, str) and other,
                            data_wall.PATH: isinstance(other, str) and other,
                            data_wall.GLOB: isinstance(other, str) and other}[kind]
                    if fits:
                        continue
                    variant = dict(good, tool_input=dict(tool_input, **{key: other}))
                    self.assertEqual(wall(as_bytes(variant), self.config), "deny", f"{tool}: {key}={other!r}")
                    count += 1
        good = self.event("Read", {"file_path": self.path_in("client-a")})
        for label, data in byte_variations(good):
            self.assertEqual(wall(data, self.config), "deny", label)
            count += 1
        good_config = {"companies": {"client-a": self.dirs["client-a"]}, "shared": []}
        self.assertEqual(wall(as_bytes(good), self.write_config(good_config)), "allow")
        for label, variant in variations(good_config):
            self.assertEqual(wall(as_bytes(good), self.write_config(variant)), "deny", "config " + label)
            count += 1
        for label, data in byte_variations(good_config):
            self.assertEqual(wall(as_bytes(good), self.write_config(None, data)), "deny", "config " + label)
            count += 1
        self.assertGreater(count, 300)

    def test_ledger_variations(self):
        patcher = mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": self.tmp()})
        patcher.start()
        self.addCleanup(patcher.stop)
        good = {"prompt": "Prepare the weekly report"}
        self.assertEqual(ledger_hook("hook-prompt", as_bytes(good)), (0, None))
        count = 0
        for label, data in [(lbl, as_bytes(v)) for lbl, v in variations(good)] + list(byte_variations(good)):
            code, out = ledger_hook("hook-prompt", data)
            self.assertEqual(code, 0, label)
            self.assertIn("systemMessage", out or {}, label)
            count += 1
        self.assertGreater(count, 10)


# ---------------------------------------------------------------------------------------------------- wiring

class Settings(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "examples", "settings.example.json"), encoding="utf-8") as f:
            self.hooks = json.load(f)["hooks"]

    def matcher_of(self, script):
        found = [entry["matcher"] for entry in self.hooks["PreToolUse"]
                 for hook in entry["hooks"] if script in hook["command"]]
        self.assertEqual(len(found), 1, script)
        return found[0]

    def test_data_wall_is_wired_to_every_tool_it_covers(self):
        self.assertEqual(set(self.matcher_of("data_wall.py").split("|")), set(data_wall.TOOLS))
        command = [h["command"] for e in self.hooks["PreToolUse"] for h in e["hooks"] if "data_wall.py" in h["command"]]
        self.assertTrue(os.path.isabs(command[0].split()[-1]))

    def test_send_gate_is_wired_to_every_send_tool(self):
        matcher = re.compile(self.matcher_of("send_gate.py"))
        for name in send_gate.SEND_NAMES:
            for tool in (name, "mcp__any_server__" + name):
                self.assertTrue(matcher.fullmatch(tool), tool)
                self.assertTrue(send_gate.SEND_TOOL.fullmatch(tool), tool)

    def ledger_commands(self):
        return {h["command"].rsplit(" ", 1)[-1]: h["command"] for event in ("UserPromptSubmit", "SessionStart")
                for e in self.hooks[event] for h in e["hooks"]}

    def test_ledger_is_wired(self):
        self.assertEqual(set(self.ledger_commands()), {"hook-prompt", "hook-compact"})

    def test_every_command_starts_from_the_project_folder(self):
        for event in self.hooks.values():
            for entry in event:
                for hook in entry["hooks"]:
                    self.assertRegex(hook["command"], r'python3 "\$CLAUDE_PROJECT_DIR"/examples/', hook["command"])
        for command in self.ledger_commands().values():
            self.assertTrue(command.startswith('OPEN_ITEMS_DIR="$CLAUDE_PROJECT_DIR/.open_items" '), command)

    def test_ledger_hooks_work_from_a_subfolder(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        os.symlink(os.path.join(ROOT, "examples"), os.path.join(project.name, "examples"))
        sub = os.path.join(project.name, "deep", "sub")
        os.makedirs(sub)
        env = {k: v for k, v in os.environ.items() if k != "OPEN_ITEMS_DIR"}
        env["CLAUDE_PROJECT_DIR"] = project.name
        commands = self.ledger_commands()
        r = subprocess.run(["/bin/sh", "-c", commands["hook-prompt"]], cwd=sub, env=env, capture_output=True,
                           input=as_bytes({"prompt": "Prepare the weekly report"}), timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        r = subprocess.run(["/bin/sh", "-c", commands["hook-compact"]], cwd=sub, env=env, capture_output=True,
                           input=b"{}", timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("OPEN ITEMS (1)", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(os.path.isfile(os.path.join(project.name, ".open_items", "open_items.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(sub, ".open_items")))


class Workflow(unittest.TestCase):
    PATH = os.path.join(ROOT, ".github", "workflows", "tests.yml")

    @classmethod
    def text(cls):
        with open(cls.PATH, encoding="utf-8") as f:
            return f.read()

    @classmethod
    def steps(cls):
        """The steps, read as '- key: value' blocks (no YAML library needed)."""
        steps, current = [], None
        for line in cls.text().splitlines():
            m = re.match(r"^\s*- (\w[\w-]*):\s*(.*)$", line)
            if m and line.startswith("      - "):
                current = {m.group(1): m.group(2)}
                steps.append(current)
            elif current is not None and re.match(r"^        (\w[\w-]*):\s*(.*)$", line):
                key, value = re.match(r"^        (\w[\w-]*):\s*(.*)$", line).groups()
                current[key] = value
        return steps

    def test_the_fix_step_runs_on_pull_requests(self):
        step = [s for s in self.steps() if "examples/ci/fix_has_test.py" in s.get("run", "")]
        self.assertEqual(len(step), 1)
        self.assertEqual(step[0].get("if"), "github.event_name == 'pull_request'")
        self.assertIn('--title "$PR_TITLE"', step[0]["run"])
        self.assertIn("pull_request:", self.text())

    def test_the_check_runs_again_when_the_title_changes(self):
        self.assertIn("  pull_request:\n    types: [opened, synchronize, reopened, edited]\n", self.text())

    def test_the_token_only_reads(self):
        text = self.text()
        self.assertIn("\npermissions:\n  contents: read\njobs:", text)
        self.assertEqual(len(re.findall(r"^\s*permissions:", text, re.M)), 1)
        self.assertNotRegex(text, r"(?i)\bwrite\b|write-all|read-all")
        self.assertIn("persist-credentials: false", text)

    def test_actions_are_pinned_by_commit(self):
        uses = re.findall(r"uses:\s*(\S+)", self.text())
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

    def test_the_tests_run_on_every_python(self):
        self.assertEqual(re.findall(r'^\s+- python-version: "([\d.]+)"$', self.text(), re.M), ["3.9", "3.12", "3.15"])
        self.assertIn("python-version: ${{ matrix.python-version }}", self.text())
        self.assertIn("fail-fast: false", self.text())


# ---------------------------------------------------------------------------------------------------- rules and tests

class RulesAndTests(unittest.TestCase):
    RULE_CLASSES = ("SendGateRules", "DataWallRules", "FixHasTestRules", "OpenItemsRules", "ReadmePromises")

    @staticmethod
    def example_rules():
        rules = {}
        for name, path in EXAMPLES.items():
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                doc = ast.get_docstring(ast.parse(f.read()))
            after = doc.split(RULES_HEADER + "\n", 1)[1].splitlines()
            rules[name] = []
            for line in after:
                if not line.startswith("- "):
                    break
                rules[name].append(line[2:].strip())
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        section = readme.split("\n## What these examples do\n\n", 1)[1].split("\n## ", 1)[0]
        rules["README"] = [line[2:].strip() for line in section.splitlines() if line.startswith("- ")]
        return rules

    @classmethod
    def rule_tests(cls):
        found = {}
        for class_name in cls.RULE_CLASSES:
            klass = globals()[class_name]
            for attr in dir(klass):
                if attr.startswith("test_"):
                    found[f"{class_name}.{attr}"] = " ".join((getattr(klass, attr).__doc__ or "").split())
        return found

    @classmethod
    def all_docstrings(cls):
        return list(cls.rule_tests().values())

    def test_every_rule_is_a_test_and_every_test_a_rule(self):
        rules = [rule for group in self.example_rules().values() for rule in group]
        docs = self.all_docstrings()
        self.assertEqual(len(rules), len(set(rules)))
        for rule in rules:
            self.assertEqual(docs.count(rule), 1, rule)
        for test, doc in self.rule_tests().items():
            self.assertIn(doc, rules, test)


if __name__ == "__main__":
    unittest.main()
