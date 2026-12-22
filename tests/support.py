import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "skills/icm-dream/scripts/dream.py"
STAMP = "2026-11-01T10:00:00Z"


def record(memory_id, topic, summary, importance="high", created_at=STAMP, updated_at=None, raw_excerpt=None):
    return {
        "type": "memory", "id": memory_id, "created_at": created_at, "updated_at": updated_at or created_at,
        "last_accessed": updated_at or created_at, "access_count": 0, "weight": 0.5, "topic": topic,
        "summary": summary, "raw_excerpt": raw_excerpt, "keywords": [], "importance": importance,
        "source": {"type": "manual"}, "related_ids": [], "scope": "user",
    }


def header(count):
    return {"type": "header", "icm_export_version": 1, "exported_at": "2026-12-01T00:00:00Z",
            "db_path": "seed", "embedding_dims": 1024,
            "counts": {"memories": count, "facts": 0, "feedback": 0}}


DEFAULT_SEED = (
    record("A", "t", "Uses Postgres"),
    record("B", "t", "Uses PostgreSQL 17"),
    record("C", "t", "Uses SQLite"),
    record("P", "preferences", "Prefers tabs", "critical"),
)


class DreamCase(unittest.TestCase):
    SEED = DEFAULT_SEED

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name).resolve()
        self.db = self.dir / "icm.db"
        self.work = self.dir / "work"
        self.claude = self.dir / "claude"
        self.claude.mkdir()
        self.env = {**os.environ, "ICM_DB": str(self.db), "CLAUDE_CONFIG_DIR": str(self.claude)}
        self.seed(*self.SEED)
        self.seeded = {row["id"] for row in self.SEED}
        self.assertEqual(set(self.memories()), self.seeded)

    def seed(self, *rows):
        path = self.dir / "seed.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in (header(len(rows)), *rows)) + "\n")
        self.icm("import", "--from-export", str(path))

    def icm(self, *args):
        return subprocess.run(["icm", *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def memories(self):
        return {m["id"]: m for m in json.loads(self.icm("--read-only", "list", "-a", "-f", "json"))}

    def dream(self, command, *args, directory=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), command, "--dir", str(directory or self.work), *args],
            env=self.env, capture_output=True, text=True)

    def dream_raw(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=self.env, capture_output=True, text=True)

    def plan(self, *actions, name="plan.json", questions=None):
        body = {"actions": list(actions)}
        if questions is not None:
            body["questions"] = questions
        return self.write_json(name, body)

    def write_json(self, name, obj):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj))
        return str(path)

    def backups(self):
        return list(self.dir.glob("icm.db.pre-dream-*"))

    def assert_rejected(self, result, text):
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(text, result.stderr)
        self.assertEqual(set(self.memories()), self.seeded)
        self.assertEqual(self.backups(), [])

    def memoir_export(self, name):
        return json.loads(self.icm("--read-only", "memoir", "export", "-m", name))

    def export_rows(self):
        lines = self.icm("--read-only", "export").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def age(self, memory_id, iso, created_at=None):
        row = next(r for r in self.export_rows() if r.get("type") == "memory" and r["id"] == memory_id)
        row["updated_at"] = iso
        row["last_accessed"] = iso
        if created_at is not None:
            row["created_at"] = created_at
        self.icm("forget", memory_id)
        self.seed(row)
        return row

    def history_path(self):
        return self.db.parent / "icm-dream-state.json"

    def write_history(self, **fields):
        body = {"version": 1, **fields}
        self.history_path().write_text(json.dumps(body))
        return body

    def enable_memoir_search(self):
        (self.claude / "CLAUDE.md").write_text("Before answering run `icm memoir search-all \"keyword\"`.\n")

    def state(self):
        return json.loads((self.work / "state.json").read_text())
