"""Public text check: generic rules only.

What this test checks, and nothing more:

1. No public file, in its text or in its path, puts a number next to the words agent, lock, command, commit or
   repository, in English or in Portuguese.
   A number is written in digits (37, 4,812, 61k, 74+) or in words, in English or in Portuguese
   (thirty-seven, trinta e sete, a dozen, uma duzia). "Next to" means at most three words apart, before or after.
   Each file is read whole, and a line break counts as a space, so a sentence split across lines is read as one.
2. The settings example has no "permissions" block.

Four things are allowed on purpose: a number that measures time ("six months of agents at work"), a year from 2000
to 2039 (2026),
a version ("Python 3.12", "version 2") and an instruction to the reader that opens a sentence ("run 2 commands").

Every number used in the samples below is invented.
"""
import json
import os
import re
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DIGITS = r"\d+(?:[.,]\d+)*(?:k|\+)?"  # 37, 4,812, 4.812, 1.5k, 74+
WORDS_EN = r"(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve" \
           r"|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen" \
           r"|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety" \
           r"|dozens?|hundreds?|thousands?)"
WORDS_PT = r"(?:dois|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez" \
           r"|onze|doze|treze|quatorze|catorze|quinze|dezesseis|dezessete|dezoito|dezenove" \
           r"|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|mil" \
           r"|d[uú]zias?|dezenas|centenas|milhares)"
VERSION = r"(?<!Python )(?<!version )(?<!vers\u00e3o )"  # "Python 3.12" is a version, not a count
YEAR = r"(?!20[0-3]\d(?![\d.,k+]))"  # a year from 2000 to 2039 is a date, not a count
L, R = r"(?<![^\W_])", r"(?![^\W_])"  # edges of a word, where "_" counts as a mark
NUMBER = rf"(?:{L}(?<!\.){VERSION}{YEAR}{DIGITS}{R}|{L}{WORDS_EN}{R}|{L}{WORDS_PT}{R})"

NOUN_EN = r"(?:agents?|locks?|commands?|commits?|repositor(?:y|ies)|repos?)"
NOUN_PT = r"(?:agentes?|travas?|comandos?|reposit[oó]rios?)"  # "commit" is the same word in both
NOUN = rf"{L}(?:{NOUN_EN}|{NOUN_PT}){R}"

# Between the number and the noun: spaces, quotes, table, list or markup marks, and at most three other words.
# A mark is never a letter and a letter is never a mark, so the match stays fast on any text.
SEP = r"[\s:|*=_,()\"'`/<>-]+"
WORD = r"[^\W_]+"
GAP = rf"(?:{SEP}{WORD}){{0,3}}?{SEP}"
TIME = r"(?:months?|years?|weeks?|days?|hours?|minutes?|meses|m[eê]s|anos?|semanas?|dias?|horas?|minutos?)"
NOT_TIME = rf"(?!{SEP}{TIME}\b)"

NUMBER_THEN_NOUN = re.compile(rf"(?P<n>{NUMBER}){NOT_TIME}{GAP}{NOUN}", re.I)
NOUN_THEN_NUMBER = re.compile(rf"{NOUN}{GAP}(?P<n>{NUMBER}){NOT_TIME}", re.I)
# "run 2 commands" at the start of a sentence, a list item, a quote or a code span
LOOK_BACK = 40  # letters read before the number
TO_THE_READER = re.compile(r"(?:^|[.:;!?`>*\"'(\[-]\s*)(?:run|type|rode|rodar|digite)\s+$", re.I)
NEXT_IS_ORDER = re.compile(rf"{GAP}(?:commands?|comandos?)\b", re.I)


def flat_name(rel):
    """A path read as words: separators turned into spaces."""
    return re.sub(r"[/\\._-]", " ", rel)


def findings(text):
    """Every number next to a counted word. A line break counts as a space (SEP includes it)."""
    flat = text
    found = []
    for pattern in (NUMBER_THEN_NOUN, NOUN_THEN_NUMBER):
        for m in pattern.finditer(flat):
            start = m.start("n")
            if TO_THE_READER.search(flat, max(0, start - LOOK_BACK), start) and NEXT_IS_ORDER.match(flat, m.end("n")):
                continue  # "run 2 commands": an instruction to the reader, not a count of the system
            found.append(m.group(0))
    return found


def public_files(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for name in files:
            yield os.path.join(base, name)  # every file, this one included: nothing is skipped


def scan(root):
    """(files read, findings) for every file under root: its path and its whole text."""
    files = list(public_files(root))
    hits = []
    for path in files:
        rel = os.path.relpath(path, root)
        for hit in findings(flat_name(rel)):
            hits.append(f"{rel}: in the file name: {hit!r}")
        # A file that cannot be read or decoded raises here and fails the test; it is never skipped.
        with open(path, encoding="utf-8") as f:
            for hit in findings(f.read()):
                hits.append(f"{rel}: {hit!r}")
    return files, hits


class PublicText(unittest.TestCase):
    def test_no_number_next_to_the_counted_words(self):
        files, hits = scan(ROOT)
        names = {os.path.relpath(p, ROOT) for p in files}
        # Reading nothing must never pass: the main public files, and this test itself, have to be among the ones read.
        for must in ("README.md", "LICENSE", os.path.join("examples", "settings.example.json"),
                     os.path.join("tests", "test_public_text.py")):
            self.assertIn(must, names, "the scan did not read " + must)
        self.assertEqual(hits, [], "\n" + "\n".join(hits))

    def test_settings_example_has_no_permissions_block(self):
        with open(os.path.join(ROOT, "examples", "settings.example.json"), encoding="utf-8") as f:
            settings = json.load(f)
        self.assertIn("hooks", settings)
        self.assertNotIn("permissions", settings)


class TheRuleItself(unittest.TestCase):
    """Samples with invented numbers. Each one is built from a template, so this file passes its own scan."""

    LONG_ROW = 400
    INVENTED_DIGITS = ["37", "4,812", "4.812", "37.000", "1.5k", "61k", "74+"]
    # one sample for every kind of number word, in both languages
    INVENTED_WORDS = ["two", "fourteen", "seventy", "thirty-seven", "a dozen", "hundreds of", "thousands of",
                      "duas", "dezenove", "quatorze", "setenta", "trinta e sete", "uma dúzia de", "cem", "mil",
                      "centenas de"]
    CAUGHT = [
        "{n} agents", "{n} helper agents", "{n} small locks", "{n} saved commands", "{n} commits",
        "{n} old repos", "{n} repository", "{n} repositories", "{n} agentes", "{n} travas", "{n} comandos", "{n} repositórios",
        "Agents: {n}", "| Agents | {n} |", "travas ({n})", "Box<br/>{n} agents", "{n}<br/>agents",
        "We run {n} commands a day",
        # the same text with a line break in the middle
        "{n} locks\nin the example", "{n} saved\ncommands", "{n}\ntravas no exemplo",
    ]
    ALLOWED = [
        "Chapter 4 of the very old agents",  # four words in between: farther than "next to"
        "This page shows two example hooks", "See the three rules below", "run 2 commands", "Python 3.12 checks",
        "six months of agents at work", "One repository per company", "The owner decides only four things",
        "It runs three companies in production today", "Copyright (c) 2026 JGM Tech",
        "Python 3.12 runs the agents", "version 2 of the agents", "versão 3 dos agentes", "seis meses de agentes",
        "rode 2 comandos", "In 2026 the agents", "commits since June 2026",
    ]

    # Written out by hand, not taken from the rule, so that dropping any word from the rule turns a test red.
    ALL_NUMBER_WORDS = (
        "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety dozen dozens hundred hundreds "
        "thousand thousands dois duas três tres quatro cinco seis sete oito nove dez onze doze treze quatorze catorze "
        "quinze dezesseis dezessete dezoito dezenove vinte trinta quarenta cinquenta sessenta setenta oitenta noventa "
        "cem cento mil dúzia duzia dúzias dezenas centenas milhares").split()
    ALL_TIME_WORDS = ("month months year years week weeks day days hour hours minute minutes "
                      "mês mes meses ano anos semana semanas dia dias hora horas minuto minutos").split()
    YEAR_LIKE = ["2000+", "2026k", "2048", "1999", "4812", "2,026"]
    ALL_READER_VERBS = ["run", "type", "rode", "rodar", "digite"]
    ALL_OPENERS = ["", ". ", ": ", "; ", "! ", "? ", "`", "> ", "* ", '"', "'", "(", "[", "- "]
    ALL_MARKS = [" ", ":", "|", "*", "=", "_", ",", "(", ")", '"', "'", "`", "/", "<", ">", "-", "\n"]

    def test_every_number_word_is_caught(self):
        for word in self.ALL_NUMBER_WORDS:
            for template in ("{w} agents", "{w} travas"):
                text = template.format(w=word)
                self.assertTrue(findings(text), "not caught: " + text)

    def test_every_time_word_is_allowed(self):
        for word in self.ALL_TIME_WORDS:
            for template in ("{a} {t} of agents", "{b} {t} de agentes", "{n} {t} of commits"):
                text = template.format(a="six", b="seis", n=self.INVENTED_DIGITS[0], t=word)
                self.assertEqual(findings(text), [], text)

    def test_every_reader_instruction_is_allowed_only_with_commands(self):
        n = self.INVENTED_DIGITS[0]
        for verb in self.ALL_READER_VERBS:
            for opener in self.ALL_OPENERS:
                for noun in ("commands", "comandos"):
                    for gap in (" ", "\n" + " " * 20):  # the verb and the number may sit on two lines
                        text = f"{opener}{verb}{gap}{n} {noun}"
                        self.assertEqual(findings(text), [], text)
                text = f"{opener}{verb.capitalize()} {n} agents."
                self.assertTrue(findings(text), "not caught: " + text)
            self.assertTrue(findings(f"We {verb} {n} commands a day"), verb)

    def test_every_mark_between_number_and_word(self):
        n = self.INVENTED_DIGITS[0]
        for mark in self.ALL_MARKS:
            for text in (f"{n}{mark}agents", f"agents{mark}{n}", f"{n} big{mark}agents"):
                self.assertTrue(findings(text), "not caught: " + repr(text))

    def test_up_to_three_words_in_between(self):
        self.assertTrue(findings(self.INVENTED_DIGITS[0] + " of the helper agents"))

    def test_a_count_in_the_years_range_is_still_a_count(self):
        for number in self.YEAR_LIKE:
            for template in ("{y} commits", "{y} agents"):
                text = template.format(y=number)
                self.assertTrue(findings(text), "not caught: " + text)

    def test_counts_are_caught_in_digits_and_in_words(self):
        for template in self.CAUGHT:
            for n in self.INVENTED_DIGITS + self.INVENTED_WORDS:
                text = template.format(n=n)
                self.assertTrue(findings(text), "not caught: " + repr(text))

    def test_what_is_fine_passes(self):
        for text in self.ALLOWED:
            self.assertEqual(findings(text), [], text)

    def test_the_scan_reads_file_names_and_whole_files(self):
        n = self.INVENTED_DIGITS[0]
        with tempfile.TemporaryDirectory() as root:
            for name, text in ((f"notes_{n}_agents.md", "nothing here"), ("agents-" + n + ".txt", ""),
                               ("README.md", f"Intro.\nWe have {n}\ntravas novas.\n")):
                with open(os.path.join(root, name), "w", encoding="utf-8") as f:
                    f.write(text)
            _, hits = scan(root)
        joined = "\n".join(hits)
        self.assertIn("notes_", joined)
        self.assertIn("agents-", joined)
        self.assertIn("README.md", joined)

    def test_a_long_row_of_marks_is_read_fast(self):
        row = self.LONG_ROW
        n = self.INVENTED_DIGITS[0]
        for text in ("agents " + "-" * row, n + " " + "-" * row, "Agents\n" + "=" * row, "_'-" * row + " agents"):
            start = time.monotonic()
            findings(text)
            self.assertLess(time.monotonic() - start, 1.0, text[:20])


if __name__ == "__main__":
    unittest.main()
