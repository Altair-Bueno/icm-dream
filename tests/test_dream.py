import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import DreamCase, record

ORDERS_POOL = (
    "The orders service writes every order row to PostgreSQL through the shared pool in src/db/pool.rs, "
    "which caps connections with --max-conn so the batch importer cannot starve the API. Reads for the "
    "dashboard go through the same pool, and slow queries are logged once they pass two seconds. The pool "
    "is created once at start-up and handed to each handler through the app state, never opened per request."
)
CORRECTION = (
    "The assistant said the integration tests run with cargo nextest, but the user corrected it: "
    "they run with make integration, which also starts the database container first."
)
DEFINITION = "Orders live in PostgreSQL 17; one pool in src/db/pool.rs, capped by --max-conn, serves API and importer."


def full_dream_inputs(case):
    case.seed(record("D", "t", ORDERS_POOL), record("E", "t", CORRECTION))
    case.enable_memoir_search()
    read = case.dream("read", "t")
    case.assertEqual(read.returncode, 0, read.stderr)
    plan = case.plan({"op": "rewrite", "id": "B", "content": "Uses PostgreSQL 17 for the orders database",
                      "absorb": ["A"], "reason": "duplicate"})
    spec = case.write_json("memoir-orders.json", {
        "memoir": "orders-db", "description": "How the orders service stores its data",
        "sources": ["B", "D"],
        "concepts": [{"name": "overview", "definition": DEFINITION,
                      "labels": ["type:decision", "src:B", "src:D"], "covers": ["B", "D"], "links": []}],
    })
    notes = case.write_json("feedback-app.json", {"records": [{
        "topic": "feedback-app", "source_id": "E",
        "context": "running the integration tests of the orders service",
        "predicted": "they run with cargo nextest",
        "corrected": "they run with make integration",
        "reason": "make integration starts the database container first",
        "evidence_quote": "they run with make integration",
    }], "rejected": []})
    return plan, spec, notes


class DreamTest(DreamCase):
    def test_read_leaves_usage_untouched(self):
        before = self.memories()
        self.assertEqual(self.dream("read", "t").returncode, 0)
        self.assertEqual(self.memories(), before)

    def test_read_writes_files_and_show_prints_full_text(self):
        result = json.loads(self.dream("read", "t,t", "preferences").stdout)
        self.assertEqual([group["topics"] for group in result["groups"]], [{"t": 3}, {"preferences": 1}])
        texts = [Path(path).read_text() for group in result["groups"] for path in group["files"]]
        self.assertEqual(len(texts), 2)
        self.assertNotIn("Prefers tabs", texts[0])
        text = "".join(texts)
        for expected in ("Uses SQLite", "Prefers tabs"):
            self.assertEqual(text.count(expected), 1)
        shown = self.dream("show", "C").stdout
        self.assertIn("Uses SQLite", shown)
        self.assertNotIn("Postgres", shown)

    def test_without_topics_everything_is_grouped_by_project(self):
        for topic in ("context-app", "decisions-app", "context-tiny"):
            self.icm("store", "-t", topic, "-c", f"Unique fact about {topic}", "--no-embeddings")
        result = json.loads(self.dream("read", "--min-group", "2").stdout)
        groups = {group["name"]: set(group["topics"]) for group in result["groups"]}
        self.assertEqual(groups, {"app": {"context-app", "decisions-app"},
                                  "shared": {"context-tiny", "preferences", "t"}})

    def test_a_topic_belongs_to_one_group(self):
        self.assert_rejected(self.dream("read", "t", "preferences,t"), "more than one group")

    def test_plans_from_several_files_are_checked_together(self):
        self.dream("read", "t")
        paths = []
        for name in ("one", "two"):
            path = self.dir / f"{name}.json"
            path.write_text(json.dumps({"actions": [{"op": "forget", "id": "C", "reason": "x"}]}))
            paths.append(str(path))
        self.assert_rejected(self.dream("apply", *paths), "more than once")

    def test_edit_replaces_only_the_exact_text(self):
        self.dream("read", "t")
        for find in ("missing", "s"):
            plan = self.plan({"op": "edit", "id": "B", "reason": "x",
                              "replacements": [{"find": find, "replace": "y"}]})
            self.assert_rejected(self.dream("apply", plan), "instead of once")
        plan = self.plan({"op": "edit", "id": "B", "reason": "upgrade",
                          "replacements": [{"find": "17", "replace": "18"}]})
        self.assertEqual(self.dream("apply", plan).returncode, 0)
        self.assertEqual(self.memories()["B"]["summary"], "Uses PostgreSQL 18")

    def test_promote_cannot_delete_memories(self):
        self.dream("read", "t")
        plan = self.plan({"op": "promote", "memoir": "m", "concept": "db", "definition": "x",
                          "absorb": ["C"], "reason": "x"})
        self.assert_rejected(self.dream("apply", plan), "unexpected fields")

    def test_old_dream_backups_are_removed(self):
        old = [self.dir / f"icm.db.pre-dream-2026010{day}-000000-000000" for day in (1, 2, 3)]
        unrelated = [self.dir / "icm.db.pre-dream-keepme", self.dir / "other.db.pre-dream-20260101-000000-000000"]
        for path in old + unrelated:
            path.write_text("")
        self.dream("read", "t")
        plan = self.plan({"op": "forget", "id": "C", "reason": "x"})
        self.assertNotEqual(self.dream("apply", "--keep-backups", "0", plan).returncode, 0)
        self.assertIn("C", self.memories())
        self.assertEqual(self.dream("apply", "--keep-backups", "2", plan).returncode, 0)
        self.assertEqual([path.exists() for path in old], [False, False, True])
        self.assertTrue(all(path.exists() for path in unrelated))
        self.assertEqual(len(self.backups()), 3)

    def test_apply_merges_forgets_promotes_and_backs_up(self):
        self.dream("read", "t")
        plan = self.plan(
            {"op": "rewrite", "id": "B", "content": "- Uses PostgreSQL 17", "absorb": ["A"], "reason": "dup"},
            {"op": "forget", "id": "C", "reason": "superseded"},
            {"op": "promote", "memoir": "m", "concept": "db", "definition": "PostgreSQL 17", "reason": "lasting"},
        )
        checked = self.dream("check", plan)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(set(self.memories()), {"A", "B", "C", "P"})
        applied = self.dream("apply", plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(set(self.memories()), {"B", "P"})
        self.assertEqual(self.memories()["B"]["summary"], "- Uses PostgreSQL 17")
        self.assertIn("PostgreSQL 17", self.icm("memoir", "inspect", "--memoir", "m", "db"))
        self.assertEqual(len(self.backups()), 1)
        export = self.dir / "old.jsonl"
        self.icm("--db", str(self.backups()[0]), "export", "-o", str(export))
        self.icm("import", "--from-export", str(export))
        self.assertEqual(set(self.memories()), {"A", "B", "C", "P"})
        self.assertEqual(self.memories()["B"]["summary"], "- Uses PostgreSQL 17")

        again = self.plan({"op": "promote", "memoir": "m", "concept": "db",
                           "definition": "PostgreSQL 18", "reason": "upgrade"})
        self.assertEqual(self.dream("apply", again).returncode, 0)
        self.assertIn("PostgreSQL 18", self.icm("memoir", "inspect", "--memoir", "m", "db"))

    def test_drift_skips_only_that_action(self):
        self.dream("read", "t")
        self.icm("update", "C", "--content", "Uses SQLite for tests", "--no-embeddings")
        plan = self.plan({"op": "forget", "id": "C", "reason": "x"},
                         {"op": "edit", "id": "B", "reason": "upgrade",
                          "replacements": [{"find": "17", "replace": "18"}]})
        applied = self.dream("apply", plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        memories = self.memories()
        self.assertEqual(memories["C"]["summary"], "Uses SQLite for tests")
        self.assertEqual(memories["B"]["summary"], "Uses PostgreSQL 18")
        report = json.loads((self.work / "report.json").read_text())
        self.assertEqual([(skip["n"], skip["ids"], skip["status"]) for skip in report["skipped"]],
                         [(1, ["C"], "DRIFT")])
        self.assertEqual([entry["n"] for entry in report["applied"]], [2])
        self.assertIn("DRIFT", applied.stdout)

    def test_later_commands_keep_using_the_database_that_was_read(self):
        self.dream("read", "t")
        plan = self.plan({"op": "forget", "id": "C", "reason": "x"})
        original = self.env
        self.env = {**original, "ICM_DB": str(self.dir / "other.db")}
        applied = self.dream("apply", plan)
        self.env = original
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertNotIn("C", self.memories())
        self.assertFalse((self.dir / "other.db").exists())

    def test_refuses_unread_memory(self):
        self.dream("read", "t")
        self.assert_rejected(self.dream("apply", self.plan({"op": "forget", "id": "P", "reason": "x"})), "never read")

    def test_refuses_absorbing_the_survivor(self):
        self.dream("read", "t")
        plan = self.plan({"op": "rewrite", "id": "A", "content": "x", "absorb": ["A"], "reason": "x"})
        self.assert_rejected(self.dream("apply", plan), "more than once")

    def test_critical_is_applied_and_reported_unless_held(self):
        self.dream("read", "preferences")
        plan = self.plan({"op": "forget", "id": "P", "reason": "x"})
        held = self.dream("apply", "--hold-critical", plan)
        self.assertEqual(held.returncode, 0, held.stderr)
        self.assertIn("P", self.memories())
        report = json.loads((self.work / "report.json").read_text())
        self.assertEqual([skip["status"] for skip in report["skipped"]], ["HELD_CRITICAL"])
        self.assertEqual(report["applied"], [])
        applied = self.dream("apply", plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertNotIn("P", self.memories())
        report = json.loads((self.work / "report.json").read_text())
        self.assertEqual(report["critical"], ["P"])
        self.assertIn("Critical memories changed: P", applied.stdout)

    def test_full_dream(self):
        plan, spec, notes = full_dream_inputs(self)
        checked = self.dream("check", plan, "--memoir", spec, "--feedback", notes, "--emit-after")
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        applied = self.dream("apply", plan, "--memoir", spec, "--feedback", notes)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)

        self.assertEqual(set(self.memories()), {"C", "E", "P"})
        stored = self.memoir_export("orders-db")
        self.assertEqual([concept["definition"] for concept in stored["concepts"]], [DEFINITION])
        feedback = [row for row in self.export_rows() if row.get("type") == "feedback"]
        self.assertEqual(len(feedback), 1)
        self.assertIn("[source note E]", feedback[0]["context"])

        report = json.loads((self.work / "report.json").read_text())
        self.assertEqual(report["rehearsal"]["ok"], True)
        self.assertEqual(report["applied"], [{"n": 1, "op": "rewrite", "ids": ["B", "A"]}])
        self.assertEqual(sorted(entry["id"] for entry in report["covered"]), ["B", "D"])
        self.assertEqual(report["cover"], {"ran": True, "reason": ""})
        self.assertEqual([(m["name"], m["mode"]) for m in report["memoirs"]], [("orders-db", "created")])
        self.assertEqual(report["feedback"]["recorded"], 1)
        self.assertEqual({check["result"] for check in report["verify"]}, {"PASS", "INFO"})
        self.assertEqual(report["counts"]["forgotten"], 3)
        self.assertTrue(Path(report["backup"]).is_file())
        self.assertEqual(json.loads(self.history_path().read_text())["backup"], report["backup"])
        self.assertEqual(self.dream("verify").returncode, 0)

    def test_promote_and_memoir_spec_for_the_same_memoir(self):
        self.seed(record("D", "t", ORDERS_POOL))
        self.enable_memoir_search()
        self.assertEqual(self.dream("read", "t").returncode, 0)
        plan = self.plan({"op": "promote", "memoir": "orders-db", "concept": "retention",
                          "definition": "Order rows are kept for seven years.", "labels": "type:decision",
                          "reason": "settled decision"})
        spec = self.write_json("memoir-orders.json", {
            "memoir": "orders-db", "description": "How the orders service stores its data",
            "sources": ["B", "D"],
            "concepts": [{"name": "overview", "definition": DEFINITION,
                          "labels": ["type:decision", "src:B", "src:D"], "covers": ["B", "D"], "links": []}],
        })
        applied = self.dream("apply", plan, "--memoir", spec)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        names = {concept["name"] for concept in self.memoir_export("orders-db")["concepts"]}
        self.assertEqual(names, {"overview", "retention"})


if __name__ == "__main__":
    unittest.main()
