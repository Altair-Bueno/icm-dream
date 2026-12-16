import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List

from .core import IMPORTANCE_RANK as RANK
from .core import IMPORTANCES, WATCHED, DreamError, list_memories, load_json, load_run, now_iso, render
from .patterns import missing_tokens, secret_kind, tokens

ALLOWED = {
    "rewrite": {"op", "id", "content", "absorb", "importance", "keywords", "reason"},
    "edit": {"op", "id", "replacements", "reason"},
    "forget": {"op", "id", "reason", "covered_by"},
    "promote": {"op", "memoir", "concept", "definition", "labels", "reason"},
}
REQUIRED = {
    "rewrite": ("id", "content", "reason"),
    "edit": ("id", "reason"),
    "forget": ("id", "reason"),
    "promote": ("memoir", "concept", "definition", "reason"),
}
MIN_TEXT = 20
STATUS_ORDER = ("DRIFT", "HELD", "SECRET", "RAW_EXCERPT", "HELD_CRITICAL")
INTERNAL = {"_n"}


@dataclass
class Skip:
    n: int
    op: str
    ids: List[str]
    status: str
    detail: str

    def to_dict(self):
        return asdict(self)


@dataclass
class Validated:
    run: List[dict]
    skipped: List[Skip]
    warnings: List[str]
    critical: List[str] = field(default_factory=list)
    questions: List[str] = field(default_factory=list)


def load_actions(paths):
    actions = []
    for path in paths:
        plan = load_json(path)
        if not isinstance(plan, dict) or not isinstance(plan.get("actions"), list):
            raise DreamError(f"{path} needs an 'actions' list")
        actions += plan["actions"]
    if paths and not actions:
        raise DreamError("the plan has no actions")
    for number, action in enumerate(actions, 1):
        if isinstance(action, dict):
            action["_n"] = number
    return actions


def load_questions(paths):
    questions = []
    for path in paths:
        plan = load_json(path)
        items = plan.get("questions", []) if isinstance(plan, dict) else []
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise DreamError(f"{path}: questions must be a list of strings")
        questions += items
    return questions


def number_of(action, fallback):
    return action.get("_n", fallback) if isinstance(action, dict) else fallback


def removed_ids(action):
    return [action["id"]] if action["op"] == "forget" else list(action.get("absorb", []))


def touched_ids(action):
    kept = [action["id"]] if action["op"] in ("rewrite", "edit") else []
    return kept + removed_ids(action)


def edited(text, replacements):
    if not isinstance(replacements, list) or not replacements:
        raise DreamError("replacements must be a non-empty list")
    for item in replacements:
        if not isinstance(item, dict) or set(item) != {"find", "replace"}:
            raise DreamError("each replacement needs exactly 'find' and 'replace'")
        if not all(isinstance(value, str) for value in item.values()) or not item["find"]:
            raise DreamError("'find' and 'replace' must be strings, and 'find' not empty")
        if text.count(item["find"]) != 1:
            raise DreamError(f"found {text.count(item['find'])} times instead of once: {item['find'][:80]!r}")
        text = text.replace(item["find"], item["replace"])
    if not text.strip():
        raise DreamError("nothing would be left; use forget")
    return text


def planned_edit_text(action, run):
    return edited(run.memories[action["id"]]["summary"], action.get("replacements"))


def effective_importance(action, run):
    if action["op"] not in ("rewrite", "edit"):
        return action.get("importance", "")
    levels = [run.memories[memory_id].get("importance") for memory_id in touched_ids(action)
              if memory_id in run.memories]
    if action["op"] == "rewrite" and action.get("importance"):
        levels.append(action["importance"])
    levels = [level for level in levels if level in RANK]
    return max(levels, key=RANK.get) if levels else "medium"


def new_text(action, run):
    if action["op"] == "rewrite":
        return action["content"]
    if action["op"] == "edit":
        return planned_edit_text(action, run)
    if action["op"] == "promote":
        return action["definition"]
    return None


def structural_problems(actions, run):
    problems = []
    seen = set()
    incremental = run.since is not None
    focus = run.focus_ids() if incremental else set()
    for index, action in enumerate(actions, 1):
        number = number_of(action, index)
        op = action.get("op") if isinstance(action, dict) else None
        if op not in ALLOWED:
            problems.append(f"action {number}: unknown op {op!r}")
            continue
        unknown = set(action) - ALLOWED[op] - INTERNAL
        if unknown:
            problems.append(f"action {number}: unexpected fields {sorted(unknown)}")
        invalid = [name for name in REQUIRED[op]
                   if not isinstance(action.get(name), str) or not action[name].strip()]
        if invalid:
            problems.append(f"action {number}: missing or empty {invalid}")
        if action.get("importance", "high") not in IMPORTANCES:
            problems.append(f"action {number}: importance must be one of {IMPORTANCES}")
        for name in ("keywords", "labels", "covered_by"):
            if not isinstance(action.get(name, ""), str):
                problems.append(f"action {number}: {name} must be a string")
        absorb = action.get("absorb", [])
        if not isinstance(absorb, list) or not all(isinstance(item, str) for item in absorb):
            problems.append(f"action {number}: absorb must be a list of ids")
            continue
        if op == "rewrite" and "content" not in invalid and len(action["content"].strip()) < MIN_TEXT:
            problems.append(f"action {number}: content is shorter than {MIN_TEXT} characters")
        if "id" in invalid:
            continue
        ids = touched_ids(action)
        for memory_id in ids:
            if memory_id in seen:
                problems.append(f"action {number}: {memory_id} is used more than once")
            seen.add(memory_id)
            if memory_id not in run.memories:
                problems.append(f"action {number}: {memory_id} was never read")
        if incremental and ids and not any(memory_id in focus for memory_id in ids):
            problems.append(f"action {number}: touches no note changed since {run.since}; "
                            "read with --full to change older notes")
        if op == "edit" and action["id"] in run.memories and action["id"] not in run.withheld:
            try:
                planned_edit_text(action, run)
            except DreamError as error:
                problems.append(f"action {number}: {error}")
    return problems


def drifted(run, ids, db):
    current = {memory["id"]: memory for memory in list_memories("--all", db=db)}
    changed = {}
    for memory_id in ids:
        if memory_id not in current:
            changed[memory_id] = "deleted since it was read"
            continue
        fields = [name for name in WATCHED
                  if not (name == "summary" and memory_id in run.withheld)
                  and current[memory_id].get(name) != run.memories[memory_id].get(name)]
        if fields:
            changed[memory_id] = "changed since it was read: " + ",".join(fields)
    return changed


def reasons_for(action, run, changed, hold_critical):
    found = []
    ids = touched_ids(action)
    for memory_id in ids:
        if memory_id in changed:
            found.append(("DRIFT", f"{memory_id} {changed[memory_id]}"))
    for memory_id in ids:
        reason = run.is_protected(memory_id)
        if reason:
            found.append(("HELD", f"{memory_id} is {reason}"))
    if not found and not any(memory_id in run.not_secret for memory_id in ids):
        text = new_text(action, run)
        kind = secret_kind(text) if text else None
        if kind:
            found.append(("SECRET", f"new text matches a secret pattern ({kind})"))
    for memory_id in removed_ids(action):
        if memory_id in run.memories and run.memories[memory_id].get("raw_excerpt"):
            found.append(("RAW_EXCERPT", f"{memory_id} has a raw excerpt that would be lost"))
    critical = [memory_id for memory_id in ids
                if run.memories.get(memory_id, {}).get("importance") == "critical"]
    if critical and hold_critical:
        found.append(("HELD_CRITICAL", "critical: " + ",".join(critical)))
    return found, critical


def audit(action, run):
    if action["op"] not in ("rewrite", "edit"):
        return []
    original = "\n".join(run.memories[memory_id]["summary"] or "" for memory_id in touched_ids(action))
    return missing_tokens(tokens(original), new_text(action, run))


def warnings_for(action, run):
    number = action["_n"]
    found = []
    if action["op"] == "rewrite":
        topics = sorted({run.memories[memory_id]["topic"] for memory_id in touched_ids(action)})
        if len(topics) > 1:
            found.append(f"action {number}: merge spans topics {','.join(topics)}; "
                         f"{action['id']} keeps topic {run.memories[action['id']]['topic']}")
        wanted = action.get("importance")
        best = effective_importance(action, run)
        if wanted and wanted != best:
            found.append(f"action {number}: importance {wanted} raised to {best} (never lowered)")
    if action["op"] == "rewrite":
        memory = run.memories[action["id"]]
        if memory.get("updated_at") and memory.get("updated_at") != memory.get("created_at"):
            found.append(f"action {number}: {action['id']} is marked revised "
                         f"({memory['updated_at'][:10]}); rewrite it again only for a stronger reason")
    verb = "merge" if action.get("absorb") else action["op"]
    for token in audit(action, run):
        found.append(f"action {number}: {verb} drops token {token}")
    return found


def validate(actions, run, db, hold_critical=False):
    for index, action in enumerate(actions, 1):
        if isinstance(action, dict):
            action.setdefault("_n", index)
    problems = structural_problems(actions, run)
    if problems:
        raise DreamError("invalid plan:\n  " + "\n  ".join(problems))
    ids = [memory_id for action in actions for memory_id in touched_ids(action)]
    changed = drifted(run, ids, db) if ids else {}
    result = Validated(run=[], skipped=[], warnings=[])
    for action in actions:
        found, critical = reasons_for(action, run, changed, hold_critical)
        if found:
            status = min((status for status, _ in found), key=STATUS_ORDER.index)
            result.skipped.append(Skip(action["_n"], action["op"], touched_ids(action), status,
                                       "; ".join(detail for _, detail in found)))
            continue
        result.run.append(action)
        result.critical += critical
        result.warnings += warnings_for(action, run)
    return result


def after_memories(run, validated):
    stamp = now_iso()
    after = {}
    for action in validated.run:
        for memory_id in removed_ids(action):
            after[memory_id] = None
        if action["op"] in ("rewrite", "edit"):
            memory = dict(run.memories[action["id"]])
            memory["summary"] = new_text(action, run)
            memory["importance"] = effective_importance(action, run)
            memory["updated_at"] = stamp
            after[action["id"]] = memory
    return after


def after_view(run, validated):
    return {memory_id: memory and memory["summary"]
            for memory_id, memory in after_memories(run, validated).items()}


def withheld_text(memory_id, run):
    entry = run.withheld.get(memory_id)
    kind = entry.get("kind", "secret") if isinstance(entry, dict) else "secret"
    return f"(withheld: matches a secret pattern, {kind})"


def describe(action, run):
    number = action.get("_n", "?")
    target = action.get("id") or f"{action['memoir']}/{action['concept']}"
    lines = [f"[{number}] {action['op']} {target}", f"    reason: {action['reason']}"]
    for memory_id in touched_ids(action):
        memory = run.memories[memory_id]
        summary = withheld_text(memory_id, run) if memory_id in run.withheld else memory["summary"]
        if action["op"] == "edit":
            lines.append(f"    ~ {memory_id} ({memory['topic']}, {memory['importance']}), rest unchanged")
            for item in action["replacements"]:
                lines += [f"      - {item['find']}", f"      + {item['replace'] or '(removed)'}"]
            continue
        verb = "-" if memory_id in removed_ids(action) else "~"
        lines.append(f"    {verb} {memory_id} ({memory['topic']}, {memory['importance']}): {summary}")
    after = action.get("content") or action.get("definition")
    if after:
        lines.append(f"    + {after}")
    if action["op"] == "rewrite":
        lines.append(f"    importance: {effective_importance(action, run)}")
    if action.get("covered_by"):
        lines.append(f"    covered by: {action['covered_by']}")
    return "\n".join(lines)


HEADER = re.compile(r"^## (\S+)\s*$")


def split_blocks(text, known):
    blocks = []
    for line in text.splitlines(keepends=True):
        match = HEADER.match(line)
        match = match if match and match.group(1) in known else None
        if match or not blocks:
            blocks.append([match.group(1) if match else None, line])
        else:
            blocks[-1][1] += line
    return blocks


def emit_after(run, validated):
    directory = Path(run.dir)
    for old in directory.glob("after-*.md"):
        old.unlink()
    after = after_memories(run, validated)
    written = []
    for source in sorted(directory.glob("memories-*.md")):
        parts = []
        for memory_id, block in split_blocks(source.read_text(encoding="utf-8"), run.memories):
            if memory_id not in after:
                parts.append(block)
            elif after[memory_id] is not None:
                parts.append(render(memory_id, after[memory_id]) + "\n")
        target = directory / source.name.replace("memories-", "after-", 1)
        target.write_text("".join(parts), encoding="utf-8")
        written.append(str(target.resolve()))
    return written


def load_docs(paths):
    return [load_json(path) for path in paths]


def print_list(title, items):
    if items:
        print(title)
        for item in items:
            print(f"  {item}")


def check_memoirs(paths, run):
    try:
        from . import memoir
    except ImportError as error:
        print(f"warning: memoir checks unavailable ({error})", file=sys.stderr)
        return 0
    result = memoir.check_specs(load_docs(paths), run, run.database)
    print(f"\nMemoir specs: {', '.join(map(str, paths))}")
    print_list("Errors:", result.get("errors", []))
    print_list("Warnings:", result.get("warnings", []))
    if result.get("rebuild_required"):
        print("Rebuild required: " + ", ".join(result["rebuild_required"]))
    if result.get("stats"):
        print("Stats: " + str(result["stats"]))
    return len(result.get("errors", []))


def check_feedbacks(paths, run):
    try:
        from . import feedback
    except ImportError as error:
        print(f"warning: feedback checks unavailable ({error})", file=sys.stderr)
        return 0
    errors = 0
    for path in paths:
        result = feedback.check_feedback(load_json(path), run, run.database)
        print(f"\nFeedback: {path}")
        print_list("Errors:", result.get("errors", []))
        print_list("Warnings:", result.get("warnings", []))
        print_list("Already recorded:", result.get("already_recorded", []))
        if result.get("stats"):
            print("Stats: " + str(result["stats"]))
        errors += len(result.get("errors", []))
    return errors


def summary_line(validated):
    counts = {op: sum(action["op"] == op for action in validated.run) for op in ALLOWED}
    removed = sum(len(removed_ids(action)) for action in validated.run)
    return (f"{counts['rewrite']} rewritten, {counts['edit']} edited, {counts['promote']} promoted, "
            f"{removed} memories deleted, {len(validated.skipped)} actions skipped. "
            "Nothing has been changed.")


def check(args):
    if not (args.plans or args.memoir or args.feedback):
        raise DreamError("give at least one plan, --memoir or --feedback file")
    run = load_run(args.dir)
    actions = load_actions(args.plans)
    validated = validate(actions, run, run.database, hold_critical=args.hold_critical or run.hold_critical)
    validated.questions = load_questions(args.plans)
    for action in validated.run:
        print(describe(action, run))
    if args.plans:
        print_list("\nSkipped:", [f"[{skip.n}] {skip.op} {','.join(skip.ids)}: {skip.status} {skip.detail}"
                                  for skip in validated.skipped])
        print_list("\nWarnings:", validated.warnings)
        print(f"\n{summary_line(validated)}")
        if validated.critical:
            print("Critical memories affected: " + ", ".join(validated.critical))
        print_list("Questions:", validated.questions)
    if args.emit_after:
        print_list("\nAfter files:", emit_after(run, validated))
    errors = 0
    if args.memoir:
        errors += check_memoirs(args.memoir, run)
    if args.feedback:
        errors += check_feedbacks(args.feedback, run)
    if errors:
        raise DreamError(f"{errors} errors in memoir or feedback files")


def register(commands):
    checker = commands.add_parser("check", help="validate plans, memoir specs and feedback; print before and after")
    checker.add_argument("plans", nargs="*")
    checker.add_argument("--dir", required=True)
    checker.add_argument("--memoir", action="append", default=[], metavar="FILE")
    checker.add_argument("--feedback", action="append", default=[], metavar="FILE")
    checker.add_argument("--emit-after", action="store_true", help="write after-NN.md with notes as they will be")
    checker.add_argument("--hold-critical", action="store_true",
                         help="skip actions touching critical notes (status HELD_CRITICAL)")
    checker.set_defaults(run=check)
    return checker
