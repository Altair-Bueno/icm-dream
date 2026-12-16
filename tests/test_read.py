import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SCRIPT, DreamCase, record

sys.path.insert(0, str(SCRIPT.parent))

from dreamlib import core, history, patterns


class ReadTest(DreamCase):
    def read(self, *args):
        result = self.dream("read", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def text(self, result):
        return "".join(Path(path).read_text() for group in result["groups"] for path in group["files"])

    def test_full_read_marks_everything_as_focus(self):
        result = self.read()
        self.assertFalse(result["incremental"])
        state = self.state()
        self.assertEqual(state["version"], 2)
        self.assertIsNone(state["since"])
        self.assertFalse(state["review"])
        self.assertEqual(set(state["memories"]), {"A", "B", "C", "P"})
        self.assertTrue(all(memory["focus"] for memory in state["memories"].values()))
        self.assertNotIn("focus=yes", self.text(result))
        self.assertEqual(core.load_run(self.work).focus_ids(), {"A", "B", "C", "P"})

    def test_history_makes_the_read_incremental(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z", applied={})
        self.seed(record("N", "t", "Uses Redis for caching", created_at="2026-11-20T00:00:00.123456789Z"))
        result = self.read()
        self.assertTrue(result["incremental"])
        self.assertEqual([group["topics"] for group in result["groups"]], [{"t": 4}])
        self.assertEqual(result["groups"][0]["focus"], 1)
        state = self.state()
        self.assertEqual(state["since"], "2026-11-15T00:00:00Z")
        self.assertNotIn("P", state["memories"])
        self.assertEqual(core.load_run(self.work).focus_ids(), {"N"})
        text = self.text(result)
        self.assertIn("## N\n", text)
        self.assertEqual(text.count("focus=yes"), 1)
        self.assertIn("Uses SQLite", text)

    def test_updated_note_is_focus(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z")
        self.age("P", "2026-11-20T00:00:00Z")
        result = self.read()
        self.assertEqual([group["topics"] for group in result["groups"]], [{"preferences": 1}])

    def test_own_rewrites_are_not_focus(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z", applied={"N": "2026-11-20T00:00:00Z"})
        self.seed(record("N", "t", "Uses Redis", created_at="2026-11-10T00:00:00Z",
                         updated_at="2026-11-20T00:00:00Z"))
        result = self.read()
        self.assertEqual(result["groups"], [])
        self.assertEqual(self.state()["memories"], {})

    def test_since_and_full_override_the_history(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z")
        result = self.read("--since", "2026-10-01")
        self.assertEqual(result["since"], "2026-10-01")
        self.assertEqual(result["focus"], 4)
        full = self.read("--full")
        self.assertFalse(full["incremental"])
        self.assertEqual(full["notes"], 4)
        self.assertIsNone(self.state()["since"])
        self.assertEqual(self.dream("read", "--since", "nonsense").returncode, 1)
        self.assertEqual(self.dream("read", "--since", "2026-01-01", "--full").returncode, 2)

    def test_explicit_topics_skip_topics_without_focus(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z")
        self.seed(record("N", "t", "Uses Redis", created_at="2026-11-20T00:00:00Z"))
        result = self.read("t", "preferences")
        self.assertEqual([group["topics"] for group in result["groups"]], [{"t": 4}])

    def test_secret_note_is_withheld_from_files_and_show(self):
        self.seed(record("S", "t", "Staging db password: hunter2secret", raw_excerpt="export PASSWORD=x"),
                  record("K", "t", "-----BEGIN RSA PRIVATE KEY----- abc"))
        result = self.read("t")
        self.assertEqual({(item["id"], item["kind"]) for item in result["withheld"]},
                         {("S", "password"), ("K", "private-key")})
        text = self.text(result)
        self.assertNotIn("hunter2secret", text)
        self.assertNotIn("PRIVATE KEY", text)
        self.assertIn("## S\n", text)
        self.assertIn("[withheld", text)
        raw = (self.work / "state.json").read_text()
        self.assertNotIn("hunter2secret", raw)
        self.assertNotIn("PASSWORD=x", raw)
        state = self.state()
        self.assertEqual(state["memories"]["S"]["summary"], "")
        self.assertEqual(state["withheld"]["S"], {"topic": "t", "kind": "password"})
        run = core.load_run(self.work)
        self.assertEqual(run.is_protected("S"), "withheld (password)")
        self.assertIsNone(run.is_protected("A"))
        shown = self.dream("show", "S")
        self.assertEqual(shown.returncode, 1)
        self.assertNotIn("hunter2secret", shown.stdout + shown.stderr)
        self.assertIn("withheld", shown.stderr)
        self.assertEqual(self.memories()["S"]["summary"], "Staging db password: hunter2secret")

    def test_not_secret_releases_a_note(self):
        self.seed(record("S", "t", "Default password: none, the kiosk opens without login"))
        self.assertEqual([item["id"] for item in self.read("t")["withheld"]], ["S"])
        result = self.read("t", "--not-secret", "S,X")
        self.assertEqual(result["withheld"], [])
        self.assertIn("Default password: none", self.text(result))
        self.assertIn("Default password: none", self.dream("show", "S").stdout)
        self.assertEqual(self.state()["not_secret"], ["S", "X"])
        self.assertIn("--not-secret X was not read", result["warnings"])

    def test_not_secret_ruling_lasts_while_the_kind_is_the_same(self):
        self.seed(record("S", "t", "Default password: none, the kiosk opens without login"))
        self.read("t", "--not-secret", "S")
        self.assertEqual(self.read("t")["withheld"], [])
        self.assertEqual(self.state()["not_secret"], ["S"])
        self.assertIn("not withheld", self.dream("flag", "S").stdout)
        self.icm("update", "S", "--content=-----BEGIN RSA PRIVATE KEY----- abc", "--no-embeddings")
        self.assertEqual([item["kind"] for item in self.read("t")["withheld"]], ["private-key"])

    def test_ruling_command_records_without_printing_the_text(self):
        self.seed(record("S", "t", "Default password: none, the kiosk opens without login"))
        ruled = self.dream_raw("ruling", "--not-secret", "S,A")
        self.assertEqual(ruled.returncode, 0, ruled.stderr)
        self.assertNotIn("kiosk", ruled.stdout)
        self.assertEqual(json.loads(self.history_path().read_text())["not_secret"], {"S": {"kind": "password"}})
        self.assertEqual(self.read("t")["withheld"], [])
        self.assertEqual(self.dream_raw("ruling", "--not-secret", "Z").returncode, 1)

    def test_flag_withholds_for_the_rest_of_the_run(self):
        self.read("t")
        self.assertEqual(self.dream("flag", "Z").returncode, 1)
        flagged = self.dream("flag", "A")
        self.assertEqual(flagged.returncode, 0, flagged.stderr)
        self.assertNotIn("Postgres", flagged.stdout)
        shown = self.dream("show", "A")
        self.assertEqual(shown.returncode, 1)
        self.assertNotIn("Postgres", shown.stderr)
        self.read("t")
        self.assertEqual(self.dream("show", "A").returncode, 0)

    def test_ids_read_only_those_and_keep_the_history(self):
        self.write_history(last_export_at="2026-11-15T00:00:00Z", applied={"C": "x"},
                           not_secret={"C": {"kind": "token"}})
        result = self.read("--ids", "A,P")
        self.assertEqual([(group["name"], group["count"]) for group in result["groups"]], [("answers", 2)])
        self.assertEqual(set(self.state()["memories"]), {"A", "P"})
        self.assertFalse(result["incremental"])
        run = core.load_run(self.work)
        self.assertTrue(run.partial)
        history.record(run, ["A"], db=str(self.db))
        saved = json.loads(self.history_path().read_text())
        self.assertEqual(saved["last_export_at"], "2026-11-15T00:00:00Z")
        self.assertEqual(set(saved["applied"]), {"A", "C"})
        self.assertEqual(saved["not_secret"], {"C": {"kind": "token"}})
        self.assertEqual(self.dream("read", "--ids", "Z").returncode, 1)
        self.assertEqual(self.dream("read", "t", "--ids", "A").returncode, 1)

    def test_workflow_args_are_ready_to_pass_on(self):
        result = self.read()
        args = result["workflow_args"]
        self.assertEqual(args, json.loads((self.work / "workflow-args.json").read_text()))
        self.assertEqual(args["script"], str(SCRIPT.resolve()))
        self.assertEqual([group["files"] for group in args["groups"]], [group["files"] for group in result["groups"]])
        self.assertEqual(args["groups"][0]["sources"], [])
        groups = json.loads((self.work / "groups.json").read_text())
        self.assertEqual(sorted(sum(groups.values(), [])), ["A", "B", "C", "P"])

    def test_review_hold_critical_and_protect_are_stored(self):
        self.read("t", "--review", "--hold-critical", "--protect", "A,B", "--protect", "C")
        run = core.load_run(self.work)
        self.assertTrue(run.review)
        self.assertTrue(run.hold_critical)
        self.assertEqual(run.protect, {"A", "B", "C"})
        self.assertEqual(run.is_protected("B"), "protected")
        self.read("preferences")
        run = core.load_run(self.work)
        self.assertFalse(run.review)
        self.assertFalse(run.hold_critical)
        self.assertEqual(run.critical_ids(), ["P"])
        self.assertTrue(run.is_critical("P"))

    def test_existing_memoirs_are_exported(self):
        self.icm("memoir", "create", "--name", "stack", "-d", "Database choices")
        self.icm("memoir", "add-concept", "-m", "stack", "-n", "overview", "-d", "We use PostgreSQL 17",
                 "-l", "type:decision")
        self.icm("memoir", "add-concept", "-m", "stack", "-n", "cache", "-d", "Redis", "-l", "type:decision")
        self.icm("memoir", "link", "-m", "stack", "--from", "cache", "--to", "overview", "-r", "part-of")
        result = self.read("t")
        self.assertEqual(result["memoirs"], 1)
        details = json.loads((self.work / "read.json").read_text())
        self.assertEqual(details["memoirs"], [{"name": "stack", "file": "memoirs/stack.json", "concepts": 2, "links": 1}])
        exported = json.loads((self.work / "memoirs/stack.json").read_text())
        self.assertEqual({concept["name"] for concept in exported["concepts"]}, {"overview", "cache"})
        self.assertEqual(core.load_run(self.work).memoir_path("stack"), self.work.resolve() / "memoirs/stack.json")

    def test_no_memoirs_gives_an_empty_folder(self):
        result = self.read("t")
        self.assertEqual(result["memoirs"], 0)
        self.assertEqual(self.state()["memoirs"], {})

    def test_doctor_detects_memoir_search_and_records_it(self):
        report = json.loads(self.dream("doctor").stdout)
        self.assertFalse(report["memoir_search"]["detected"])
        self.assertEqual(report["cover"], "disabled")
        self.assertEqual(report["icm_version"].split(".")[0], "0")
        self.assertFalse(json.loads(self.history_path().read_text())["memoir_search"]["detected"])
        (self.claude / "settings.json").write_text(json.dumps({"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": "icm memoir search-all \"$PROMPT\""}]}]}}))
        report = json.loads(self.dream("doctor", "--health").stdout)
        self.assertTrue(report["memoir_search"]["detected"])
        self.assertIn("health", report)
        self.assertTrue(json.loads(self.history_path().read_text())["memoir_search"]["detected"])

    def test_claude_md_line_enables_cover_in_the_run_state(self):
        self.assertFalse(self.read("t")["cover"].startswith("enabled"))
        self.assertFalse(core.load_run(self.work).cover_allowed())
        self.enable_memoir_search()
        self.assertEqual(self.read("t")["cover"], "enabled")
        self.assertTrue(core.load_run(self.work).cover_allowed())

    def test_doctor_lists_backups(self):
        backup = self.dir / "icm.db.pre-dream-20260101-000000-000000"
        backup.write_text("")
        report = json.loads(self.dream("doctor").stdout)
        self.assertEqual([item["path"] for item in report["backups"]], [str(backup)])

    def test_state_set_records_history_from_report(self):
        self.read("t", "preferences")
        self.icm("update", "B", "--content=Uses PostgreSQL 18", "--no-embeddings")
        (self.work / "report.json").write_text(json.dumps({
            "backup": "/x/icm.db.pre-dream-1",
            "applied": [{"n": 1, "op": "rewrite", "ids": ["B", "A"]}, {"n": 2, "op": "forget", "ids": ["C"]}]}))
        result = self.dream("state", "set")
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads(self.history_path().read_text())
        self.assertEqual(saved["last_export_at"], self.state()["exported_at"])
        self.assertEqual(saved["applied"], {"B": self.memories()["B"]["updated_at"]})
        self.assertEqual(saved["backup"], "/x/icm.db.pre-dream-1")
        self.assertEqual(saved["notes_now"], 4)
        got = json.loads(self.dream("state", "get").stdout)
        self.assertEqual(got["applied_ids"], 1)
        self.assertNotIn("applied", got)
        again = self.read()
        self.assertTrue(again["incremental"])
        self.assertEqual(again["groups"], [])

    def test_state_set_needs_a_report(self):
        self.read("t")
        result = self.dream("state", "set")
        self.assertEqual(result.returncode, 1)
        self.assertIn("report.json", result.stderr)
        self.assertFalse(self.history_path().exists())

    def test_read_writes_no_history(self):
        self.read()
        self.assertFalse(self.history_path().exists())


class UnitTest(unittest.TestCase):
    def test_secret_kinds(self):
        cases = {
            "wifi psk=abcd1234": "password",
            "api_key: 0123456789": "api-key",
            "token = abcdefgh": "token",
            "use ghp_abcdefghijklmnopqrstuvwx to push": "token",
            "glpat-ABCDEFGHIJKLMNOPQRST": "token",
            "-----BEGIN OPENSSH PRIVATE KEY-----": "private-key",
            "client secret: s3cr3tvalue": "secret",
            "Password policy requires twelve characters": None,
            "Rotate the token every week": None,
            "": None,
        }
        for text, kind in cases.items():
            self.assertEqual(patterns.secret_kind(text), kind, text)
        self.assertTrue(patterns.SECRET_RE.search("PASSWORD=hunter22"))

    def test_tokens_and_missing(self):
        text = ("Fixed in a1b2c3d (!123) on 2026-11-02: edit src/app/main.py and ./run.sh with --dry-run, "
                "bump to v1.2.3, see 01ARZ3NDEKTSV4RRFFQ69G5FAV.")
        found = patterns.tokens(text)
        for token in ("a1b2c3d", "!123", "2026-11-02", "src/app/main.py", "./run.sh", "--dry-run", "v1.2.3",
                      "01ARZ3NDEKTSV4RRFFQ69G5FAV"):
            self.assertIn(token, found)
        self.assertEqual(found, sorted(set(found)))
        self.assertEqual(patterns.tokens("plain words only"), [])
        self.assertEqual(patterns.missing_tokens(found, ""), found)
        self.assertEqual(patterns.missing_tokens(found, text), [])
        self.assertEqual(patterns.missing_tokens(["v1.2.3", "--dry-run"], "uses v1.2.3"), ["--dry-run"])

    def test_times_compare_across_precisions(self):
        memory = {"id": "x", "created_at": "2026-11-15T00:00:00.000000001Z", "updated_at": "2026-11-15T00:00:00Z"}
        self.assertTrue(history.is_focus(memory, "2026-11-15T00:00:00Z"))
        self.assertTrue(history.is_focus(memory, "2026-11-15T01:00:00+01:00"))
        self.assertFalse(history.is_focus(memory, "2026-11-15T00:00:01Z"))
        self.assertTrue(history.is_focus(memory, None))
        self.assertEqual(core.parse_time("2026-11-15T01:00:00+01:00"), core.parse_time("2026-11-15T00:00:00Z"))

    def test_upstream_state_still_loads(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "state.json").write_text(json.dumps(
                {"database": "/db", "memories": {"A": {"topic": "t", "summary": "x", "importance": "critical"}}}))
            run = core.load_run(directory)
            self.assertEqual(run.version, 1)
            self.assertEqual(run.focus_ids(), {"A"})
            self.assertFalse(run.review)
            self.assertFalse(run.cover_allowed())
            self.assertEqual(run.critical_ids(), ["A"])
            self.assertIn("## A\n", core.render("A", run.memories["A"]))


if __name__ == "__main__":
    unittest.main()
