import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import DreamCase, record

QUESTION = {"question": "Is the SQLite note about the test database?", "ids": ["C"],
            "checked": ["the notes in topic t, which do not say"], "why_user": "nothing else records it"}


class ReportTest(DreamCase):
    def questions(self, *items, unverifiable=()):
        return self.write_json("questions-t.json", {"questions": list(items), "unverifiable": list(unverifiable)})

    def applied(self, *args, topics=("t", "preferences")):
        self.assertEqual(self.dream("read", *topics).returncode, 0)
        done = self.dream("apply", *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def merge(self):
        return self.plan(
            {"op": "rewrite", "id": "B", "content": "Uses PostgreSQL 17 for all data", "absorb": ["A"],
             "reason": "duplicate"},
            {"op": "edit", "id": "P", "replacements": [{"find": "tabs", "replace": "tabs, not spaces"}],
             "reason": "said on review"})

    def kept(self, suffix):
        return self.db.parent / f"icm-dream-last-report{suffix}"

    def test_report_tells_the_whole_story(self):
        self.seed(record("S", "t", "The password: hunter2secret opens the box"))
        out = self.applied(self.merge(), "--questions",
                           self.questions(QUESTION, unverifiable=[{"ids": ["C"], "why": "the wiki is offline"}]))
        self.assertTrue(out.startswith("Backup: "), out)
        for expected in ("- Merged or rewritten: 1", "- Edited: 1", "- Forgotten: 1", "> Prefers tabs\n",
                         "> Prefers tabs, not spaces", "`S` in `t`: password", "the wiki is offline",
                         "1. Is the SQLite note about the test database?", "Checked: the notes in topic t",
                         "Why you: nothing else records it", "icm import --from-export", "Keep the dream folder"):
            self.assertIn(expected, out)
        self.assertNotIn("hunter2", out)
        self.assertNotIn("## Skipped", out)
        text = (self.work / "report.md").read_text()
        self.assertTrue(out.endswith(text))
        self.assertEqual(self.dream("report").stdout, text)
        report = json.loads((self.work / "report.json").read_text())
        self.assertEqual(report["critical_changes"], [{
            "id": "P", "topic": "preferences", "before": "Prefers tabs", "after": "Prefers tabs, not spaces",
            "reason": "said on review"}])
        self.assertEqual(report["questions"], [QUESTION])

    def test_flagged_memories_are_listed_apart_and_untouched(self):
        self.assertEqual(self.dream("read", "t").returncode, 0)
        (self.work / "flagged.txt").write_text("C\n")
        done = self.dream("apply", self.plan(
            {"op": "forget", "id": "C", "reason": "old"}, {"op": "forget", "id": "A", "reason": "old"}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Flagged by a reviewer, please look at these:\n- `C` in `t`", done.stdout)
        self.assertIn("- HELD, protected or withheld: `C`", done.stdout)
        self.assertIn("C", self.memories())

    def test_finish_waits_for_open_questions(self):
        self.applied(self.merge(), "--questions", self.questions(QUESTION))
        refused = self.dream("finish")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("1 question is still open", refused.stderr)
        self.assertTrue((self.work / "state.json").exists())
        done = self.dream("finish", "--drop-questions")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.work.exists())
        self.assertIn(QUESTION["question"], self.kept(".md").read_text())

    def test_finish_keeps_a_private_report_and_foreign_files(self):
        self.applied(self.merge())
        (self.work / "notes.txt").write_text("mine")
        (self.work / "memoirs" / "keep.txt").write_text("mine")
        done = self.dream("finish")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(path.name for path in self.work.iterdir()), ["memoirs", "notes.txt"])
        self.assertIn("notes.txt", done.stdout)
        for suffix in (".md", ".json"):
            self.assertEqual(self.kept(suffix).stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.kept(".json").read_text())["counts"]["rewritten"], 1)

    def test_finish_needs_an_applied_dream(self):
        self.dream("read", "t")
        self.assertIn("no report.json", self.dream("finish").stderr)
        (self.work / "scratch").mkdir()
        (self.work / "scratch" / "copy.txt").write_text("a copied memory")
        dropped = self.dream("finish", "--abandon")
        self.assertEqual(dropped.returncode, 0, dropped.stderr)
        self.assertFalse(self.work.exists())
        self.applied(self.merge())
        self.assertIn("was applied", self.dream("finish", "--abandon").stderr)
        report = json.loads((self.work / "report.json").read_text())
        (self.work / "report.json").write_text(json.dumps({**report, "error": "stopped at action 1"}))
        self.assertIn("did not finish", self.dream("finish").stderr)
        self.assertIn("stopped at action 1", self.dream("report").stdout)
        self.assertTrue((self.work / "state.json").exists())

    def test_apply_uses_the_accepted_files(self):
        self.dream("read", "t", "preferences")
        plan = self.merge()
        accepted = self.dream("accept", plan, "--questions", self.questions(QUESTION))
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        done = self.dream("apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("A", self.memories())
        self.assertIn(QUESTION["question"], done.stdout)

    def test_a_dream_over_some_topics_leaves_the_others_for_the_next_one(self):
        self.assertEqual(self.dream("read", "t").returncode, 0)
        done = self.dream("apply", self.plan({"op": "forget", "id": "C", "reason": "superseded"}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIsNone(json.loads(self.history_path().read_text())["last_export_at"])
        after = json.loads(self.dream("read", directory=self.dir / "next").stdout)
        self.assertFalse(after["incremental"])

    def test_nothing_to_change_still_ends_the_dream(self):
        before = self.memories()
        self.assertEqual(self.dream("read", "--review").returncode, 0)
        done = self.dream("apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Nothing needed changing. 4 memories.", done.stdout)
        self.assertEqual((self.backups(), self.memories()), ([], before))
        self.assertEqual(json.loads(self.history_path().read_text())["last_export_at"], self.state()["exported_at"])
        self.assertEqual(self.dream("verify").returncode, 0)
        asked = self.dream("apply", "--questions", self.questions(QUESTION))
        self.assertIn(QUESTION["question"], asked.stdout)
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.dream("finish", "--drop-questions").returncode, 0)

    def test_two_specs_for_one_memoir(self):
        self.seed(record("L", "t", "The importer reads orders from the queue and writes them in batches. " * 12))
        self.dream("read", "t")

        def concept(name, links):
            return {"name": name, "definition": f"The {name} of the importer reads orders from the queue.",
                    "labels": ["type:component", "src:L"], "covers": [], "links": links}

        def spec(name, *concepts):
            return self.write_json(name, {"memoir": "importer", "description": "How the importer works",
                                          "sources": ["L"], "concepts": list(concepts)})

        part = [{"to": "overview", "relation": "part-of"}]
        self.assertEqual(self.dream("apply", "--memoir", spec("memoir-0.json", concept("overview", []))).returncode, 0)
        self.dream("read", "t", "--full")
        done = self.dream("apply", "--memoir", spec("memoir-1.json", concept("reader", part)),
                          "--memoir", spec("memoir-2.json", concept("writer", part)))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        expected = json.loads((self.work / "report.json").read_text())["expected"]["memoirs"]["importer"]
        self.assertEqual(sorted(expected["concepts"]), ["reader", "writer"])
        self.assertEqual(len(expected["links"]), 2)
        self.assertEqual(self.dream("verify").returncode, 0)


if __name__ == "__main__":
    unittest.main()
