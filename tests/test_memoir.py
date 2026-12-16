import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/icm-dream/scripts"))

from support import DreamCase, record
from dreamlib import cover, memoir
from dreamlib.core import STORED, DreamError, Run
from dreamlib.patterns import tokens

FILLER = "Background on the release process that a memoir would summarise. " * 30
NOTES = {
    "N1": "Release uses tools/release.sh with --sign for v2.3.1 since 2026-10-02",
    "N2": "Deploy needs deploy/run.sh with --force on v3.0.0",
    "N3": "Hotfix uses hotfix/apply.sh with --quick in v1.0.1",
    "N4": "Prefers scripts/fmt.sh with --check before v9.9.9",
    "N5": "Debug with lib/core.py and --debug on v4.4.4",
    "N6": FILLER,
}
PAD = " Covered facts are kept word for word so the notes can go, and the concept stays readable."


def concept(name, definition, src, covers=(), links=(("overview", "part-of"),), kind="type:decision"):
    return {"name": name, "definition": definition, "labels": [kind, f"src:{src}"],
            "covers": list(covers), "links": [{"to": to, "relation": rel} for to, rel in links]}


def overview(definition="The release memoir keeps how releases, deploys and hotfixes are run." + PAD, src="N6"):
    return concept("overview", definition, src, links=())


def spec(*concepts, name="release", sources=("N1", "N2", "N3", "N4", "N5", "N6"), rebuild=False):
    return {"memoir": name, "description": "How releases are made", "rebuild": rebuild,
            "sources": list(sources), "concepts": list(concepts)}


class MemoirCase(DreamCase):
    SEED = (
        record("N1", "t", NOTES["N1"]),
        record("N2", "t", NOTES["N2"]),
        record("N3", "t", NOTES["N3"], "critical"),
        record("N4", "preferences", NOTES["N4"]),
        record("N5", "t", NOTES["N5"], raw_excerpt="debug session output"),
        record("N6", "t", NOTES["N6"]),
    )

    def setUp(self):
        super().setUp()
        previous = os.environ.get("ICM_DB")
        os.environ["ICM_DB"] = str(self.db)
        self.addCleanup(lambda: os.environ.__setitem__("ICM_DB", previous) if previous is not None
                        else os.environ.pop("ICM_DB", None))
        self.keep = self.dir / "keep"

    def run_state(self, detected=True, **fields):
        memories = {m["id"]: {key: m.get(key) for key in STORED} for m in self.memories().values()}
        values = dict(dir=self.work, database=str(self.db), exported_at="", since=None, review=False,
                      protect=set(), withheld={}, memories=memories, memoirs={},
                      memoir_search={"detected": detected})
        values.update(fields)
        return Run(**values)

    def check(self, *specs, run=None):
        return memoir.check_specs(list(specs), run or self.run_state(), str(self.db))

    def assert_error(self, result, text):
        self.assertTrue(any(text in error for error in result["errors"]), result["errors"])

    def stored_links(self, name="release"):
        return {(l["source"], l["target"], l["relation"]) for l in self.memoir_export(name)["links"]}

    def full_spec(self, **kwargs):
        return spec(
            overview(),
            concept("release-flow", f"Releases: {NOTES['N1']}. Deploys: {NOTES['N2']}." + PAD, "N1",
                    covers=("N1", "N2")),
            **kwargs)


class MemoirSpecTest(MemoirCase):
    def test_create_then_update(self):
        first = self.full_spec()
        self.assertEqual(self.check(first)["errors"], [])
        result = memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        self.assertEqual((result["mode"], result["concepts"], result["links"]), ("created", 2, 1))
        self.assertEqual(self.stored_links(), {("release-flow", "overview", "part_of")})

        second = self.full_spec()
        second["concepts"][1]["definition"] += " Updated."
        second["concepts"].append(concept("hotfix", f"Hotfixes: {NOTES['N3']}." + PAD, "N3",
                                          links=(("release-flow", "related-to"),)))
        result = memoir.apply_spec(second, self.run_state(), str(self.db), self.keep)
        self.assertEqual((result["mode"], result["added"], result["refined"], result["linked"]),
                         ("updated", 1, 1, 1))
        names = {c["name"]: c["definition"] for c in self.memoir_export("release")["concepts"]}
        self.assertTrue(names["release-flow"].endswith("Updated."))
        self.assertIn(("hotfix", "release-flow", "related_to"), self.stored_links())

    def test_size_cap(self):
        def sized(chars):
            text = ("x" * (chars - 20)) + " --sign v2.3.1 tools"
            return spec(concept("overview", text[:chars], "N6", links=()), sources=("N6",))
        self.assertEqual(len(sized(int(len(FILLER) * 0.29))["concepts"][0]["definition"]),
                         int(len(FILLER) * 0.29))
        self.assertEqual(self.check(sized(int(len(FILLER) * 0.29)))["errors"], [])
        self.assert_error(self.check(sized(int(len(FILLER) * 0.31) + 1)), "allowed (30% of the sources")

    def test_a_covered_note_lends_its_whole_length_to_the_cap(self):
        text = (FILLER[:int(len(FILLER) * 0.8)] + " tools/release.sh").strip()
        plain = spec(concept("overview", text, "N6", links=()), sources=("N6",))
        self.assert_error(self.check(plain), "merge or cut concepts")
        covering = spec(concept("overview", text, "N6", covers=("N6",), links=()), sources=("N6",))
        self.assertEqual(self.check(covering)["errors"], [])

    def test_unchanged_stored_definitions_do_not_count_against_the_cap(self):
        first = self.full_spec()
        memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        again = self.full_spec(sources=("N1", "N2"))
        result = self.check(again)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["stats"][0]["def_chars"], 0)

    def test_structure_errors(self):
        two = spec(overview(), concept("overview", "Second overview." + PAD, "N1"))
        self.assert_error(self.check(two), "exactly one concept must be named overview")
        dangling = spec(overview(), concept("a", "A concept." + PAD, "N1", links=(("nowhere", "part-of"),)))
        self.assert_error(self.check(dangling), "dangling link: a -> nowhere")
        outward = spec(concept("overview", "Overview." + PAD, "N6", links=(("a", "related-to"),)),
                       concept("a", "A concept." + PAD, "N1"))
        self.assert_error(self.check(outward), "link out of overview")
        covers = spec(overview(), concept("a", "A concept." + PAD, "N1", covers=("N9",)), sources=("N1", "N6"))
        self.assert_error(self.check(covers), "covers a note not in the sources: N9")
        unlabelled = spec(overview(), {"name": "a", "definition": "A concept." + PAD, "labels": ["type:x"],
                                       "links": [{"to": "overview", "relation": "part-of"}]})
        self.assert_error(self.check(unlabelled), "no src: label: a")
        bad = spec(overview(), concept("Bad_Name", "A concept." + PAD, "N1", links=(("overview", "is-a"),)))
        result = self.check(bad)
        self.assert_error(result, "concept name not kebab-case: Bad_Name")
        self.assert_error(result, "bad relation is-a")
        secret = spec(overview(), concept("a", "The api_key=abcdef123456 is used." + PAD, "N1"))
        self.assert_error(self.check(secret), "secret pattern")
        unlinked = spec(overview(), concept("a", "A concept." + PAD, "N1", links=()))
        self.assert_error(self.check(unlinked), "unlinked concept: a")
        self.assert_error(self.check(self.full_spec(), self.full_spec()), "more than one spec")

    def test_cycle_counts_stored_links(self):
        first = spec(overview(), concept("a", "Concept a." + PAD, "N1"),
                     concept("b", "Concept b." + PAD, "N2", links=(("a", "depends-on"),)))
        memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        second = spec(overview(), concept("a", "Concept a." + PAD, "N1", links=(("b", "related-to"),)),
                      concept("b", "Concept b." + PAD, "N2"))
        self.assert_error(self.check(second), "link closes a cycle: a -related-to-> b")

    def test_update_may_name_only_what_changes(self):
        first = spec(overview(), concept("a", "Concept a." + PAD, "N1"), concept("b", "Concept b." + PAD, "N2"))
        memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        fix = spec({"name": "b", "definition": "Concept b, corrected." + PAD}, sources=("N2",))
        new = spec(concept("c", "Concept c." + PAD, "N3"), sources=("N3", "N6"))
        self.assertEqual(self.check(fix, new)["errors"], [])
        for update in (fix, new):
            result = memoir.apply_spec(update, self.run_state(), str(self.db), self.keep)
            self.assertEqual(result["mode"], "updated")
        stored = {c["name"]: c["definition"] for c in self.memoir_export("release")["concepts"]}
        self.assertEqual(set(stored), {"overview", "a", "b", "c"})
        self.assertTrue(stored["b"].startswith("Concept b, corrected."))
        self.assert_error(self.check(fix, fix), "concept b is in more than one spec")
        self.assert_error(self.check(fix, {**new, "rebuild": True}), "more than one spec")

    def test_stored_link_out_of_overview_goes_with_a_rebuild(self):
        self.icm("memoir", "create", "--name=release", "--description=How releases are made")
        self.icm("memoir", "add-concept", "--memoir=release", "--name=overview",
                 "--definition=Old overview", "--labels=type:x,src:N6")
        self.icm("memoir", "add-concept", "--memoir=release", "--name=release-flow",
                 "--definition=Old flow", "--labels=type:x,src:N1")
        self.icm("memoir", "link", "--memoir=release", "--from=overview", "--to=release-flow",
                 "--relation=related-to")
        result = self.check(self.full_spec())
        self.assert_error(result, "closes a cycle")
        with self.assertRaises(DreamError):
            memoir.apply_spec(self.full_spec(), self.run_state(), str(self.db), self.keep)

        rebuilt = memoir.apply_spec(self.full_spec(rebuild=True), self.run_state(), str(self.db), self.keep)
        self.assertEqual(rebuilt["mode"], "rebuilt")
        self.assertEqual(self.stored_links(), {("release-flow", "overview", "part_of")})
        kept = list(self.keep.glob("memoir-release.pre-rebuild-*.json"))
        self.assertEqual(len(kept), 1)
        self.assertIn("Old flow", kept[0].read_text())

    def test_only_a_rebuild_drops_a_stored_concept(self):
        first = spec(overview(), concept("a", "Concept a." + PAD, "N1"), concept("b", "Concept b." + PAD, "N2"))
        memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        smaller = spec(overview(), concept("a", "Concept a." + PAD, "N1"))
        self.assertEqual(self.check(smaller)["errors"], [])
        smaller["rebuild"] = True
        result = self.check(smaller)
        self.assertEqual(result["errors"], [])
        self.assertTrue(any("deletes these stored concepts: b" in text for text in result["warnings"]), result)
        memoir.apply_spec(smaller, self.run_state(), str(self.db), self.keep)
        self.assertEqual({c["name"] for c in self.memoir_export("release")["concepts"]}, {"overview", "a"})

    def test_rebuild_carries_concepts_of_forgotten_notes(self):
        first = spec(overview(), concept("a", "Concept a." + PAD, "N1"), concept("b", "Concept b." + PAD, "N2"))
        memoir.apply_spec(first, self.run_state(), str(self.db), self.keep)
        read_before = self.run_state()
        self.icm("forget", "N2")
        run = self.run_state()
        sources = ("N1", "N6")
        dropped = spec(overview(), concept("a", "Concept a." + PAD, "N1"), rebuild=True, sources=sources)
        self.assert_error(self.check(dropped, run=run), "carry concept b verbatim")
        changed = spec(overview(), concept("a", "Concept a." + PAD, "N1"),
                       concept("b", "Concept b, reworded." + PAD, "N1"), rebuild=True, sources=sources)
        self.assert_error(self.check(changed, run=run), "carry concept b verbatim")
        carried = spec(overview(), concept("a", "Concept a." + PAD, "N1"),
                       concept("b", "Concept b." + PAD, "N1"), rebuild=True, sources=sources)
        self.assertEqual(self.check(carried, run=run)["errors"], [])
        self.assertEqual(self.check(dropped, run=read_before)["errors"], [])
        result = memoir.apply_spec(changed, read_before, str(self.db), self.keep)
        self.assertEqual(result["mode"], "rebuilt")

    def test_promote_links_to_an_existing_overview(self):
        memoir.promote_concept({"memoir": "solo", "concept": "db", "definition": "-PostgreSQL 17"}, str(self.db))
        self.assertEqual(self.memoir_export("solo")["links"], [])
        memoir.apply_spec(spec(overview()), self.run_state(), str(self.db), self.keep)
        memoir.promote_concept({"memoir": "release", "concept": "db", "definition": "PostgreSQL 17",
                                "labels": "type:fact"}, str(self.db))
        self.assertEqual(self.stored_links(), {("db", "overview", "part_of")})
        memoir.promote_concept({"memoir": "release", "concept": "db", "definition": "PostgreSQL 18"}, str(self.db))
        definitions = {c["name"]: c["definition"] for c in self.memoir_export("release")["concepts"]}
        self.assertEqual(definitions["db"], "PostgreSQL 18")
        self.assertEqual(len(self.memoir_export("release")["links"]), 1)


class CoverTest(MemoirCase):
    def stored(self, definition, covers, src="N1", extra=()):
        body = spec(overview(), concept("flow", definition + PAD, src, covers=covers), *extra)
        memoir.apply_spec(body, self.run_state(), str(self.db), self.keep)
        return body

    def plan(self, body, run=None, protected=(), **kwargs):
        return cover.plan_forgets([body], run or self.run_state(), str(self.db), set(protected), **kwargs)

    def why(self, result):
        return {row["id"]: row["why"] for row in result["skipped"]}

    def test_tokens_are_not_empty(self):
        for memory_id in ("N1", "N2", "N3", "N4", "N5"):
            self.assertTrue(tokens(NOTES[memory_id]), memory_id)

    def test_forgets_only_when_every_token_is_held(self):
        body = self.stored(f"Release: {NOTES['N1']}. Deploy uses deploy/run.sh on v3.0.0.", ("N1", "N2"))
        result = self.plan(body)
        self.assertEqual([a["id"] for a in result["actions"]], ["N1"])
        self.assertEqual(result["actions"][0]["covered_by"], "release/flow")
        self.assertEqual(result["actions"][0]["op"], "forget")
        self.assertEqual(self.why(result), {"N2": "concept has no src: label for it"})

    def test_one_missing_token_skips(self):
        held = NOTES["N1"].replace("2026-10-02", "October")
        body = self.stored(f"Release: {held}.", ("N1",))
        self.assertEqual(self.plan(body)["actions"], [])
        self.assertEqual(self.why(self.plan(body)), {"N1": "definition lacks 2026-10-02"})

    def test_no_hook_skips_everything(self):
        body = self.stored(f"Release: {NOTES['N1']}.", ("N1",))
        result = self.plan(body, run=self.run_state(detected=False))
        self.assertEqual(result["actions"], [])
        self.assertEqual(self.why(result), {"N1": cover.NO_HOOK})

    def test_guarded_notes_are_skipped(self):
        everything = " ".join(NOTES[i] for i in ("N1", "N3", "N4", "N5"))
        body = spec(overview(), {"name": "flow", "definition": everything + PAD,
                                 "labels": ["type:x", "src:N1", "src:N3", "src:N4", "src:N5"],
                                 "covers": ["N1", "N3", "N4", "N5"],
                                 "links": [{"to": "overview", "relation": "part-of"}]})
        memoir.apply_spec(body, self.run_state(), str(self.db), self.keep)
        result = self.plan(body, protected=("N1",))
        self.assertEqual([a["id"] for a in result["actions"]], ["N3"])
        self.assertEqual(self.why(result), {"N1": "protected", "N4": "preferences topic",
                                            "N5": "has raw_excerpt"})
        held = self.plan(body, run=self.run_state(hold_critical=True))
        self.assertEqual(self.why(held)["N3"], "critical note held")
        self.assertEqual([a["id"] for a in held["actions"]], ["N1"])
        withheld = self.plan(body, run=self.run_state(withheld={"N1": {"topic": "t", "kind": "password"}}))
        self.assertTrue(self.why(withheld)["N1"].startswith("withheld"))

    def test_changed_note_is_skipped(self):
        body = self.stored(f"Release: {NOTES['N1']}.", ("N1",))
        run = self.run_state()
        self.icm("update", "N1", "--content=Release uses tools/release.sh", "--no-embeddings")
        self.assertEqual(self.why(self.plan(body, run=run)), {"N1": "changed since read"})
        expected = {"N1": "Release uses tools/release.sh"}
        self.assertEqual([a["id"] for a in self.plan(body, run=run, expected=expected)["actions"]], ["N1"])

    def test_cover_command_only_previews(self):
        body = self.stored(f"Release: {NOTES['N1']}.", ("N1",))
        self.run_state().save()
        path = self.write_json("memoir-release.json", body)
        out = self.dir / "cover-plan.json"
        result = self.dream("cover", path, "--dry-run", "--out", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("forget N1", result.stdout)
        self.assertIn("N1", self.memories())
        self.assertEqual(json.loads(out.read_text())["actions"][0]["covered_by"], "release/flow")


if __name__ == "__main__":
    unittest.main()
