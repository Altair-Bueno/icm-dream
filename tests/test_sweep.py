import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import DreamCase, record

PORT_NOTE = "The gateway config lives in etc/gateway.toml and the service listens on v2.3.1"


class SweepTest(DreamCase):
    SEED = (
        record("N1", "t", PORT_NOTE),
        record("N2", "t", "Backups run nightly from tools/backup.sh"),
        record("N3", "t", "Office plants are watered on Fridays"),
    )

    def concept(self, name, definition, label):
        self.icm("memoir", "add-concept", "--memoir=infra", f"--name={name}", f"--definition={definition}",
                 f"--labels=type:component,src:{label}")

    def sweep(self, *actions):
        plan = self.plan(*actions, name="work/plan-t-1.json")
        accepted = self.dream("accept", plan)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        result = self.dream("sweep")
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        return found["concepts"], "".join(Path(path).read_text() for path in found["files"])

    def setUp(self):
        super().setUp()
        self.icm("memoir", "create", "--name=infra", "--description=How the office services run")
        self.concept("gateway", "The gateway reads etc/gateway.toml at start.", "OLD")
        self.concept("schedule", "Some things happen on a fixed day.", "N3")
        self.concept("backup", "Nightly backups come from tools/backup.sh.", "OLD2")
        self.assertEqual(self.dream("read", "t").returncode, 0)

    def test_finds_concepts_by_dropped_token_and_by_source(self):
        count, text = self.sweep(
            {"op": "edit", "id": "N1", "reason": "moved",
             "replacements": [{"find": "etc/gateway.toml", "replace": "conf/gw.toml"}]},
            {"op": "forget", "id": "N3", "reason": "wrong"})
        self.assertEqual(count, 2)
        self.assertIn("## infra / gateway", text)
        self.assertIn("was: etc/gateway.toml", text)
        self.assertIn("## infra / schedule", text)
        self.assertNotIn("/ backup", text)

    def test_no_accepted_plan_gives_no_files(self):
        result = self.dream("sweep")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"concepts": 0, "files": []})


if __name__ == "__main__":
    unittest.main()
