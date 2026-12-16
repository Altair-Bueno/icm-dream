import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SCRIPT, DreamCase, record

sys.path.insert(0, str(SCRIPT.parent))

from dreamlib import core, sources


def said(text):
    return {"type": "user", "cwd": "/work", "message": {"content": text}}


def used(name, number, cwd="/work", **given):
    return {"type": "assistant", "cwd": cwd,
            "message": {"content": [{"type": "tool_use", "id": f"u{number}", "name": name, "input": given}]}}


def returned(number, text):
    return {"type": "user", "cwd": "/work",
            "message": {"content": [{"type": "tool_result", "tool_use_id": f"u{number}", "content": text}]}}


def stored(number, *ids):
    return [used("Bash", number, command="icm store -t t -c x"),
            returned(number, "\n".join(f"Stored: {memory_id} (+1 links)" for memory_id in ids))]


class SourcesTest(DreamCase):
    def transcript(self, *entries, name="one", raw=""):
        path = self.claude / "projects" / "p" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw + "\n".join(json.dumps(entry) for entry in entries) + "\n")
        return path

    def hints(self, *args):
        result = self.dream("read", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return sources.hints(self.work)

    def cache(self):
        return json.loads((self.dir / "icm-dream-sources.json").read_text())

    def test_hints_name_tools_and_places_only(self):
        self.transcript(
            said("please check the budget"),
            used("Read", 1, file_path="/home/docs/budget/2026.xlsx"),
            used("mcp__claude_ai_Gmail__search_threads", 2, query="private words"),
            used("mcp__tracker__search", 3, projectKey="OPS", jql="secret plans"),
            used("WebFetch", 4, url="https://user:pw@example.org/page?token=abc", prompt="private words"),
            *stored(5, "A"),
            raw="{broken \"tool_use\"\n")
        hint = self.hints()["A"]
        for expected in ("files in /home/docs/budget", "connector Gmail (search_threads)",
                         "connector tracker (search, projectKey=OPS)", "web example.org"):
            self.assertIn(expected, hint)
        for hidden in ("private words", "secret plans", "pw@", "abc", "2026.xlsx"):
            self.assertNotIn(hidden, hint)
        self.assertLessEqual(len(hint), 200)

    def test_conversation_and_questions_are_told_by_the_user(self):
        self.transcript(said("I prefer tabs"), *stored(1, "P"),
                        said("and this?"), used("AskUserQuestion", 2, questions=[]), *stored(3, "A"))
        hints = self.hints()
        self.assertEqual(hints["P"], "told by the user")
        self.assertEqual(hints["A"], "told by the user")

    def test_each_store_takes_the_calls_since_the_previous_one(self):
        self.transcript(said("go"), used("Read", 1, file_path="/data/one/a.txt"), *stored(2, "A"), *stored(3, "B"),
                        used("Read", 4, file_path="/data/two/a.txt"), *stored(5, "C"))
        hints = self.hints()
        self.assertEqual(hints["A"], "files in /data/one")
        self.assertEqual(hints["B"], "files in /data/one")
        self.assertEqual(hints["C"], "files in /data/two")

    def test_printed_ids_and_unknown_ids_are_not_stores(self):
        self.transcript(used("Bash", 1, command="cat log"), returned(1, "Stored: A"), *stored(2, "ZZZ"))
        self.assertEqual(self.hints(), {})

    def test_git_root_and_secret_parts(self):
        repo = self.dir / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "src/deep").mkdir(parents=True)
        self.transcript(used("Read", 1, file_path=str(repo / "src/deep/a.c")),
                        used("mcp__wiki__get", 2, repo="token=abcdefgh"), *stored(3, "A"))
        self.assertEqual(self.hints()["A"], f"files in {repo}")

    def test_cache_outlives_the_transcripts(self):
        path = self.transcript(used("Read", 1, file_path="/data/one/a.txt"), *stored(2, "A"))
        self.hints()
        self.assertEqual(self.cache()["sources"], {"A": {"hint": "files in /data/one", "how": "session"}})
        self.assertEqual(self.cache()["missed"], ["B", "C", "P"])
        path.unlink()
        self.assertEqual(self.hints("--full"), {"A": "files in /data/one"})
        self.seed(record("N", "t", "Uses Redis", created_at="2026-11-20T00:00:00Z"))
        self.transcript(used("Read", 1, file_path="/data/new/a.txt"), *stored(2, "N"), name="two")
        self.assertEqual(self.hints("--full")["N"], "files in /data/new")

    def test_found_sources_are_shared_and_remembered(self):
        self.hints()
        added = self.dream("sources", "A", "B", "--add", "the 2026 budget sheet, tab Costs")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertIn("source: the 2026 budget sheet, tab Costs", self.dream("show", "A").stdout)
        self.assertIn("source: unknown", self.dream("show", "C").stdout)
        group = self.dream("sources", "--group", "shared")
        self.assertIn("# the 2026 budget sheet, tab Costs (2 memories)", group.stdout)
        self.assertIn("C: unknown", group.stdout)
        self.assertEqual(self.dream("sources", "A", "--add", "password: hunter22").returncode, 1)
        self.assertEqual(self.dream("sources", "A", "--add", "x" * 301).returncode, 1)
        self.assertEqual(self.dream("sources", "Z").returncode, 1)
        self.assertEqual(self.dream("sources", "--group", "nope").returncode, 1)
        self.assertEqual(sources.remember(core.load_run(self.work)), 2)
        self.assertEqual(self.cache()["sources"]["A"]["how"], "found")
        self.assertNotIn("A", self.cache()["missed"])
        self.assertEqual(self.hints("--full")["B"], "the 2026 budget sheet, tab Costs")


    def test_untraced_memory_falls_back_to_places_its_text_names(self):
        repo = self.dir / "repo"
        (repo / ".git").mkdir(parents=True)
        self.seed(record("N", "t", f"Built in {repo}/src/x.c, see https://wiki.example.org/a?b=c and /no/such/place"),
                  record("S", "t", f"password: hunter22 in {repo}/src"))
        hints = self.hints()
        self.assertEqual(hints, {"N": f"its text names {repo}, wiki.example.org"})


class UnitTest(unittest.TestCase):
    def test_command_names_skip_plumbing_and_quoted_text(self):
        self.assertEqual(sources.command_names("cd /x && FOO=1 git log | head; echo 'python3 here' && sudo git status"),
                         ["git", "git"])
        self.assertEqual(sources.command_names("cat <<EOF\ngit\nEOF"), [])

    def test_summarize_counts_memories_per_source(self):
        hints = {"A": "files in /x, /y; ran git", "B": "files in /x", "C": "connector Jira (search, get)"}
        self.assertEqual(sources.summarize("ABCD", hints, 2), ["files in /x (2 memories)", "files in /y (1 memory)"])


if __name__ == "__main__":
    unittest.main()
