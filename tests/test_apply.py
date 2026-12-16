import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import DreamCase, record
from test_dream import full_dream_inputs

SHIM = """#!{python}
import os
import sys
rule = os.environ.get("SHIM_FAIL", "")
suffix, _, words = rule.partition(":")
if rule and os.environ.get("ICM_DB", "").endswith(suffix) and all(w in sys.argv[1:] for w in words.split()):
    sys.stderr.write("injected failure\\n")
    sys.exit(1)
os.execv({real!r}, [{real!r}] + sys.argv[1:])
"""
LONG_NOTE = (
    "Release builds are signed in CI by the sign-release job, which reads the key from the vault and "
    "uploads the artefacts to the internal registry before the tag is pushed. Nightly builds skip signing "
    "and are kept for one week. The job retries twice on a registry timeout and fails the pipeline after that."
)


class ApplyTest(DreamCase):
    def merge_plan(self):
        return self.plan(
            {"op": "rewrite", "id": "B", "content": "Uses PostgreSQL 17 for all data", "absorb": ["A"],
             "reason": "duplicate"},
            {"op": "forget", "id": "C", "reason": "superseded"},
        )

    def report(self):
        return json.loads((self.work / "report.json").read_text())

    def failing(self, rule):
        bin_dir = self.dir / "bin"
        bin_dir.mkdir(exist_ok=True)
        shim = bin_dir / "icm"
        shim.write_text(SHIM.format(python=sys.executable, real=shutil.which("icm")))
        shim.chmod(0o755)
        return {**self.env, "PATH": f"{bin_dir}:{self.env['PATH']}", "SHIM_FAIL": rule}

    def run_with(self, env, *args):
        original = self.env
        self.env = env
        try:
            return self.dream("apply", *args)
        finally:
            self.env = original

    def log_lines(self):
        return [json.loads(line) for line in (self.work / "apply-log.jsonl").read_text().splitlines()]

    def test_review_mode_needs_approval(self):
        self.dream("read", "t", "--review")
        plan = self.plan({"op": "forget", "id": "C", "reason": "superseded"})
        gated = self.dream("apply", plan)
        self.assertEqual(gated.returncode, 3, gated.stderr)
        self.assertIn("--approve", gated.stderr)
        self.assertEqual(set(self.memories()), self.seeded)
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.work / "report.json").exists())
        approved = self.dream("apply", "--approve", plan)
        self.assertEqual(approved.returncode, 0, approved.stderr)
        self.assertNotIn("C", self.memories())

    def test_rehearsal_failure_changes_nothing(self):
        self.dream("read", "t")
        before = self.memories()
        failed = self.run_with(self.failing("rehearsal.db:forget C"), self.merge_plan())
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertIn("rehearsal on a copy failed", failed.stderr)
        self.assertEqual(self.memories(), before)
        self.assertEqual(self.backups(), [])
        self.assertEqual(list(self.work.glob("rehearsal*")), [])
        self.assertFalse(self.history_path().exists())

    def test_backup_report_and_history(self):
        old = [self.dir / f"icm.db.pre-dream-2026010{day}-000000-000000" for day in (1, 2, 3, 4)]
        for path in old:
            path.write_text("")
        self.dream("read", "t", "preferences")
        applied = self.dream("apply", self.merge_plan())
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(set(self.memories()), {"B", "P"})
        self.assertEqual([path.exists() for path in old], [False, False, True, True])
        report = self.report()
        backup = Path(report["backup"])
        self.assertEqual(sorted(self.backups()), sorted(old[2:] + [backup]))
        self.assertEqual(len(json.loads(self.icm("--db", str(backup), "--read-only", "list", "-a", "-f", "json"))), 4)
        self.assertEqual(list(self.work.glob("rehearsal*")), [])
        self.assertEqual(set(report), {
            "backup", "rehearsal", "applied", "skipped", "memoirs", "covered", "cover_skipped", "cover",
            "feedback", "questions", "warnings", "critical", "withheld", "verify", "counts",
            "removed_backups", "history", "error", "expected", "critical_changes", "unverifiable", "writes",
            "writes_note"})
        self.assertEqual(report["rehearsal"], {"ran": True, "ok": True, "skipped": 0})
        self.assertEqual(report["applied"], [{"n": 1, "op": "rewrite", "ids": ["B", "A"]},
                                             {"n": 2, "op": "forget", "ids": ["C"]}])
        self.assertEqual(sorted(report["removed_backups"]), sorted(map(str, old[:2])))
        self.assertEqual({check["check"]: check["result"] for check in report["verify"]}, {
            "counts": "INFO", "forgotten_absent": "PASS", "updated_present": "PASS", "text_as_planned": "PASS",
            "topic_unchanged": "PASS", "importance_not_lowered": "PASS", "raw_excerpt_kept": "PASS",
            "protected_untouched": "PASS", "memoir_stored": "PASS"})
        self.assertEqual(report["counts"]["before"], 4)
        self.assertEqual(report["counts"]["after"], 2)
        self.assertEqual(report["counts"]["forgotten"], 2)
        self.assertIsNone(report["error"])
        history = json.loads(self.history_path().read_text())
        self.assertEqual(history["last_export_at"], self.state()["exported_at"])
        self.assertEqual(history["backup"], str(backup))
        self.assertEqual(history["applied"], {"B": self.memories()["B"]["updated_at"]})
        self.assertEqual([line["status"] for line in self.log_lines()], ["OK", "OK", "OK"])

        verified = self.dream("verify")
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        self.icm("update", "B", "--content", "Uses PostgreSQL 18 for all data", "--no-embeddings")
        tampered = self.dream("verify")
        self.assertEqual(tampered.returncode, 1)
        self.assertIn("check=text_as_planned result=FAIL bad=1 ids=B", tampered.stdout)

    def test_interrupted_apply_resumes(self):
        self.dream("read", "t")
        plan = self.merge_plan()
        failed = self.run_with(self.failing("/icm.db:forget A"), plan)
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertIn("stopped at action 1", failed.stderr)
        self.assertIn("backup is", failed.stderr)
        self.assertEqual(set(self.memories()), {"A", "B", "P", "C"})
        self.assertEqual(self.memories()["B"]["summary"], "Uses PostgreSQL 17 for all data")
        self.assertEqual([(line["step"] if "step" in line else None, line["status"]) for line in self.log_lines()],
                         [("update", "OK"), (None, "FAIL")])
        self.assertIn("stopped at action 1", self.report()["error"])
        self.assertFalse(self.history_path().exists())

        backups = self.backups()
        self.assertEqual(len(backups), 1)
        resumed = self.dream("apply", "--resume", plan)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(set(self.memories()), {"B", "P"})
        self.assertEqual(self.backups(), backups)
        report = self.report()
        self.assertEqual(report["backup"], str(backups[0]))
        self.assertEqual(report["skipped"], [])
        self.assertEqual(report["applied"], [{"n": 1, "op": "rewrite", "ids": ["B", "A"], "resumed": True},
                                             {"n": 2, "op": "forget", "ids": ["C"]}])
        steps = [line.get("step") for line in self.log_lines() if line["status"] == "OK"]
        self.assertEqual(steps, ["update", "forget:A", "forget:C"])
        self.assertTrue(self.history_path().exists())

    def test_resume_after_cover_forgot_the_merged_survivor(self):
        plan, spec, notes = full_dream_inputs(self)
        failed = self.run_with(self.failing("/icm.db:forget D"), plan, "--memoir", spec, "--feedback", notes)
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertEqual(set(self.memories()), {"C", "D", "E", "P"})
        resumed = self.dream("apply", "--resume", plan, "--memoir", spec, "--feedback", notes)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(set(self.memories()), {"C", "E", "P"})
        report = self.report()
        self.assertEqual(sorted(entry["id"] for entry in report["covered"]), ["B", "D"])
        self.assertEqual(report["cover_skipped"], [])
        self.assertEqual(report["feedback"]["recorded"], 1)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.dream("verify").returncode, 0)

    def test_resume_needs_the_log(self):
        self.dream("read", "t")
        plan = self.plan({"op": "forget", "id": "C", "reason": "superseded"})
        self.assert_rejected(self.dream("apply", "--resume", plan), "--resume needs the log")

    def test_cover_is_skipped_without_a_memoir_search_hook(self):
        self.seed(record("N1", "t", LONG_NOTE))
        self.dream("read", "t")
        spec = self.write_json("memoir-release.json", {
            "memoir": "release", "description": "How releases are signed and published",
            "sources": ["N1"],
            "concepts": [{"name": "overview", "definition": "CI job sign-release signs release builds; nightlies skip it.",
                          "labels": ["type:decision", "src:N1"], "covers": ["N1"], "links": []}],
        })
        applied = self.dream("apply", "--memoir", spec)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertIn("N1", self.memories())
        self.assertEqual(len(self.memoir_export("release")["concepts"]), 1)
        report = self.report()
        self.assertEqual(report["cover"]["ran"], False)
        self.assertIn("hook", report["cover"]["reason"])
        self.assertEqual([entry["id"] for entry in report["cover_skipped"]], ["N1"])
        self.assertEqual(report["covered"], [])


if __name__ == "__main__":
    unittest.main()
