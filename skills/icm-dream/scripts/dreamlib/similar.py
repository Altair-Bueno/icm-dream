import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List

from .core import load_run, positive
from .sources import group_ids

MIN_SCORE = 0.2
WORD_RE = re.compile(r"[^\W_][\w./-]*[^\W_]|[^\W_]")
HEADER_RE = re.compile(r"^## (\S+)\ntopic=", re.MULTILINE)


def words(text: str) -> List[str]:
    return [word for word in WORD_RE.findall(text.lower()) if len(word) > 2]


def vectors(texts: Dict[str, str]) -> Dict[str, Dict[str, float]]:
    counted = {key: Counter(words(text)) for key, text in texts.items()}
    frequency = Counter(word for counts in counted.values() for word in counts)
    total = len(texts)
    result = {}
    for key, counts in counted.items():
        weights = {word: (1 + math.log(count)) * math.log(1 + total / frequency[word])
                   for word, count in counts.items() if frequency[word] > 1 or total < 3}
        everything = sum(((1 + math.log(count)) * math.log(1 + total / frequency[word])) ** 2
                         for word, count in counts.items())
        norm = math.sqrt(everything)
        result[key] = {word: weight / norm for word, weight in weights.items()} if norm else {}
    return result


def pairs(texts: Dict[str, str], place: Dict[str, str], limit: int) -> List[dict]:
    index = defaultdict(list)
    scores: Counter = Counter()
    for key, vector in vectors(texts).items():
        for word, weight in vector.items():
            for other, other_weight in index[word]:
                if place.get(other) != place.get(key):
                    scores[(other, key)] += weight * other_weight
            index[word].append((key, weight))
    ranked = sorted(((score, pair) for pair, score in scores.items() if score >= MIN_SCORE),
                    key=lambda item: (-item[0], item[1]))
    return [{"ids": list(pair), "score": round(score, 2)} for score, pair in ranked[:limit]]


def file_of(directory, ids: Iterable[str]) -> Dict[str, str]:
    wanted = set(ids)
    found: Dict[str, str] = {}
    for path in sorted(Path(directory).glob("memories-*.md")):
        for memory_id in HEADER_RE.findall(path.read_text(encoding="utf-8")):
            if memory_id in wanted:
                found.setdefault(memory_id, path.name)
    return found


def similar(args):
    run = load_run(args.dir)
    ids = [memory_id for memory_id in group_ids(args.dir, args.group)
           if memory_id in run.memories and not run.is_withheld(memory_id)]
    texts = {memory_id: run.memories[memory_id].get("summary") or "" for memory_id in ids}
    print(json.dumps(pairs(texts, file_of(args.dir, ids), args.limit)))


def register(commands):
    parser = commands.add_parser(
        "similar", help="list likely related memories that were written to different files of a group")
    parser.add_argument("--dir", required=True)
    parser.add_argument("--group", required=True, metavar="NAME")
    parser.add_argument("--limit", type=positive, default=60)
    parser.set_defaults(run=similar)
