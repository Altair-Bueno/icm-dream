import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/icm-dream/scripts"))

from support import DreamCase, record
from dreamlib import feedback
from dreamlib.core import STORED, DreamError, Run

NOTE = ("We assumed the cache flushes on every deploy, but it only flushes when the "
        "schema version changes; deploys kept stale entries for a week.")


def entry(**fields):
    body = {"topic": "feedback-shop", "context": "Debugging stale cache after deploy",
            "predicted": "cache flushes on every deploy",
            "corrected": "cache only flushes when the schema version changes",
            "reason": "the flush hook is tied to migrations", "source_id": "F1",
            "evidence_quote": "it only flushes when the schema version changes"}
    body.update(fields)
    return body


class FeedbackTest(DreamCase):
    SEED = (
        record("F1", "context-shop", NOTE),
        record("F2", "context-shop", "Plain fact about the shop with no correction in it at all."),
    )

    def setUp(self):
        super().setUp()
        previous = os.environ.get("ICM_DB")
        os.environ["ICM_DB"] = str(self.db)
        self.addCleanup(lambda: os.environ.__setitem__("ICM_DB", previous) if previous is not None
                        else os.environ.pop("ICM_DB", None))

    def run_state(self, **fields):
        memories = {m["id"]: {key: m.get(key) for key in STORED} for m in self.memories().values()}
        values = dict(dir=self.work, database=str(self.db), exported_at="", since=None, review=False,
                      protect=set(), withheld={}, memories=memories, memoirs={})
        values.update(fields)
        return Run(**values)

    def check(self, *records, run=None, rejected=()):
        doc = {"records": list(records), "rejected": list(rejected)}
        return feedback.check_feedback(doc, run or self.run_state(), str(self.db))

    def assert_error(self, result, text):
        self.assertTrue(any(text in error for error in result["errors"]), result["errors"])

    def feedback_rows(self):
        return [row for row in self.export_rows() if row.get("type") == "feedback"]

    def test_valid_record_passes(self):
        result = self.check(entry(), rejected=[{"source_id": "F2", "reason": "no correction"}])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["stats"], {"records": 1, "rejected": 1})

    def test_quote_must_be_verbatim(self):
        self.assert_error(self.check(entry(evidence_quote="it only flushes when the schema changes")),
                          "not verbatim")
        self.assert_error(self.check(entry(evidence_quote="It only flushes when the schema version changes")),
                          "not verbatim")
        self.assert_error(self.check(entry(evidence_quote="short")), "under 10 chars")

    def test_both_sides_must_be_in_the_note(self):
        self.assert_error(self.check(entry(predicted="nightly rebuilds wipe everything")),
                          "predicted side is not stated")
        weak = self.check(entry(corrected="cache flushes after migrations rotate keys"))
        self.assertEqual(weak["errors"], [])
        self.assertTrue(weak["warnings"])

    def test_topic_length_and_secret(self):
        self.assert_error(self.check(entry(topic="shop-feedback")), "feedback-<project>")
        self.assert_error(self.check(entry(topic="feedback-Shop")), "feedback-<project>")
        self.assert_error(self.check(entry(reason="x" * 301)), "reason must be 1 to 300")
        self.assert_error(self.check(entry(context="")), "context must be 1 to 300")
        self.assert_error(self.check(entry(reason="password=hunter2hunter")), "secret pattern")

    def test_source_rules(self):
        self.assert_error(self.check(entry(source_id="ZZ")), "never read")
        run = self.run_state(withheld={"F1": {"topic": "context-shop", "kind": "password"}})
        self.assert_error(self.check(entry(), run=run), "withheld")
        self.assert_error(self.check(entry(), entry()), "already used")
        self.assert_error(self.check(entry(), rejected=[{"source_id": "F1", "reason": "x"}]), "also listed")

    def test_apply_records_once(self):
        doc = {"records": [entry()]}
        with self.assertRaises(DreamError):
            feedback.apply_feedback({"records": [entry(topic="bad")]}, self.run_state(), str(self.db))
        self.assertEqual(self.feedback_rows(), [])
        first = feedback.apply_feedback(doc, self.run_state(), str(self.db))
        self.assertEqual((first["recorded"], first["skipped"]), (1, 0))
        rows = self.feedback_rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["context"].startswith("[source note F1] "))
        self.assertEqual(rows[0]["topic"], "feedback-shop")
        self.assertEqual(self.check(entry())["already_recorded"], ["F1"])
        second = feedback.apply_feedback(doc, self.run_state(), str(self.db))
        self.assertEqual((second["recorded"], second["skipped"]), (0, 1))
        self.assertEqual(len(self.feedback_rows()), 1)


if __name__ == "__main__":
    unittest.main()
