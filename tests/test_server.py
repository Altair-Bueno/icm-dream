import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "skills/icm-dream/scripts"))

from support import DreamCase, record

from dreamlib import server

SHIM = """#!{python}
import os
import subprocess
import sys
import time
mode, _, after = os.environ.get("SERVE_MODE", "").partition(":")
if mode and "serve" in sys.argv[1:]:
    open(os.environ["SERVE_PIDS"], "a").write(str(os.getpid()) + "\\n")
    if mode == "refuse":
        sys.exit(1)
    if mode == "hang":
        time.sleep(600)
    real = subprocess.Popen([{real!r}] + sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    updates = 0
    for line in sys.stdin:
        call = "tools/call" in line
        updates += call
        broken = call and updates > int(after or 0)
        if broken and mode == "lost":
            break
        real.stdin.write(line)
        real.stdin.flush()
        if '"id"' not in line:
            continue
        reply = real.stdout.readline()
        if broken and mode == "landed":
            break
        if mode == "toolless":
            reply = reply.replace("icm_memory_update", "icm_memory_other")
        sys.stdout.write(reply)
        sys.stdout.flush()
    real.stdin.close()
    real.wait()
    sys.exit(0)
os.execv({real!r}, [{real!r}] + sys.argv[1:])
"""
IDS = [f"N{number}" for number in range(1, 7)]


def rows(db):
    connection = sqlite3.connect(db)
    connection.row_factory = sqlite3.Row
    try:
        return {row["id"]: dict(row) for row in connection.execute("select * from memories")}
    finally:
        connection.close()


class ServerTest(DreamCase):
    SEED = tuple(record(memory_id, "t", f"Note {memory_id} says the cache lives in memory", "medium")
                 for memory_id in IDS)

    def setUp(self):
        super().setUp()
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        shim = bin_dir / "icm"
        shim.write_text(SHIM.format(python=sys.executable, real=shutil.which("icm")))
        shim.chmod(0o755)
        self.pids = self.dir / "pids"
        self.env = {**self.env, "PATH": f"{bin_dir}:{self.env['PATH']}", "SERVE_PIDS": str(self.pids)}

    def edits(self, ids=IDS):
        return [{"op": "edit", "id": memory_id, "reason": "moved",
                 "replacements": [{"find": "in memory", "replace": "in Redis 7.2.1"}]} for memory_id in ids]

    def apply(self, mode="", actions=None):
        self.env["SERVE_MODE"] = mode
        self.assertEqual(self.dream("read", "t").returncode, 0)
        done = self.dream("apply", self.plan(*(actions or self.edits())))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for memory_id in IDS if actions is None else ():
            self.assertEqual(self.memories()[memory_id]["summary"], f"Note {memory_id} says the cache lives in Redis 7.2.1")
        return json.loads((self.work / "report.json").read_text())

    def vectors_match_the_text(self):
        have = {memory_id: row["embedding"] for memory_id, row in rows(self.db).items()}
        self.icm("embed", "--force")
        self.assertEqual({memory_id: row["embedding"] for memory_id, row in rows(self.db).items()}, have)

    def assert_reaped(self):
        for pid in self.pids.read_text().split():
            self.assertFalse(Path(f"/proc/{pid}").exists(), pid)

    def test_warm_server_writes_everything(self):
        report = self.apply()
        self.assertEqual((report["writes"], report["writes_note"]), ("server", ""))
        self.vectors_match_the_text()

    def test_small_plans_stay_on_the_cli(self):
        self.assertEqual(self.apply(actions=self.edits(IDS[:3]))["writes"], "cli")

    def test_falls_back_when_the_server_does_not_start(self):
        report = self.apply("refuse")
        self.assertEqual(report["writes"], "cli")
        self.assertIn("icm serve", report["writes_note"])
        self.vectors_match_the_text()

    def test_falls_back_when_the_tool_is_missing(self):
        report = self.apply("toolless")
        self.assertEqual(report["writes"], "cli")
        self.assertIn("icm_memory_update", report["writes_note"])
        self.assert_reaped()

    def test_write_lost_with_the_server_is_done_again(self):
        self.assertEqual(self.apply("lost:2")["writes"], "server, then cli")
        self.vectors_match_the_text()
        self.assert_reaped()

    def test_write_that_landed_before_the_server_died_is_kept(self):
        self.assertEqual(self.apply("landed:5")["writes"], "server")
        self.vectors_match_the_text()

    def test_interruption_after_server_writes_resumes(self):
        self.env["SERVE_MODE"] = ""
        self.assertEqual(self.dream("read", "t").returncode, 0)
        plan = self.plan(*self.edits(IDS[:5]), {"op": "forget", "id": "N6", "reason": "gone"})
        shim = self.dir / "bin/icm"
        working = shim.read_text()
        shim.write_text(working.replace("import time\n", "import time\nif 'forget' in sys.argv and "
                                        "os.environ['ICM_DB'].endswith('/icm.db'):\n    sys.exit(1)\n", 1))
        self.assertEqual(self.dream("apply", plan).returncode, 1)
        shim.write_text(working)
        stamps = {memory_id: self.memories()[memory_id]["updated_at"] for memory_id in IDS[:5]}
        resumed = self.dream("apply", "--resume", plan)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual({memory_id: row["updated_at"] for memory_id, row in self.memories().items()}, stamps)

    def test_same_rows_as_the_cli(self):
        before = rows(self.db)
        copy = self.dir / "copy.db"
        self.icm("backup", "-o", str(copy))
        with server.UpdateServer(str(self.db)) as warm:
            warm.update("N1", "-starts with a dash, ñ and\na second line")
            warm.update("N2", "Merged text", "critical", ["redis", "cache"])
            with self.assertRaises(server.ServerError):
                warm.update("NOPE", "nothing")
        self.assertIsNotNone(warm.process.returncode)
        env = {**self.env, "ICM_DB": str(copy)}
        for options in (["--content=-starts with a dash, ñ and\na second line", "N1"],
                        ["--content=Merged text", "--importance=critical", "--keywords=redis,cache", "N2"]):
            subprocess.run(["icm", "update", *options], env=env, check=True, capture_output=True)
        one, two = rows(self.db), rows(copy)
        self.assertEqual({memory_id: one[memory_id] for memory_id in IDS[2:]},
                         {memory_id: before[memory_id] for memory_id in IDS[2:]})
        for table in (one, two):
            for row in table.values():
                row.pop("updated_at")
        self.assertEqual(one, two)

    def test_a_hanging_server_times_out_and_is_reaped(self):
        self.env["SERVE_MODE"] = "hang"
        kept, wait = dict(os.environ), server.STOP_TIMEOUT
        os.environ.update(self.env)
        server.STOP_TIMEOUT = 0.2
        try:
            with self.assertRaises(server.ServerError):
                server.UpdateServer(str(self.db), start_timeout=1)
        finally:
            os.environ.clear()
            os.environ.update(kept)
            server.STOP_TIMEOUT = wait
        self.assert_reaped()


if __name__ == "__main__":
    unittest.main()
