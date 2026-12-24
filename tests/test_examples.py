"""Tests for the showcase examples. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("examples/hooks", "examples/ci", "examples/open_items"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import data_wall      # noqa: E402
import fix_has_test   # noqa: E402
import open_items     # noqa: E402
import send_gate      # noqa: E402


def transcript(*owner_messages):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for m in owner_messages:
        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": m}}) + "\n")
    f.close()
    return f.name


def raw_transcript(*lines):
    """A transcript written line by line, exactly as given (to test malformed lines)."""
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("".join(line + "\n" for line in lines))
    f.close()
    return f.name


def run_hook(script, stdin_text, env=None):
    """Run a hook example as Claude Code would: event on stdin, decision on stdout."""
    result = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "examples", "hooks", script)],
                            input=stdin_text, capture_output=True, text=True, timeout=30,
                            env=dict(os.environ, **(env or {})))
    return result


def is_denied(result):
    """True only for a clean exit with a deny decision on stdout."""
    if result.returncode != 0 or not result.stdout.strip():
        return False
    out = json.loads(result.stdout)["hookSpecificOutput"]
    return out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"


def is_allowed(result):
    return result.returncode == 0 and result.stdout.strip() == ""


class Notice(unittest.TestCase):
    EXAMPLES = ("examples/hooks/send_gate.py", "examples/hooks/data_wall.py", "examples/ci/fix_has_test.py",
                "examples/open_items/open_items.py")

    def test_every_example_opens_with_the_incomplete_notice(self):
        for path in self.EXAMPLES:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                head = f.read(600)
            self.assertIn("Incomplete on purpose. Do not rely on it to protect anything.", head, path)

    def test_no_example_promises_to_fail_closed(self):
        for path in self.EXAMPLES:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                text = " ".join(f.read().split()).lower()
            for promise in ("fail closed", "fails closed", "failing closed"):
                self.assertNotIn(promise, text, path)


class SendGate(unittest.TestCase):
    def test_non_send_tool_passes(self):
        self.assertIsNone(send_gate.decide("Read", "/nonexistent"))

    def test_send_needs_the_word_as_last_message(self):
        self.assertIsNone(send_gate.decide("mcp__mail__send_message", transcript("draft it", "send it")))
        self.assertIsNotNone(send_gate.decide("mcp__mail__send_message", transcript("send it", "wait, change the subject")))

    def test_question_or_future_is_not_the_word(self):
        for text in ("will you send it?", "send it tomorrow", "if ok, send"):
            self.assertIsNotNone(send_gate.decide("mcp__mail__reply", transcript(text)), text)

    def test_missing_transcript_is_denied(self):
        self.assertIsNotNone(send_gate.decide("mcp__mail__send_message", "/nonexistent/transcript.jsonl"))

    def test_undecodable_transcript_is_denied(self):
        f = tempfile.NamedTemporaryFile("wb", suffix=".jsonl", delete=False)
        f.write(b'{"type": "user", "message": {"role": "user", "content": "send it"}}\n\xff\xfe\x81\n')
        f.close()
        self.assertIsNotNone(send_gate.decide("mcp__mail__send_message", f.name))


class SendGateInDoubt(unittest.TestCase):
    SEND = "mcp__mail__send_message"
    WORD = json.dumps({"type": "user", "message": {"role": "user", "content": "send it"}})

    def test_malformed_transcript_line_is_denied(self):
        for bad in ("{not json", "[", '{"type": "user", "message": '):
            path = raw_transcript(self.WORD, bad)
            self.assertIsNotNone(send_gate.decide(self.SEND, path), bad)

    def test_transcript_entry_that_is_not_an_object_is_denied(self):
        for bad in ('["send it"]', '"send it"', "17",
                    '{"type": "user", "message": "send it"}',
                    '{"type": "user", "message": {"role": "user", "content": {"text": "send it"}}}'):
            path = raw_transcript(self.WORD, bad)
            self.assertIsNotNone(send_gate.decide(self.SEND, path), bad)

    def test_conversation_without_an_owner_message_is_denied(self):
        self.assertIsNotNone(send_gate.decide(self.SEND, raw_transcript()))

    def test_valid_word_still_allows(self):
        self.assertIsNone(send_gate.decide(self.SEND, raw_transcript(self.WORD)))

    def test_malformed_hook_input_is_denied(self):
        for stdin_text in ("", "not json", "[]", '"text"', "17", '{"tool_name": 5}',
                           '{"tool_name": ["mcp__mail__send_message"]}', '{"tool_name": "Read", "transcript_path": 5}'):
            self.assertTrue(is_denied(run_hook("send_gate.py", stdin_text)), repr(stdin_text))

    def test_hook_allows_a_tool_that_is_not_a_send(self):
        self.assertTrue(is_allowed(run_hook("send_gate.py", json.dumps({"tool_name": "Read", "transcript_path": ""}))))

    def test_hook_allows_a_send_after_the_word(self):
        event = {"tool_name": self.SEND, "transcript_path": raw_transcript(self.WORD)}
        self.assertTrue(is_allowed(run_hook("send_gate.py", json.dumps(event))))


class DataWallInDoubt(unittest.TestCase):
    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp())
        self.home = os.path.join(self.base, "holding")
        os.makedirs(self.home)
        self.config = os.path.join(self.base, "companies.json")
        self.write_config(json.dumps({"holding": self.home}))

    def write_config(self, text):
        with open(self.config, "w", encoding="utf-8") as f:
            f.write(text)

    def run_wall(self, event, config=None):
        stdin_text = event if isinstance(event, str) else json.dumps(event)
        return run_hook("data_wall.py", stdin_text, {"DATA_WALL_CONFIG": config or self.config})

    def own_event(self):
        return {"cwd": self.home, "tool_input": {"file_path": os.path.join(self.home, "notes.md")}}

    def test_valid_config_allows_own_folder(self):
        self.assertTrue(is_allowed(self.run_wall(self.own_event())))

    def test_missing_config_is_denied(self):
        self.assertTrue(is_denied(self.run_wall(self.own_event(), os.path.join(self.base, "missing.json"))))

    def test_broken_config_is_denied(self):
        for text in ("", "{not json", '{"holding": ', "\xff"):
            self.write_config(text)
            self.assertTrue(is_denied(self.run_wall(self.own_event())), repr(text))

    def test_config_of_the_wrong_shape_is_denied(self):
        for config in ([self.home], "holding", 17, {}, {"holding": 17}, {"holding": ""}, {"holding": [self.home]},
                       {"": self.home}):
            self.write_config(json.dumps(config))
            self.assertTrue(is_denied(self.run_wall(self.own_event())), repr(config))

    def test_unreadable_config_bytes_are_denied(self):
        with open(self.config, "wb") as f:
            f.write(b'{"holding": "\xff"}')
        self.assertTrue(is_denied(self.run_wall(self.own_event())))

    def test_malformed_hook_input_is_denied(self):
        for event in ("", "not json", "[]", '"text"', {"cwd": 17, "tool_input": {}},
                      {"cwd": self.home, "tool_input": "cat notes.md"}, {"cwd": self.home, "tool_input": ["x"]},
                      {"cwd": self.home, "tool_input": {"file_path": 17}},
                      {"cwd": self.home, "tool_input": {"command": ["cat", "/x"]}}):
            self.assertTrue(is_denied(self.run_wall(event)), repr(event))


class DataWall(unittest.TestCase):
    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp())
        self.companies = {n: os.path.join(self.base, n) for n in ("holding", "client-a")}
        for p in self.companies.values():
            os.makedirs(p)

    def test_same_company_passes(self):
        cwd = self.companies["client-a"]
        self.assertIsNone(data_wall.decide(cwd, {"file_path": os.path.join(cwd, "notes.md")}, self.companies))

    def test_other_company_is_blocked(self):
        cwd = self.companies["client-a"]
        other = os.path.join(self.companies["holding"], "plan.md")
        self.assertIsNotNone(data_wall.decide(cwd, {"file_path": other}, self.companies))
        self.assertIsNotNone(data_wall.decide(cwd, {"command": f"cat {other}"}, self.companies))

    def test_relative_escape_is_blocked(self):
        cwd = self.companies["client-a"]
        self.assertIsNotNone(data_wall.decide(cwd, {"command": "cat ../holding/plan.md"}, self.companies))


def _normalized(text):
    return " ".join(text.split())


class ReadmePromises(unittest.TestCase):
    """Each sentence below is in the README word for word, and the check next to it shows the example does it."""

    def check_fix_rule(self):
        self.assertIsNotNone(fix_has_test.verdict("fix: total", [], [("M", "app/total.py")]))
        self.assertIsNotNone(fix_has_test.verdict("feat: x", ["fix the total"], [("M", "app/total.py")]))
        self.assertIsNone(fix_has_test.verdict("fix: total", [], [("M", "app/total.py"), ("M", "tests/test_t.py")]))
        self.assertIsNone(fix_has_test.verdict("fix typo", [], [("M", "docs/guide.md")]))

    def check_send_gate(self):
        send = "mcp__mail__send_message"
        self.assertIsNotNone(send_gate.decide(send, transcript("looks good")))
        self.assertIsNone(send_gate.decide(send, transcript("send it")))
        self.assertIsNone(send_gate.decide("Read", transcript("looks good")))
        self.assertTrue(is_denied(run_hook("send_gate.py", "not json")))
        self.assertIsNotNone(send_gate.decide(send, raw_transcript("{not json")))

    def check_hooks_refuse_in_doubt(self):
        self.assertTrue(is_denied(run_hook("send_gate.py", "not json")))
        self.assertTrue(is_denied(run_hook("data_wall.py", "not json")))
        self.assertTrue(is_denied(run_hook("data_wall.py", json.dumps({"cwd": "/", "tool_input": {}}),
                                           {"DATA_WALL_CONFIG": "/nonexistent/companies.json"})))

    def check_ledger_never_blocks(self):
        result = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "examples", "open_items", "open_items.py"),
                                 "hook-prompt"], input="not json", capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, OPEN_ITEMS_DIR=tempfile.mkdtemp()))
        self.assertEqual(result.returncode, 0)
        self.assertIn("open-items ledger failed", json.loads(result.stdout)["systemMessage"])

    PROMISES = {
        "A change whose title or commit message says it is a fix, and that adds or changes no test file, is refused "
        "by a CI check. A change to plain documentation only is exempt.": "check_fix_rule",
        "A pre-tool hook that refuses a tool on its list of send tools unless the owner's last message is an explicit "
        "order to send. A hook input or a conversation it cannot read is refused.": "check_send_gate",
        "**A lock that cannot decide refuses.** The send gate and data wall examples refuse the call when they cannot "
        "read the hook input, the conversation or their configuration.": "check_hooks_refuse_in_doubt",
        "The open-items ledger never blocks work: when it fails, it says so in a visible message.":
            "check_ledger_never_blocks",
    }
    WITHDRAWN = ("fail closed", "fail open", "cannot merge unless", "checked in ci, not left to memory",
                 "blocks any \"send\" tool")

    def setUp(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.readme = _normalized(f.read())

    def test_every_promise_is_in_the_readme_and_holds(self):
        for sentence, check in self.PROMISES.items():
            with self.subTest(sentence=sentence[:40]):
                self.assertIn(_normalized(sentence), self.readme)
                getattr(self, check)()

    def test_withdrawn_wording_is_gone(self):
        for words in self.WITHDRAWN:
            self.assertNotIn(words, self.readme.lower())


class FixHasTest(unittest.TestCase):
    def test_fix_without_test_is_refused(self):
        self.assertIsNotNone(fix_has_test.verdict("fix: wrong total", [], [("M", "app/total.py")]))

    def test_fix_with_test_passes(self):
        self.assertIsNone(fix_has_test.verdict("fix(app): wrong total", [], [("M", "app/total.py"), ("A", "tests/test_total.py")]))

    def test_deleted_test_does_not_count(self):
        self.assertIsNotNone(fix_has_test.verdict("hotfix", [], [("M", "a.py"), ("D", "tests/test_a.py")]))

    def test_not_a_fix_passes(self):
        self.assertIsNone(fix_has_test.verdict("feat: new screen", ["add fixture loader", "prefixed names"], [("A", "a.py")]))

    def test_plain_docs_pass_but_agent_docs_do_not(self):
        self.assertIsNone(fix_has_test.verdict("fix typo", [], [("M", "docs/guide.md")]))
        self.assertIsNotNone(fix_has_test.verdict("fix typo", [], [("M", "agents/reviewer.md")]))

    def test_revert_is_not_a_fix(self):
        self.assertIsNone(fix_has_test.verdict('Revert "fix: total"', [], [("M", "a.py")]))


class OpenItems(unittest.TestCase):
    def setUp(self):
        os.environ["OPEN_ITEMS_DIR"] = tempfile.mkdtemp()

    def test_open_survives_and_closes_only_with_proof(self):
        iid = open_items.open_item("Prepare the weekly report")
        items, bad = open_items.read_state()
        self.assertIn(iid, items)
        self.assertEqual(bad, 0)
        with self.assertRaises(SystemExit):
            open_items.close_item(iid, "trust me")
        proof = os.path.join(os.environ["OPEN_ITEMS_DIR"], "report.md")
        open(proof, "w").close()
        open_items.close_item(iid, proof)
        self.assertNotIn(iid, open_items.read_state()[0])

    def test_short_reply_does_not_open(self):
        open_items.hook_prompt({"prompt": "ok"})
        self.assertEqual(open_items.read_state()[0], {})

    def test_compaction_reinjects_everything_that_fits(self):
        open_items.open_item("first")
        open_items.open_item("second")
        text = open_items.render(*open_items.read_state())
        self.assertIn("first", text)
        self.assertIn("second", text)

    def test_unreadable_line_is_counted_not_hidden(self):
        open_items.open_item("one")
        with open(open_items.ledger_path(), "a") as f:
            f.write("{broken\n")
        self.assertEqual(open_items.read_state()[1], 1)


if __name__ == "__main__":
    unittest.main()
