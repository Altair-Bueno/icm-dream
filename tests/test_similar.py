import json
import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import SCRIPT, DreamCase, record

sys.path.insert(0, str(SCRIPT.parent))

from dreamlib import similar

FILLER = [" ".join(f"{name}{number}" for number in range(5000)) for name in ("filler", "padding")]


class SimilarTest(DreamCase):
    SEED = (
        record("A", "t", "The carrier API rejects weights with three decimals, round them first",
               created_at="2026-11-01T10:00:00Z"),
        record("A2", "t", "Round weights first: the carrier API rejects three decimals",
               created_at="2026-11-01T11:00:00Z"),
        record("F", "t", FILLER[0], created_at="2026-11-02T10:00:00Z"),
        record("G", "t", FILLER[1], created_at="2026-11-02T11:00:00Z"),
        record("B", "t", "The carrier API rejects weights with three decimals, so round them",
               created_at="2026-11-03T10:00:00Z"),
        record("C", "t", "Lunch is at noon", created_at="2026-11-03T11:00:00Z"),
        record("S", "t", "The carrier API weights three decimals password: hunter22",
               created_at="2026-11-03T12:00:00Z"),
    )

    def test_pairs_cross_files_only_and_skip_withheld(self):
        read = json.loads(self.dream("read", "t").stdout)
        self.assertGreater(len(read["groups"][0]["files"]), 1)
        result = self.dream("similar", "--group", "t")
        if result.returncode:
            result = self.dream("similar", "--group", read["groups"][0]["name"])
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        ids = [set(pair["ids"]) for pair in found]
        self.assertIn({"A", "B"}, ids)
        self.assertNotIn({"A", "A2"}, ids)
        self.assertFalse(any({"S", "C"} & pair for pair in ids))
        self.assertEqual([pair["score"] for pair in found], sorted((pair["score"] for pair in found), reverse=True))
        self.assertTrue(all(pair["score"] >= similar.MIN_SCORE for pair in found))


class SpeedTest(unittest.TestCase):
    def test_large_group_is_fast(self):
        rng = random.Random(1)
        texts = {str(n): " ".join(f"word{rng.randrange(3000)}" for _ in range(150)) for n in range(400)}
        start = time.monotonic()
        similar.pairs(texts, {key: str(int(key) // 60) for key in texts}, 60)
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
