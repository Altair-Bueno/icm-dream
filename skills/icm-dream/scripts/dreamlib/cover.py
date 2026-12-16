import json
from typing import Dict, List, Optional

from .core import list_memories, load_json, load_run, save_json
from .memoir import names_note, src_prefixes, stored_memoir
from .patterns import missing_tokens, tokens

NO_HOOK = "no memoir-search hook"


def cover_allowed(run) -> bool:
    if hasattr(run, "cover_allowed"):
        return bool(run.cover_allowed())
    return bool(getattr(run, "hook_detected", False))


def claims(specs: List[dict]) -> List[dict]:
    found = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        for concept in spec.get("concepts") or []:
            if not isinstance(concept, dict):
                continue
            for memory_id in concept.get("covers") or []:
                found.append({"id": memory_id, "memoir": spec.get("memoir"), "concept": concept.get("name")})
    return found


def why_not(claim: dict, run, live: Dict[str, dict], stored: Dict[str, Optional[dict]],
            protected: set, hold_critical: bool, expected: Optional[dict]) -> Optional[str]:
    memory_id = claim["id"]
    read = run.memories.get(memory_id)
    note = live.get(memory_id)
    if read is None:
        return "note was never read"
    if memory_id in protected:
        return "protected"
    held = run.is_protected(memory_id)
    if held:
        return held
    if note is None:
        return "note not in the DB"
    allowed = {read.get("summary")}
    if expected and isinstance(expected.get(memory_id), str):
        allowed.add(expected[memory_id])
    if note.get("summary") not in allowed or note.get("topic") != read.get("topic"):
        return "changed since read"
    if note.get("raw_excerpt"):
        return "has raw_excerpt"
    if note.get("importance") == "critical" and hold_critical:
        return "critical note held"
    if str(note.get("topic", "")).startswith("preferences"):
        return "preferences topic"
    memoir = stored.get(claim["memoir"])
    concept = (memoir or {}).get("concepts", {}).get(claim["concept"])
    if concept is None:
        return "concept not stored in the memoir"
    prefixes = [prefix for prefix in src_prefixes(concept["labels"]) if prefix]
    if not names_note(prefixes, [memory_id]):
        return "concept has no src: label for it"
    toks = tokens(note.get("summary"))
    missing = missing_tokens(toks, concept["definition"])
    if missing:
        return "definition lacks " + " ".join(missing)
    return None


def plan_forgets(specs: List[dict], run, db: str, protected: set,
                 hold_critical: Optional[bool] = None, expected: Optional[dict] = None) -> dict:
    found = claims(specs)
    if not cover_allowed(run):
        skipped, seen = [], set()
        for claim in found:
            if claim["id"] not in seen:
                seen.add(claim["id"])
                skipped.append({**claim, "why": NO_HOOK})
        return {"actions": [], "skipped": skipped}
    if hold_critical is None:
        hold_critical = bool(getattr(run, "hold_critical", False))
    protected = set(protected or ())
    live = {memory["id"]: memory for memory in list_memories("--all", db=db)}
    stored = {}
    for name in {claim["memoir"] for claim in found}:
        stored[name] = stored_memoir(name, db) if isinstance(name, str) and name else None
    by_id: Dict[str, List[dict]] = {}
    for claim in found:
        why = why_not(claim, run, live, stored, protected, hold_critical, expected)
        by_id.setdefault(claim["id"], []).append({**claim, "why": why})
    actions, skipped = [], []
    for memory_id, rows in by_id.items():
        good = next((row for row in rows if row["why"] is None), None)
        if good is None:
            skipped.append(rows[0])
            continue
        actions.append({
            "op": "forget", "id": memory_id,
            "reason": f"covered by memoir {good['memoir']} concept {good['concept']}",
            "covered_by": f"{good['memoir']}/{good['concept']}",
        })
    return {"actions": actions, "skipped": skipped}


def cover(args):
    run = load_run(args.dir)
    specs = [load_json(path) for path in args.specs]
    result = plan_forgets(specs, run, run.database, set(run.protect))
    for row in result["skipped"]:
        print(f"skip {row['id']} memoir={row['memoir']} concept={row['concept']}: {row['why']}")
    for action in result["actions"]:
        print(f"forget {action['id']} ({action['covered_by']})")
    print(f"cover: {len(result['actions'])} would be forgotten, {len(result['skipped'])} skipped. "
          "Nothing has been changed.")
    if args.out:
        save_json(args.out, {"actions": result["actions"]})
        print(f"plan written to {args.out}")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def register(commands):
    parser = commands.add_parser(
        "cover", help="preview which notes the stored memoirs fully cover (never changes the database)")
    parser.add_argument("specs", nargs="+", metavar="MEMOIR_SPEC")
    parser.add_argument("--dry-run", action="store_true", help="accepted for clarity; cover never writes")
    parser.add_argument("--out", metavar="PLAN", help="also write the forget actions as a plan file")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    parser.add_argument("--dir", required=True)
    parser.set_defaults(run=cover)
