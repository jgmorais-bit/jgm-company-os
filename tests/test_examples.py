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
        for name in ("holding", "client-a", "shared"):
            self.dirs[name] = os.path.join(self.base, name)
            os.makedirs(self.dirs[name])
        self.config = self.write_config({"holding": self.dirs["holding"], "client-a": self.dirs["client-a"]})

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

    def test_no_example_promises_to_fail_closed(self):
        for path in EXAMPLES.values():
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                text = " ".join(f.read().split()).lower()
            for promise in ("fail closed", "fails closed", "failing closed"):
                self.assertNotIn(promise, text, path)


# ---------------------------------------------------------------------------------------------------- send gate

class SendGateRules(Case):
    def test_send_tools(self):
        """A tool whose name ends in one of SEND_NAMES, on any server, needs the owner's order; any other tool passes."""
        names = ("send_message", "send_email", "reply", "forward", "send_draft", "post_message", "create_invite")
        for name in names:
            for tool in (name, "mcp__mail__" + name, "mcp__claude_ai_Chat__" + name):
                self.assertEqual(self.send(owner("looks good"), tool=tool), "deny", tool)
                self.assertEqual(self.send(owner("send it"), tool=tool), "allow", tool)
        for tool in ("Read", "Bash", "mcp__mail__list_messages", "mcp__mail__get_draft", "send_message_status"):
            self.assertEqual(self.send(owner("looks good"), tool=tool), "allow", tool)

    def test_last_owner_message(self):
        """The owner's last message is the last transcript entry with type user and role user."""
        self.assertEqual(self.send(owner("draft it"), owner("send it")), "allow")
        self.assertEqual(self.send(owner("send it"), owner("wait, change the subject")), "deny")
        self.assertEqual(self.send(owner("send it"), agent("Sending now."), {"type": "system", "content": "x"}),
                         "allow")

    def test_tool_results_are_not_the_owner(self):
        """An entry whose content is only tool results is not a message from the owner."""
        self.assertEqual(self.send(owner("send it"), TOOL_RESULT, TOOL_RESULT), "allow")
        mixed = owner([{"type": "tool_result", "tool_use_id": "toolu_x", "content": "done"},
                       {"type": "text", "text": "send it"}])
        self.assertEqual(self.send(owner("send it"), mixed), "deny")

    def test_what_an_order_is(self):
        """An order is the whole message: send, send it, go ahead and send, ship it, optionally with now."""
        for text in ("send", "send it", "Send it now.", "go ahead and send", "ship it", "ok, send it",
                     "send the email", "dispatch", "  send it!  "):
            self.assertEqual(self.send(owner(text)), "allow", text)
            self.assertEqual(self.send(owner([{"type": "text", "text": text}])), "allow", text)
        for text in ("send it please", "please send it", "send it to everyone", "sent", "looks good, send"):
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

    def test_agent_words(self):
        """Words written by the agent never count as the owner's order."""
        self.assertEqual(self.send(owner("draft it"), agent("send it")), "deny")
        self.assertEqual(self.send(owner("draft it"), agent("send it", "user", "assistant")), "deny")
        self.assertEqual(self.send(owner("draft it"), agent("send it", "assistant", "user")), "deny")
        self.assertEqual(self.send(owner("draft it"), {"type": "assistant", "message": {"role": "user",
                                                                                        "content": "send it"}}), "deny")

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
        """A session belongs to the company whose root folder contains its working directory."""
        sub = os.path.join(self.dirs["holding"], "deep", "sub")
        os.makedirs(sub)
        self.assertEqual(self.call("Read", {"file_path": self.path_in("holding")}, cwd=sub), "allow")
        self.assertEqual(self.call("Read", {"file_path": self.path_in("client-a")}, cwd=sub), "deny")
        _, out = run_in_process(data_wall.main, as_bytes(self.event("Read", {"file_path": self.path_in("client-a")},
                                                                     cwd=sub)), [self.config])
        self.assertIn("company 'holding'", out)

    def test_own_and_outside(self):
        """A session may touch its own company's folder and folders outside every company."""
        for tool, tool_input in self.minimal_inputs(self.path_in("client-a")).items():
            self.assertEqual(self.call(tool, tool_input), "allow", tool)
        for tool, tool_input in self.minimal_inputs(self.path_in("shared")).items():
            self.assertEqual(self.call(tool, tool_input), "allow", tool)
        archive = os.path.join(self.base, "holding-archive")
        os.makedirs(archive)
        self.assertEqual(self.call("Read", {"file_path": os.path.join(archive, "x.md")}), "allow")

    def test_other_company(self):
        """A session never touches another company's folder, and a session outside every company touches no company folder."""
        for cwd in (self.dirs["client-a"], self.dirs["shared"]):
            for tool, tool_input in self.minimal_inputs(self.path_in("holding")).items():
                self.assertEqual(self.call(tool, tool_input, cwd=cwd), "deny", (cwd, tool))
            for tool in ("Grep", "Glob"):
                tool_input = dict(self.minimal_inputs(self.dirs["holding"])[tool])
                self.assertEqual(self.call(tool, tool_input, cwd=cwd), "deny", (cwd, tool))

    def test_paths_resolved(self):
        """Paths are compared after resolving ~, relative paths, .., symbolic links and letter case."""
        link = os.path.join(self.dirs["client-a"], "link")
        os.symlink(self.dirs["holding"], link)
        for path in ("../holding/plan.md", os.path.join(self.dirs["client-a"], "..", "holding", "plan.md"),
                     "~/holding/plan.md", os.path.join(link, "plan.md"), "link/plan.md",
                     os.path.join(self.base, "HOLDING", "plan.md"), os.path.join(self.base, "Holding")):
            with mock.patch.dict(os.environ, {"HOME": self.base}):
                self.assertEqual(self.call("Read", {"file_path": path}), "deny", path)
                self.assertEqual(self.call("Grep", {"pattern": "x", "path": path}), "deny", path)
        self.assertEqual(self.call("Read", {"file_path": "~nobody-here-at-all/x"}), "deny")
        with mock.patch.dict(os.environ, {"HOME": self.dirs["client-a"]}):
            self.assertEqual(self.call("Read", {"file_path": "~/notes.md"}), "allow")
        self.assertEqual(self.call("Read", {"file_path": "notes.md"}), "allow")
        accented = os.path.join(self.base, unicodedata.normalize("NFC", "ação"))
        os.makedirs(accented, exist_ok=True)
        config = self.write_config({"client-a": self.dirs["client-a"], "acao": accented})
        decomposed = os.path.join(self.base, unicodedata.normalize("NFD", "ação"), "x.md")
        self.assertEqual(self.call("Read", {"file_path": decomposed}, config=config), "deny")

    def test_search_above_a_company(self):
        """A search whose folder contains another company's folder is denied."""
        for tool in ("Grep", "Glob"):
            for path in (self.base, "..", "/"):
                tool_input = dict(self.minimal_inputs(path)[tool])
                self.assertEqual(self.call(tool, tool_input), "deny", (tool, path))
            self.assertEqual(self.call("Read", {"file_path": self.base}), "allow")

    def test_search_without_path(self):
        """Grep and Glob without a path search the working directory."""
        for tool, tool_input in (("Grep", {"pattern": "x"}), ("Glob", {"pattern": "**/*.md"})):
            self.assertEqual(self.call(tool, tool_input), "allow", tool)
            self.assertEqual(self.call(tool, tool_input, cwd=self.base), "deny", tool)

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
        h = self.dirs["holding"]
        configs = [[h], "holding", 17, None, {}, {"holding": 17}, {"holding": ""}, {"holding": [h]},
                   {"": h}, {"Holding": h}, {"a b": h}, {"-x": h}, {"holding": " " + h}, {"holding": h + " "},
                   {"holding": "work/holding"}, {"holding": "~/holding"}, {"holding": h + "-typo"},
                   {"holding": "/"}, {"holding": a_file}, {"holding": h, "client-a": h},
                   {"holding": h, "inner": nested}, {"holding": h, "client-a": os.path.join(self.base, "HOLDING")},
                   {"c%d" % i: os.path.join(self.base, "many", str(i)) for i in range(data_wall.MAX_COMPANIES + 1)}]
        for i in range(data_wall.MAX_COMPANIES + 1):
            os.makedirs(os.path.join(self.base, "many", str(i)))
        self.assertEqual(wall(as_bytes(good), self.config), "allow")
        for config in configs:
            path = self.write_config(config)
            self.assertEqual(wall(as_bytes(good), path), "deny", repr(config)[:120])
            with self.assertRaises(ValueError, msg=repr(config)[:120]):
                data_wall.load_companies(path)
        with self.assertRaises(ValueError):
            data_wall.load_companies(self.base)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(os.path.dirname(self.config))
        self.assertEqual(wall(as_bytes(good), os.path.basename(self.config)), "deny")
        os.chdir(self.base)
        relative_root = self.write_config({"client-a": "client-a"})
        self.assertEqual(wall(as_bytes(self.event("Read", {"file_path": self.path_in("holding")})), relative_root),
                         "deny")
        with self.assertRaises(ValueError):
            data_wall.load_companies(relative_root)
        os.chdir(here)
        for raw in (b"", b"{not json", b'{"holding": ', b'{"holding": "\xff"}', b"\xef\xbb\xbf{}",
                    ('{"holding": %s, "holding": %s}' % (json.dumps(h), json.dumps(h))).encode("utf-8"),
                    b'{"holding": NaN}', json.dumps({"holding": h}).encode("utf-8") + b" " * (64 * 1024)):
            self.assertEqual(wall(as_bytes(good), self.write_config(None, raw)), "deny", raw[:60])
        for argv in ((), (self.config, self.config), ("companies.json",), (os.path.join(self.base, "missing"),),
                     (self.base,)):
            self.assertEqual(wall(as_bytes(good), *argv), "deny", argv)
        self.assertEqual(data_wall.MAX_COMPANIES, 64)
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
                           ("tool_input", "cat notes.md"), ("tool_input", ["x"]), ("tool_input", {}),
                           ("tool_input", None)):
            bad.append(as_bytes(dict(good, **{key: value})))
        p = self.path_in("client-a")
        for tool_input in ({"file_path": p, "command": "cat x"}, {"file_path": p, "unknown": 1}, {"file_path": 7},
                           {"file_path": ""}, {"file_path": p + "\x00x"}, {"file_path": p, "offset": -1},
                           {"file_path": p, "offset": True}, {"file_path": p, "offset": "1"},
                           {"file_path": p, "offset": 1.5}, {"file_path": p, "pages": ""}, {"path": p}):
            bad.append(as_bytes(dict(good, tool_input=tool_input)))
        for tool, tool_input in (("Edit", {"file_path": p, "old_string": "a", "new_string": "b", "replace_all": 1}),
                                 ("Edit", {"file_path": p, "old_string": "a"}),
                                 ("Grep", {"pattern": "x", "-i": "yes"}), ("Grep", {"pattern": ""}),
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
        for path, text in (("app/total.py", "x = 1\n"), ("tests/test_total.py", "def test():\n    assert 1\n")):
            os.makedirs(os.path.dirname(os.path.join(self.repo, path)), exist_ok=True)
            self.write(os.path.join(self.repo, path), text)
        self.git("add", "app", "tests")
        self.git("commit", "-q", "-m", "start")
        self.git("checkout", "-q", "-b", "work")

    def check(self, *args):
        result = subprocess.run([sys.executable, "-I", os.path.join(ROOT, EXAMPLES["fix_has_test"]), *args],
                                cwd=self.repo, capture_output=True, text=True, timeout=60)
        return result.returncode


class FixHasTestRules(GitRepo):
    def test_what_a_fix_is(self):
        """A change is a fix when its title or a commit message line has the word fix, fixes, fixed, fixing, bugfix or hotfix, in any case."""
        code = [("M", "app/total.py")]
        for title in ("fix: total", "small fix for the total", "Bug fix: total", "[fix] total", "feat!: fix total",
                      "fixing total", "this is a fix", "Fixes #12", "HOTFIX", "bugfix: x", "fixed the total",
                      "fix(app): total", "total fix."):
            self.assertIsNotNone(fix_has_test.verdict(title, [], code), title)
            self.assertIsNotNone(fix_has_test.verdict("feat: x", ["first line", title], code), title)
        for title in ("add fixture loader", "prefixed names", "suffix", "fix_total helper", "feat: new screen"):
            self.assertIsNone(fix_has_test.verdict(title, [title], code), title)

    def test_revert(self):
        """A line that starts with Revert is not a fix."""
        code = [("M", "app/total.py")]
        self.assertIsNone(fix_has_test.verdict('Revert "fix: total"', ['Revert "fix: total"', "  revert fix x"], code))
        self.assertIsNotNone(fix_has_test.verdict('Revert "fix: a"', ["fix: b"], code))
        self.assertIsNotNone(fix_has_test.verdict("fix: undo the revert", [], code))

    def test_what_a_test_file_is(self):
        """A fix must add or change a test file: a file under tests/, test/ or __tests__/, or named test_*, *_test.*, *.test.* or *.spec.*."""
        code = ("M", "app/total.py")
        for path in ("tests/x.py", "test/x.py", "a/__tests__/x.js", "a/test_x.py", "a/x_test.go", "a/x.test.ts",
                     "a/x.spec.js", "TESTS/X.PY"):
            self.assertIsNone(fix_has_test.verdict("fix: total", [], [code, ("A", path)]), path)
        for path in ("a/testing.py", "a/contest.py", "latest/x.py", "a/attest_x.py", "a/x_tests.py"):
            self.assertIsNotNone(fix_has_test.verdict("fix: total", [], [code, ("A", path)]), path)
        self.assertIsNotNone(fix_has_test.verdict("fix: total", [], [code]))

    def test_test_that_does_not_count(self):
        """A deleted test, or a test renamed or copied without a change, does not count."""
        code = ("M", "app/total.py")
        for status in ("D", "R100", "C100"):
            self.assertIsNotNone(fix_has_test.verdict("fix: total", [], [code, (status, "tests/test_b.py")]), status)
        for status in ("A", "M", "R087", "C050"):
            self.assertIsNone(fix_has_test.verdict("fix: total", [], [code, (status, "tests/test_b.py")]), status)
        self.make_repo()
        self.write(os.path.join(self.repo, "app/total.py"), "x = 2\n")
        self.git("mv", "tests/test_total.py", "tests/test_renamed.py")
        self.git("commit", "-q", "-am", "fix: total")
        self.assertEqual(self.check("main", "HEAD", "--title", "fix: total"), 1)
        self.write(os.path.join(self.repo, "tests/test_renamed.py"), "def test():\n    assert 2\n")
        self.git("commit", "-q", "-am", "test for the total")
        self.assertEqual(self.check("main", "HEAD", "--title", "fix: total"), 0)

    def test_plain_docs(self):
        """A change made only of added or changed plain .md files is exempt, unless one sits in a folder that steers an agent or starts with a dot."""
        self.assertIsNone(fix_has_test.verdict("fix typo", [], [("M", "docs/guide.md"), ("A", "README.md")]))
        for files in ([("M", "agents/reviewer.md")], [("M", "skills/x.md")], [("M", ".github/x.md")],
                      [("M", "CLAUDE.md")], [("D", "docs/guide.md")], [("R100", "docs/guide.md")],
                      [("M", "docs/guide.md"), ("M", "app/total.py")], [("M", "docs/../x.md")], []):
            self.assertIsNotNone(fix_has_test.verdict("fix typo", [], files), files)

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
        calls = []
        with mock.patch.object(fix_has_test, "git", side_effect=lambda *a: calls.append(a) or ""), \
                contextlib.redirect_stdout(io.StringIO()):
            fix_has_test.main(["main", "HEAD", "--title", "t"])
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call[-2], "--end-of-options", call)
        with mock.patch.object(fix_has_test, "git", side_effect=RuntimeError("boom")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(fix_has_test.main(["main", "HEAD", "--title", "t"]), 2)


# ---------------------------------------------------------------------------------------------------- ledger

class LedgerCase(Case):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"OPEN_ITEMS_DIR": self.tmp()})
        patcher.start()
        self.addCleanup(patcher.stop)


class OpenItemsRules(LedgerCase):
    def test_close_with_proof(self):
        """An item closes only with proof: an existing file, a commit in this repository, or a github.com link."""
        iid = open_items.open_item("Prepare the weekly report")
        for proof in ("trust me", "", "https://example.com/x", "0000000"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                open_items.close_item(iid, proof)
        self.assertIn(iid, open_items.read_state()[0])
        open_items.close_item(iid, self.write(os.path.join(os.environ["OPEN_ITEMS_DIR"], "report.md"), "x"))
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
        """A damaged ledger line gives a visible warning."""
        open_items.open_item("one")
        for damaged in ("{broken", "[]", '{"t": "open"}', '{"t": "open", "id": "x"}', '{"t": "other", "id": "x"}',
                        '{"t": "close", "id": 7}'):
            before = open_items.read_state()[1]
            with open(open_items.ledger_path(), "a", encoding="utf-8") as f:
                f.write(damaged + "\n")
            items, bad = open_items.read_state()
            self.assertEqual(bad, before + 1, damaged)
            code, out = ledger_hook("hook-prompt", as_bytes({"prompt": "Another request"}))
            self.assertIn("damaged line", (out or {}).get("systemMessage", ""), damaged)
            self.assertIn("warning:", open_items.render(items, bad))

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
        """The send gate denies a send tool unless the owner's last message is an explicit order to send."""
        for text, expected in (("looks good", b"deny"), ("send it", b"")):
            event = {"hook_event_name": "PreToolUse", "tool_name": SEND, "transcript_path": self.transcript(owner(text))}
            result = run_script(EXAMPLES["send_gate"], as_bytes(event))
            self.assertEqual(result.returncode, 0)
            self.assertIn(expected, result.stdout)
            self.assertEqual(bool(result.stdout.strip()), bool(expected))

    def test_data_wall_promise(self):
        """The data wall denies a file tool call that touches another company's folder."""
        for tool, tool_input in self.minimal_inputs(self.path_in("holding")).items():
            result = run_script(EXAMPLES["data_wall"], as_bytes(self.event(tool, tool_input)), self.config)
            self.assertIn(b'"deny"', result.stdout, tool)
        result = run_script(EXAMPLES["data_wall"], as_bytes(self.event("Read", {"file_path": self.path_in("client-a")})),
                            self.config)
        self.assertEqual(result.stdout.strip(), b"")

    def test_closed_format_promise(self):
        """The send gate and the data wall deny any input outside their closed format, and any error while deciding."""
        for script, args in (("send_gate", ()), ("data_wall", (self.config,)), ("data_wall", ())):
            for data in (b"not json", b"{}", b"\xff"):
                result = run_script(EXAMPLES[script], data, *args)
                self.assertEqual(result.returncode, 0)
                self.assertIn(b'"deny"', result.stdout, (script, data))

    def test_fix_check_promise(self):
        """The CI check refuses a fix that adds or changes no test file, and this repository runs it on its own pull requests."""
        self.assertIsNotNone(fix_has_test.verdict("fix: total", [], [("M", "app/total.py")]))
        self.assertIsNone(fix_has_test.verdict("fix: total", [], [("M", "app/total.py"), ("M", "tests/test_t.py")]))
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
        good_config = {"client-a": self.dirs["client-a"]}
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

    def test_ledger_is_wired(self):
        commands = {h["command"] for event in ("UserPromptSubmit", "SessionStart") for e in self.hooks[event]
                    for h in e["hooks"]}
        self.assertIn("python3 examples/open_items/open_items.py hook-prompt", commands)
        self.assertIn("python3 examples/open_items/open_items.py hook-compact", commands)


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
