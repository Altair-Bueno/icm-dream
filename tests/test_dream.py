import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "skills/icm-dream/scripts/dream.py"


def record(memory_id, topic, summary, importance="high"):
    stamp = "2026-11-01T10:00:00Z"
    return {
        "type": "memory", "id": memory_id, "created_at": stamp, "updated_at": stamp,
        "last_accessed": stamp, "access_count": 0, "weight": 0.5, "topic": topic,
        "summary": summary, "raw_excerpt": None, "keywords": [], "importance": importance,
        "source": {"type": "manual"}, "related_ids": [], "scope": "user",
    }


class DreamTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.env = {**os.environ, "ICM_DB": str(self.dir / "icm.db")}
        seed = self.dir / "seed.jsonl"
        rows = [
            {"type": "header", "icm_export_version": 1, "exported_at": "2026-12-01T00:00:00Z",
             "db_path": "seed", "embedding_dims": 1024,
             "counts": {"memories": 4, "facts": 0, "feedback": 0}},
            record("A", "t", "Uses Postgres"),
            record("B", "t", "Uses PostgreSQL 17"),
            record("C", "t", "Uses SQLite"),
            record("P", "preferences", "Prefers tabs", "critical"),
        ]
        seed.write_text("\n".join(map(json.dumps, rows)) + "\n")
        self.icm("import", "--from-export", str(seed))
        self.assertEqual(set(self.memories()), {"A", "B", "C", "P"})

    def icm(self, *args):
        return subprocess.run(["icm", *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def memories(self):
        return {m["id"]: m for m in json.loads(self.icm("--read-only", "list", "-a", "-f", "json"))}

    def dream(self, command, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), command, "--dir", str(self.dir / "work"), *args],
            env=self.env, capture_output=True, text=True)

    def plan(self, *actions):
        path = self.dir / "plan.json"
        path.write_text(json.dumps({"actions": actions}))
        return str(path)

    def backups(self):
        return list(self.dir.glob("icm.db.pre-dream-*"))

    def assert_rejected(self, result, text):
        before = {"A", "B", "C", "P"}
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(text, result.stderr)
        self.assertEqual(set(self.memories()), before)
        self.assertEqual(self.backups(), [])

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

    def test_refuses_memory_changed_since_read(self):
        self.dream("read", "t")
        self.icm("update", "C", "--content", "Uses SQLite for tests")
        self.assert_rejected(self.dream("apply", self.plan({"op": "forget", "id": "C", "reason": "x"})), "changed")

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

    def test_critical_needs_flag(self):
        self.dream("read", "preferences")
        plan = self.plan({"op": "forget", "id": "P", "reason": "x"})
        self.assert_rejected(self.dream("apply", plan), "--allow-critical")
        self.assertEqual(self.dream("apply", "--allow-critical", plan).returncode, 0)
        self.assertNotIn("P", self.memories())


if __name__ == "__main__":
    unittest.main()
