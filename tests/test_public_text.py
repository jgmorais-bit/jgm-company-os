"""The public text never carries internal numbers nor the list of what the locks block.

Why: this repository is public. Counting agents, locks or the commands the locks refuse, or listing what the
production locks cover, hands a reader the outline of where the locks are and where they are not.

The patterns and samples are assembled from pieces on purpose, so this file itself does not contain the phrases it
forbids and a plain text search of the whole repository stays clean.
"""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SELF = os.path.realpath(os.path.abspath(__file__))

WORDS = ["two", "three", "four", "five", "six", "seven", "e" + "ight", "nine", "ten", "eleven", "twelve",
         "dozens?", "hundreds?", "thousands?", "dois", "tr[eê]s", "quatro", "cinco", "seis", "sete", "o" + "ito",
         "nove", "dez", "dezenas", "centenas", "milhares",
         r"\w+teen", r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:-\w+)?",
         "treze", "quatorze", "catorze", "quinze", r"dez[ea]\w+", "vinte", "trinta", "quarenta", "cinquenta",
         "sessenta", "setenta", "o" + "itenta", "noventa", "cem", "cento"]
NUMBER = r"(?:\d[\d,.]*|" + "|".join(WORDS) + ")"
COUNTED = r"(?:company\s+|shared\s+|method\s+|safety\s+|hard[- ]den[i]ed\s+|denied\s+)*" \
          r"(?:agents?|locks?|commands?|commits?|repositor(?:y|ies)|hooks?|rules?|checks?|guards?" \
          r"|agentes?|travas?|comandos?|reposit[oó]rios?|ganchos?|regras?)"

FORBIDDEN = {
    # Up to two words may sit between the number and the noun (a count with an adjective in between).
    "an internal count": re.compile(rf"\b{NUMBER}\s+(?:[\w-]+\s+){{0,2}}{COUNTED}\b", re.I),
    "agent counts in brackets": re.compile(r"\(\s*\d+\s*,\s*\d+\s*(?:,|and|e)\s*\d+\s*\)"),
    "agent count in the diagram": re.compile(r"<br/>\s*\d+\s+agents", re.I),
    "the denied-command list": re.compile(
        r"push\s+--?f|reset\s+--hard|-delete\b|auth\s+token|\.s[s]h\b|\*\*/\.env|force\s+pushes|mass\s+deletes"
        r"|\bden(?:ied|y)(?:\s+\w+)?\s*:|rm\s+-rf|curl\s+-X|\"deny\"\s*:\s*\[", re.I),
    "what the production locks cover": re.compile(
        r"production\s+(?:version|lock)\s+also\s+cover|same\s+rule\s+also\s+cover|browser\s+clicks"
        r"|outbound\s+HTTP\s+writes?|publish\s+lock|also\s+(?:covers?|guards?|blocks?|watches)"
        r"|connectors?\s*(?:\(|,|or\s+published|and\s+published)", re.I),
    "examples tied to the production code": re.compile(
        r"simplified\s+from\s+the\s+production|rewritten\s+from\s+it|reescritos?\s+a\s+partir\s+do\s+sistema", re.I),
}


def public_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for name in files:
            path = os.path.join(base, name)
            if os.path.realpath(path) == SELF:
                continue  # only this file is skipped, because it has to hold the patterns
            yield path  # every file, whatever its type: nothing is left out silently


class PublicText(unittest.TestCase):
    def test_no_internal_numbers_nor_lock_list(self):
        hits = []
        files = list(public_files())
        names = {os.path.relpath(p, ROOT) for p in files}
        # Reading nothing must never pass: the main public files have to be among the ones read.
        for must in ("README.md", "LICENSE", os.path.join("examples", "settings.example.json")):
            self.assertIn(must, names, "the scan did not read " + must)
        for path in files:
            # A file that cannot be read or decoded raises here and fails the test; it is never skipped.
            with open(path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    for what, pattern in FORBIDDEN.items():
                        m = pattern.search(line)
                        if m:
                            hits.append(f"{os.path.relpath(path, ROOT)}:{n}: {what}: {m.group(0)!r}")
        self.assertEqual(hits, [], "\n" + "\n".join(hits))

    def test_settings_example_wires_hooks_without_a_deny_list(self):
        with open(os.path.join(ROOT, "examples", "settings.example.json"), encoding="utf-8") as f:
            settings = json.load(f)
        self.assertIn("hooks", settings)
        self.assertNotIn("permissions", settings)

    def test_the_patterns_catch_what_they_should(self):
        count = FORBIDDEN["an internal count"]
        for n in range(2, 20000, 7):
            for noun in ("agents", "company agents", "safety locks", "hard-" + "denied " + "commands", "commits",
                         "repositories", "travas", "agentes"):
                line = f"{n:,} {noun}" if n > 999 else f"{n} {noun}"
                self.assertIsNotNone(count.search(line), line)
        self.assertIsNotNone(count.search("E" + "ight locks run before every tool call"))
        self.assertIsNotNone(FORBIDDEN["agent count in the diagram"].search("Holding<br/>" + str(4 * 4) + " agents"))
        self.assertIsNotNone(FORBIDDEN["agent counts in brackets"].search("(" + ", ".join(["1", "2"]) + " and 3)"))
        deny = FORBIDDEN["the denied-command list"]
        for line in ('"Bash(git push -' + '-force:*)"', "secrets, force" + " pushes, mass" + " deletes"):
            self.assertIsNotNone(deny.search(line), line)
        for line in ("Sixteen agents", "dezesseis agentes", str(4 * 4) + " specialised agents",
                     "11 hooks and 40 deny rules", "Ninety-five safety locks"):
            self.assertIsNotNone(count.search(line), line)
        self.assertIsNotNone(deny.search("Denied: rm -rf, curl -X POST"))
        self.assertIsNotNone(FORBIDDEN["examples tied to the production code"].search(
            "Simplified from the production lock"))
        cover = FORBIDDEN["what the production locks cover"]
        self.assertIsNotNone(cover.search("it also guards connectors and published pages"))
        self.assertIsNotNone(cover.search("another company's repository, accounts, connectors or published pages"))
        self.assertIsNotNone(cover.search("The production version also " + "covers calendar " + "invites"))
        for fine in ("Each company has its own agents", "The owner decides only four things",
                     "It runs three companies in production today", "Copyright (c) 2026 JGM Tech",
                     "One repository per company"):
            self.assertIsNone(count.search(fine), fine)


if __name__ == "__main__":
    unittest.main()
