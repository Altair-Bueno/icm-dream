import json
import re
from typing import List, Set

from .core import DreamError, icm
from .patterns import secret_kind

TOPIC_RE = re.compile(r"^feedback-[a-z0-9-]+$")
TAG_RE = re.compile(r"\[source note ([^\]\s]+)\]")
TEXT_FIELDS = ("context", "predicted", "corrected", "reason")
MAX_CHARS = 300
MIN_QUOTE = 10
WORD_RE = re.compile(r"[a-z0-9_./-]{5,}")


def tag(memory_id: str) -> str:
    return f"[source note {memory_id}]"


def recorded_sources(db: str) -> Set[str]:
    found = set()
    for line in icm("--read-only", "export", db=db).splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") == "feedback":
            found.update(TAG_RE.findall(str(row.get("context") or "")))
    return found


def coverage(text: str, note: str) -> float:
    words = set(WORD_RE.findall(text.lower()))
    if not words:
        return 1.0
    low = note.lower()
    return sum(word in low for word in words) / len(words)


def record_errors(number: int, record, run) -> List[str]:
    if not isinstance(record, dict):
        return [f"record {number} is not an object"]
    source = record.get("source_id")
    label = f"record {number} ({source})"
    errors = []
    if not isinstance(source, str) or not source:
        return [f"record {number}: source_id missing"]
    memory = run.memories.get(source)
    if memory is None:
        errors.append(f"{label}: source note was never read")
    elif source in run.withheld:
        errors.append(f"{label}: source note is withheld")
    topic = record.get("topic")
    if not isinstance(topic, str) or not TOPIC_RE.match(topic):
        errors.append(f"{label}: topic must match feedback-<project>")
    for name in TEXT_FIELDS:
        value = record.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_CHARS:
            errors.append(f"{label}: {name} must be 1 to {MAX_CHARS} chars")
    quote = record.get("evidence_quote")
    if not isinstance(quote, str) or len(quote) < MIN_QUOTE:
        errors.append(f"{label}: evidence_quote missing or under {MIN_QUOTE} chars")
    elif memory is not None and source not in run.withheld and quote not in (memory.get("summary") or ""):
        errors.append(f"{label}: evidence_quote is not verbatim in the source note")
    texts = [record.get(name) for name in TEXT_FIELDS + ("evidence_quote",)]
    if any(isinstance(text, str) and secret_kind(text) for text in texts):
        errors.append(f"{label}: matches a secret pattern")
    if memory is not None and source not in run.withheld:
        note = memory.get("summary") or ""
        for side in ("predicted", "corrected"):
            value = record.get(side)
            if isinstance(value, str) and value.strip() and coverage(value, note) == 0:
                errors.append(f"{label}: the {side} side is not stated in the source note")
    return errors


def record_warnings(number: int, record, run) -> List[str]:
    if not isinstance(record, dict) or record.get("source_id") not in run.memories:
        return []
    if record["source_id"] in run.withheld:
        return []
    note = run.memories[record["source_id"]].get("summary") or ""
    weak = [
        f"{side} {int(coverage(record[side], note) * 100)}%"
        for side in ("predicted", "corrected")
        if isinstance(record.get(side), str) and 0 < coverage(record[side], note) < 0.5
    ]
    if weak:
        return [f"record {number} ({record['source_id']}): weak grounding in the note: " + ", ".join(weak)]
    return []


def check_feedback(doc: dict, run, db: str) -> dict:
    if not isinstance(doc, dict) or not isinstance(doc.get("records", []), list):
        return {"errors": ["a feedback file needs a 'records' list"], "warnings": [],
                "already_recorded": [], "stats": {"records": 0, "rejected": 0}}
    records = doc.get("records", [])
    rejected = doc.get("rejected", [])
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(rejected, list):
        errors.append("rejected must be a list")
        rejected = []
    seen = {}
    for number, record in enumerate(records, 1):
        errors += record_errors(number, record, run)
        warnings += record_warnings(number, record, run)
        source = record.get("source_id") if isinstance(record, dict) else None
        if isinstance(source, str):
            if source in seen:
                errors.append(f"record {number} ({source}): source note already used by record {seen[source]}")
            seen.setdefault(source, number)
    for number, item in enumerate(rejected, 1):
        if not isinstance(item, dict) or not isinstance(item.get("source_id"), str) \
                or not isinstance(item.get("reason"), str) or not item["reason"].strip():
            errors.append(f"rejected {number}: needs source_id and reason")
        elif item["source_id"] in seen:
            errors.append(f"rejected {number} ({item['source_id']}): also listed as a record")
    have = recorded_sources(db)
    already = [source for source in seen if source in have]
    return {
        "errors": errors, "warnings": warnings, "already_recorded": already,
        "stats": {"records": len(records), "rejected": len(rejected)},
    }


def apply_feedback(doc: dict, run, db: str) -> dict:
    checked = check_feedback(doc, run, db)
    if checked["errors"]:
        raise DreamError("feedback fails its check:\n  " + "\n  ".join(checked["errors"]))
    have = recorded_sources(db)
    recorded, skipped = [], []
    for record in doc.get("records", []):
        source = record["source_id"]
        if source in have:
            skipped.append(source)
            continue
        icm(
            "feedback", "record",
            f"--topic={record['topic']}",
            f"--context={tag(source)} {record['context']}",
            f"--predicted={record['predicted']}",
            f"--corrected={record['corrected']}",
            f"--reason={record['reason']}",
            "--source=dream",
            db=db,
        )
        have.add(source)
        recorded.append(source)
    return {"recorded": len(recorded), "skipped": len(skipped),
            "recorded_ids": recorded, "skipped_ids": skipped}
