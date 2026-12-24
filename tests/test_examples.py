"""Tests for the showcase examples. Run: python3 -m unittest discover -s tests"""
import json
import os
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
