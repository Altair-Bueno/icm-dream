import contextlib
import io
import sys
import types
import unittest
from argparse import Namespace
from importlib import import_module
from unittest import mock

from support import SCRIPT, DreamCase, record

sys.path.insert(0, str(SCRIPT.parent))
dreamlib = import_module("dreamlib")
core = import_module("dreamlib.core")
patterns = import_module("dreamlib.patterns")
plan = import_module("dreamlib.plan")

SEED = (
    record("A", "t", "Uses Postgres"),
    record("B", "t", "Uses PostgreSQL 17"),
    record("C", "t", "Uses SQLite"),
    record("M", "t", "Medium note about the caching layer", "medium"),
    record("R", "t", "Note that keeps a raw excerpt", raw_excerpt="original log line"),
    record("S", "t", "Router password: hunter2hunter2"),
    record("D", "decisions-x", "Deploy with scripts/deploy.sh --dry-run before v2.4.1", "medium"),
    record("P", "preferences", "Prefers tabs", "critical"),
    record("H", "t", "Release steps\n## Heading\nTag the release after the changelog"),
    record("V", "t", "Revised note about the cache size", updated_at="2026-11-20T10:00:00Z"),
)


def forget(memory_id, **extra):
    return {"op": "forget", "id": memory_id, "reason": "x", **extra}


def rewrite(memory_id, content, absorb=(), **extra):
    return {"op": "rewrite", "id": memory_id, "content": content, "absorb": list(absorb), "reason": "x", **extra}


def edit(memory_id, *pairs):
    return {"op": "edit", "id": memory_id, "reason": "x",
            "replacements": [{"find": find, "replace": replace} for find, replace in pairs]}


class PlanTest(DreamCase):
    SEED = SEED

    def make_run(self, protect=(), withheld=(), since=None, focus=None):
        memories = {}
        for memory_id, memory in self.memories().items():
            entry = {name: memory.get(name) for name in core.STORED}
            entry["focus"] = focus is None or memory_id in focus
            memories[memory_id] = entry
        held = {}
        for memory_id in withheld:
            kind = patterns.secret_kind(memories[memory_id]["summary"]) or "secret"
            held[memory_id] = {"topic": memories[memory_id]["topic"], "kind": kind}
            memories[memory_id]["summary"] = ""
            memories[memory_id]["withheld"] = kind
        return core.Run(dir=self.work, database=str(self.db), exported_at="2026-12-01T00:00:00Z", since=since,
                        review=False, protect=set(protect), withheld=held, memories=memories, memoirs={})

    def validate(self, run, *actions, **options):
        return plan.validate(list(actions), run, str(self.db), **options)

    def statuses(self, validated):
        return {skip.n: skip.status for skip in validated.skipped}

    def ran(self, validated):
        return [action["_n"] for action in validated.run]

    def assert_plan_error(self, run, text, *actions):
        with self.assertRaises(core.DreamError) as caught:
            self.validate(run, *actions)
        self.assertIn(text, str(caught.exception))

    def test_load_actions_numbers_across_files(self):
        first = self.plan(forget("A"), name="one.json")
        second = self.plan(forget("B"), forget("C"), name="two.json", questions=["keep C?"])
        actions = plan.load_actions([first, second])
        self.assertEqual([action["_n"] for action in actions], [1, 2, 3])
        self.assertEqual(plan.load_questions([first, second]), ["keep C?"])
        with self.assertRaises(core.DreamError):
            plan.load_actions([self.write_json("bad.json", {"steps": []})])

    def test_structural_problems_abort_the_whole_plan(self):
        run = self.make_run()
        self.assert_plan_error(run, "more than once", forget("C"), forget("C"))
        self.assert_plan_error(run, "more than once", rewrite("A", "Uses PostgreSQL everywhere", ["A"]))
        self.assert_plan_error(run, "never read", forget("Z"))
        self.assert_plan_error(run, "unknown op", {"op": "drop", "id": "C", "reason": "x"})
        self.assert_plan_error(run, "unexpected fields", rewrite("A", "Uses PostgreSQL everywhere", covered_by="m/c"))
        self.assert_plan_error(run, "importance must be one of", rewrite("A", "Uses PostgreSQL everywhere",
                                                                          importance="urgent"))
        self.assert_plan_error(run, "shorter than 20", rewrite("A", "Uses Postgres 17"))
        validated = self.validate(run, forget("C", covered_by="m/db"))
        self.assertEqual(self.ran(validated), [1])

    def test_edit_find_must_match_exactly_once(self):
        run = self.make_run()
        self.assert_plan_error(run, "2 times instead of once", edit("C", ("s", "z")))
        self.assert_plan_error(run, "0 times instead of once", edit("C", ("MySQL", "z")))
        self.assert_plan_error(run, "nothing would be left", edit("C", ("Uses SQLite", "")))
        self.assert_plan_error(run, "exactly 'find' and 'replace'",
                               {"op": "edit", "id": "C", "reason": "x", "replacements": [{"find": "SQLite"}]})
        validated = self.validate(run, edit("B", ("17", "18")))
        self.assertEqual(plan.planned_edit_text(validated.run[0], run), "Uses PostgreSQL 18")

    def test_protected_note_is_held(self):
        validated = self.validate(self.make_run(protect={"C"}), forget("C"), forget("M"))
        self.assertEqual(self.statuses(validated), {1: "HELD"})
        self.assertEqual(self.ran(validated), [2])

    def test_withheld_note_is_held_and_never_inspected(self):
        run = self.make_run(withheld={"S"})
        validated = self.validate(run, edit("S", ("not in the stub", "x")), forget("A"))
        self.assertEqual(self.statuses(validated), {1: "HELD"})
        self.assertIn("withheld", validated.skipped[0].detail)
        validated = self.validate(run, rewrite("C", "Uses SQLite for tests only", ["S"]))
        self.assertEqual(self.statuses(validated), {1: "HELD"})
        description = plan.describe(rewrite("C", "Uses SQLite for tests only", ["S"], _n=1), run)
        self.assertNotIn("hunter2", description)

    def test_raw_excerpt_is_never_forgotten(self):
        run = self.make_run()
        validated = self.validate(run, forget("R"), forget("C"))
        self.assertEqual(self.statuses(validated), {1: "RAW_EXCERPT"})
        validated = self.validate(run, rewrite("B", "Uses PostgreSQL 17 in production", ["R"]))
        self.assertEqual(self.statuses(validated), {1: "RAW_EXCERPT"})
        self.assertEqual(validated.skipped[0].ids, ["B", "R"])
        validated = self.validate(run, rewrite("R", "Note that keeps a raw excerpt about Postgres", ["A"]))
        self.assertEqual(self.ran(validated), [1])

    def test_secret_text_is_skipped(self):
        validated = self.validate(
            self.make_run(),
            rewrite("C", "Uses SQLite with api_key=abcd1234efgh5678"),
            edit("B", ("17", "17, password: s3cretvalue")),
            {"op": "promote", "memoir": "m", "concept": "db", "definition": "token: ghp_abcdefghijklmnop1234",
             "reason": "x"},
            forget("A"),
        )
        self.assertEqual(self.statuses(validated), {1: "SECRET", 2: "SECRET", 3: "SECRET"})
        self.assertEqual(self.ran(validated), [4])

    def test_survivor_importance_is_the_maximum(self):
        run = self.make_run()
        cases = [
            (rewrite("M", "Medium note about the caching layer, kept short"), "medium"),
            (rewrite("M", "Medium note about the caching layer and SQLite", ["C"]), "high"),
            (rewrite("M", "Medium note about the caching layer and SQLite", ["C"], importance="low"), "high"),
            (rewrite("M", "Medium note about the caching layer, now vital", importance="critical"), "critical"),
            (rewrite("A", "Uses Postgres and prefers tabs in config", ["P"]), "critical"),
            (edit("M", ("caching", "cache")), "medium"),
        ]
        for action, expected in cases:
            with self.subTest(action=action):
                self.assertEqual(plan.effective_importance(action, run), expected)
        validated = self.validate(run, rewrite("M", "Medium note about the caching layer and SQLite", ["C"],
                                               importance="low"))
        self.assertIn("importance low raised to high", "\n".join(validated.warnings))

    def test_token_loss_is_reported(self):
        original = SEED[6]["summary"]
        found = patterns.tokens(original)
        self.assertEqual(set(found), {"scripts/deploy.sh", "--dry-run", "v2.4.1"})
        self.assertEqual(patterns.missing_tokens(found, ""), found)
        self.assertEqual(patterns.missing_tokens(found, original), [])
        validated = self.validate(self.make_run(), rewrite("D", "Deploy with the deploy script before v2.4.1"))
        warnings = "\n".join(validated.warnings)
        self.assertIn("rewrite drops token scripts/deploy.sh", warnings)
        self.assertIn("rewrite drops token --dry-run", warnings)
        self.assertNotIn("v2.4.1", warnings)
        validated = self.validate(self.make_run(), rewrite("B", "Uses PostgreSQL 17 and deploys with a script", ["D"]))
        warnings = "\n".join(validated.warnings)
        self.assertIn("merge drops token v2.4.1", warnings)
        self.assertIn("merge spans topics decisions-x,t; B keeps topic t", warnings)
        validated = self.validate(self.make_run(), edit("D", ("--dry-run ", "")))
        self.assertEqual(validated.warnings, ["action 1: edit drops token --dry-run"])

    def test_drift_skips_the_whole_action_only(self):
        run = self.make_run()
        self.icm("update", "A", "--content", "Uses Postgres 16")
        self.icm("forget", "M")
        validated = self.validate(run, rewrite("B", "Uses PostgreSQL 17 everywhere", ["A"]), forget("M"), forget("C"))
        self.assertEqual(self.statuses(validated), {1: "DRIFT", 2: "DRIFT"})
        self.assertEqual(validated.skipped[0].ids, ["B", "A"])
        self.assertIn("A changed since it was read: summary", validated.skipped[0].detail)
        self.assertIn("deleted", validated.skipped[1].detail)
        self.assertEqual(self.ran(validated), [3])

    def test_critical_is_applied_and_reported_unless_held(self):
        run = self.make_run()
        validated = self.validate(run, forget("P"), forget("C"))
        self.assertEqual(self.ran(validated), [1, 2])
        self.assertEqual(validated.critical, ["P"])
        validated = self.validate(run, forget("P"), forget("C"), hold_critical=True)
        self.assertEqual(self.statuses(validated), {1: "HELD_CRITICAL"})
        self.assertEqual(validated.critical, [])

    def test_status_precedence(self):
        run = self.make_run(protect={"R"})
        self.icm("update", "R", "--content", "Note that keeps a raw excerpt, edited")
        validated = self.validate(run, forget("R"))
        self.assertEqual(validated.skipped[0].status, "DRIFT")
        self.assertIn("protected", validated.skipped[0].detail)
        self.assertIn("raw excerpt", validated.skipped[0].detail)

    def test_incremental_run_needs_a_focus_id(self):
        run = self.make_run(since="2026-11-15T00:00:00Z", focus={"M"})
        self.assert_plan_error(run, "touches no note changed since", forget("C"))
        promote = {"op": "promote", "memoir": "m", "concept": "db", "definition": "Uses PostgreSQL 17", "reason": "x"}
        validated = self.validate(run, rewrite("M", "Medium note about the caching layer and SQLite", ["C"]), promote)
        self.assertEqual(self.ran(validated), [1, 2])

    def test_after_view(self):
        run = self.make_run()
        validated = self.validate(run, rewrite("B", "Uses PostgreSQL 17 everywhere", ["A"]), edit("M", ("caching", "cache")),
                                  forget("C"), forget("R"))
        self.assertEqual(plan.after_view(run, validated), {
            "A": None, "B": "Uses PostgreSQL 17 everywhere", "M": "Medium note about the cache layer", "C": None})

    def test_check_prints_before_after_and_changes_nothing(self):
        before = self.memories()
        self.assertEqual(self.dream("read", "t", "--protect", "C").returncode, 0)
        path = self.plan(forget("C"), rewrite("B", "Uses PostgreSQL 17 in every service", ["A"], importance="low"),
                         questions=["Is SQLite still used?"])
        result = self.dream("check", path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[2] rewrite B", result.stdout)
        self.assertIn("- A (t, high): Uses Postgres", result.stdout)
        self.assertIn("importance: high", result.stdout)
        self.assertIn("[1] forget C: HELD", result.stdout)
        self.assertIn("raised to high", result.stdout)
        self.assertIn("1 rewritten, 0 edited, 0 promoted, 1 memories deleted, 1 actions skipped", result.stdout)
        self.assertIn("Is SQLite still used?", result.stdout)
        self.assertEqual(self.memories(), before)
        self.assertEqual(self.backups(), [])

    def test_check_rejects_structural_errors(self):
        self.dream("read", "t")
        self.assert_rejected(self.dream("check", self.plan(forget("C"), forget("C"))), "more than once")

    def test_check_reports_critical_and_holds_with_flag(self):
        self.dream("read", "preferences")
        path = self.plan(forget("P"))
        result = self.dream("check", path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Critical memories affected: P", result.stdout)
        result = self.dream("check", "--hold-critical", path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HELD_CRITICAL", result.stdout)
        self.assertIn("P", self.memories())

    def test_emit_after_shows_notes_as_they_will_be(self):
        self.assertEqual(self.dream("read", "t").returncode, 0)
        path = self.plan(rewrite("B", "Uses PostgreSQL 17 in every service", ["A"]), forget("C"),
                         edit("M", ("caching", "cache")))
        result = self.dream("check", "--emit-after", path)
        self.assertEqual(result.returncode, 0, result.stderr)
        before = (self.work / "memories-01.md").read_text()
        after = (self.work / "after-01.md").read_text()
        self.assertNotIn("## A\n", after)
        self.assertNotIn("## C\n", after)
        self.assertIn("Uses PostgreSQL 17 in every service", after)
        self.assertIn("Medium note about the cache layer", after)
        lines = after.splitlines()
        for memory_id in ("B", "M"):
            self.assertIn(" revised=", lines[lines.index(f"## {memory_id}") + 1])
        self.assertNotIn(" revised=", lines[lines.index("## R") + 1])
        for memory_id in ("R", "S"):
            block = before[before.index(f"## {memory_id}\n"):]
            block = block[:block.find("\n## ", 1) + 1 or None]
            self.assertIn(block, after)
        self.assertNotIn("hunter2", after)

    def test_emit_after_drops_a_whole_note_with_a_heading_inside(self):
        self.assertEqual(self.dream("read", "t").returncode, 0)
        result = self.dream("check", "--emit-after", self.plan(forget("H")))
        self.assertEqual(result.returncode, 0, result.stderr)
        after = (self.work / "after-01.md").read_text()
        self.assertNotIn("Tag the release", after)
        self.assertNotIn("## Heading", after)
        self.assertIn("## V\n", after)

    def test_revised_note_rewrite_warns(self):
        validated = self.validate(self.make_run(), rewrite("V", "Revised note about the cache size, now 2 GB"),
                                  rewrite("C", "Uses SQLite for local tests"))
        self.assertEqual(len([w for w in validated.warnings if "marked revised" in w]), 1)
        self.assertIn("action 1: V is marked revised (2026-11-20)", validated.warnings[0])

    def test_not_secret_note_may_keep_its_pattern(self):
        run = self.make_run()
        run.not_secret = {"S"}
        validated = self.validate(run, rewrite("S", "Router password: hunter2hunter2 (lab router only)"))
        self.assertEqual(self.ran(validated), [1])

    def test_check_holds_a_withheld_note_read_from_the_store(self):
        self.assertEqual(self.dream("read", "t").returncode, 0)
        self.assertIn("S", self.state()["withheld"])
        result = self.dream("check", self.plan(forget("S"), rewrite("C", "Uses SQLite for local tests", ["A"])))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[1] forget S: HELD", result.stdout)
        self.assertNotIn("hunter2", result.stdout + result.stderr)

    def test_check_in_incremental_mode_needs_a_focus_id(self):
        self.icm("store", "-t", "t", "-c", "Uses DuckDB for analytics", "--no-embeddings")
        self.assertEqual(self.dream("read", "t", "--since", "2026-11-25T00:00:00Z").returncode, 0)
        new = next(memory_id for memory_id in self.memories() if memory_id not in self.seeded)
        rejected = self.dream("check", self.plan(forget("C")))
        self.assertEqual(rejected.returncode, 1, rejected.stdout)
        self.assertIn("touches no note changed since", rejected.stderr)
        result = self.dream("check", self.plan(rewrite(new, "Uses DuckDB for analytics and SQLite for tests", ["C"])))
        self.assertEqual(result.returncode, 0, result.stderr)

    def write_state(self):
        run = self.make_run()
        run.save()
        return run

    def check_args(self, **extra):
        values = {"dir": str(self.work), "plans": [], "memoir": [], "feedback": [], "emit_after": False,
                  "hold_critical": False}
        values.update(extra)
        return Namespace(**values)

    def test_memoir_and_feedback_errors_fail_check(self):
        self.write_state()
        memoir = types.SimpleNamespace(check_specs=lambda specs, run, db: {
            "errors": [f"{specs[0]['memoir']}: two overviews"], "warnings": [], "stats": {}, "rebuild_required": []})
        feedback = types.SimpleNamespace(check_feedback=lambda doc, run, db: {
            "errors": [], "warnings": ["thin evidence"], "already_recorded": [], "stats": {}})
        spec = self.write_json("memoir-1.json", {"memoir": "m"})
        notes = self.write_json("feedback-1.json", {"records": []})
        output = io.StringIO()
        with mock.patch.dict(sys.modules, {"dreamlib.memoir": memoir, "dreamlib.feedback": feedback}), \
                mock.patch.object(dreamlib, "memoir", memoir, create=True), \
                mock.patch.object(dreamlib, "feedback", feedback, create=True), \
                contextlib.redirect_stdout(output):
            with self.assertRaises(core.DreamError):
                plan.check(self.check_args(memoir=[spec], feedback=[notes]))
            plan.check(self.check_args(feedback=[notes]))
        self.assertIn("m: two overviews", output.getvalue())
        self.assertIn("thin evidence", output.getvalue())

    def test_missing_memoir_module_is_tolerated(self):
        self.write_state()
        spec = self.write_json("memoir-1.json", {"memoir": "m"})
        saved = {name: getattr(dreamlib, name) for name in ("memoir", "feedback") if hasattr(dreamlib, name)}
        errors = io.StringIO()
        try:
            for name in saved:
                delattr(dreamlib, name)
            with mock.patch.dict(sys.modules, {"dreamlib.memoir": None, "dreamlib.feedback": None}), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                plan.check(self.check_args(memoir=[spec], feedback=[spec]))
        finally:
            for name, module in saved.items():
                setattr(dreamlib, name, module)
        self.assertIn("memoir checks unavailable", errors.getvalue())

    def test_check_needs_something_to_check(self):
        self.write_state()
        with self.assertRaises(core.DreamError):
            plan.check(self.check_args())


if __name__ == "__main__":
    unittest.main()
