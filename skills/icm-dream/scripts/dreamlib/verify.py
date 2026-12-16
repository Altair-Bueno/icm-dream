from typing import Dict, List

from .core import importance_rank, list_memories
from .memoir import stored_memoir

PASS, FAIL, INFO = "PASS", "FAIL", "INFO"


def check(name: str, bad: List[str]) -> dict:
    return {"check": name, "result": FAIL if bad else PASS, "bad": bad}


def memoir_problems(expected: Dict[str, dict], db: str) -> List[str]:
    bad = []
    for name, wanted in sorted(expected.items()):
        stored = stored_memoir(name, db)
        if stored is None:
            bad.append(name)
            continue
        for concept, definition in sorted(wanted.get("concepts", {}).items()):
            found = stored["concepts"].get(concept)
            if found is None or found["definition"] != definition:
                bad.append(f"{name}/{concept}")
        links = set(stored["links"])
        for source, target, relation in wanted.get("links", []):
            if (source, target, relation) not in links:
                bad.append(f"{name}:{source}-{relation}->{target}")
    return bad


def verify(run, partial_report, db) -> List[dict]:
    expected = partial_report.get("expected") or {}
    notes = expected.get("notes") or {}
    covered = {entry["id"] for entry in partial_report.get("covered") or []}
    forgotten = sorted({memory_id for memory_id, text in notes.items() if text is None} | covered)
    updated = sorted(memory_id for memory_id, text in notes.items()
                     if text is not None and memory_id not in covered)
    now = {memory["id"]: memory for memory in list_memories("--all", db=db)}

    def read(memory_id):
        return run.memories.get(memory_id) or {}

    present = [memory_id for memory_id in updated if memory_id in now]
    protected = expected.get("protected") or {}
    checks = [
        check("forgotten_absent", [memory_id for memory_id in forgotten if memory_id in now]),
        check("updated_present", [memory_id for memory_id in updated if memory_id not in now]),
        check("text_as_planned", [memory_id for memory_id in present
                                  if now[memory_id].get("summary") != notes[memory_id]]),
        check("topic_unchanged", [memory_id for memory_id in present
                                  if now[memory_id].get("topic") != read(memory_id).get("topic")]),
        check("importance_not_lowered", [
            memory_id for memory_id in present
            if importance_rank(now[memory_id].get("importance")) < importance_rank(read(memory_id).get("importance"))
        ]),
        check("raw_excerpt_kept", [
            memory_id for memory_id in present
            if (now[memory_id].get("raw_excerpt") or "") != (read(memory_id).get("raw_excerpt") or "")
        ]),
        check("protected_untouched", [
            memory_id for memory_id, stamp in sorted(protected.items())
            if stamp is not None and (now.get(memory_id) or {}).get("updated_at") != stamp
        ]),
        check("memoir_stored", memoir_problems(expected.get("memoirs") or {}, db)),
    ]
    before = expected.get("before")
    checks.insert(0, {"check": "counts", "result": INFO, "detail": {
        "read": len(run.memories), "before": before, "forgotten": len(forgotten), "updated": len(updated),
        "expected_now": None if before is None else before - len(forgotten), "now": len(now),
    }})
    return checks


def print_checks(checks: List[dict]) -> None:
    for item in checks:
        if item["result"] == INFO:
            detail = " ".join(f"{name}={value}" for name, value in item["detail"].items())
            print(f"check={item['check']} {detail}")
            continue
        line = f"check={item['check']} result={item['result']} bad={len(item['bad'])}"
        if item["bad"]:
            line += " ids=" + ",".join(map(str, item["bad"][:5]))
        print(line)
