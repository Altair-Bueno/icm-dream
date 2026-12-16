import hashlib
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import cover, feedback, history, memoir, plan
from . import report as reporting
from .core import (
    REPORT_FILE, DreamError, icm, icm_options, list_memories, load_json, load_run, positive, save_json,
)
from .server import Updates
from .verify import FAIL, print_checks, verify

LOG_FILE = "apply-log.jsonl"
REHEARSAL_FILE = "rehearsal.db"
REHEARSAL_KEEP = "rehearsal-memoirs"
REPLACED_MEMOIRS = "replaced-memoirs"
COPY_ATTEMPTS = 3
SIDECARS = ("-wal", "-shm", "-journal")
REVIEW_EXIT = 3


class Log:
    def __init__(self, path: Optional[Path], resume: bool):
        self.path = Path(path) if path else None
        self.resume = resume
        self.done = set()
        self.covered: List[dict] = []
        if not resume or self.path is None:
            return
        if not self.path.is_file():
            raise DreamError(f"--resume needs the log of the interrupted apply; {self.path} does not exist")
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("status") == "OK":
                self.remember(entry)

    def remember(self, entry: dict) -> None:
        self.done.add((entry.get("key"), entry.get("step")))
        if entry.get("stage") == "cover" and entry.get("id"):
            name, _, concept = str(entry.get("covered_by", "")).partition("/")
            self.covered.append({"id": entry["id"], "memoir": name, "concept": concept})

    def dry(self) -> "Log":
        copy = Log(None, False)
        copy.done = set(self.done)
        copy.covered = list(self.covered)
        return copy

    def start(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.resume:
            self.path.write_text("", encoding="utf-8")

    def is_done(self, key: str, step: str) -> bool:
        return (key, step) in self.done

    def write(self, **entry) -> None:
        if entry.get("status") == "OK":
            self.remember(entry)
        if self.path is None:
            return
        entry = {"at": datetime.now().isoformat(timespec="seconds"), **entry}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            handle.flush()


def digest(obj) -> str:
    body = obj
    if isinstance(obj, dict):
        body = {name: value for name, value in obj.items() if not str(name).startswith("_")}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def action_steps(action) -> List[str]:
    try:
        op = action["op"]
        steps = {"rewrite": ["update"], "edit": ["update"], "promote": ["promote"], "forget": []}[op]
        return steps + [f"forget:{memory_id}" for memory_id in plan.removed_ids(action)]
    except (KeyError, TypeError):
        return []


def split_resumed(actions: List[dict], log: Log) -> Tuple[List[dict], List[dict], Dict[int, str]]:
    keys = {}
    pending, resumed = [], []
    for index, action in enumerate(actions, 1):
        if not isinstance(action, dict):
            pending.append(action)
            continue
        number = action.get("_n", index)
        keys[number] = digest(action)
        steps = action_steps(action)
        done = [step for step in steps if log.is_done(keys[number], step)]
        if not steps or not done:
            pending.append(action)
            continue
        resumed.append(action)
        for step in steps:
            if step not in done and step.startswith("forget:"):
                pending.append({"op": "forget", "id": step[len("forget:"):], "_n": number,
                                "reason": f"finishes action {number} after a resume"})
    return pending, resumed, keys


def remove_sidecars(path: Path) -> None:
    wal = Path(f"{path}-wal")
    if wal.exists() and wal.stat().st_size:
        return
    for suffix in SIDECARS:
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def note_count(db) -> int:
    return len(list_memories("--all", db=str(db)))


def copy_database(db: str, target: Path) -> int:
    for _ in range(COPY_ATTEMPTS):
        target.unlink(missing_ok=True)
        before = note_count(db)
        icm("backup", f"--output={target}", db=db)
        if not target.is_file():
            raise DreamError(f"no backup was written to {target}")
        copied = note_count(target)
        remove_sidecars(target)
        after = note_count(db)
        if before == copied == after:
            return copied
    target.unlink(missing_ok=True)
    raise DreamError(f"the copy at {target} never matched the live note count (another writer is busy)")


def backup(db: str) -> Tuple[Path, Path]:
    database = Path(db).resolve()
    target = database.with_name(f"{database.name}.pre-dream-{datetime.now():%Y%m%d-%H%M%S-%f}")
    copy_database(str(database), target)
    return database, target


def remove_old_backups(database: Path, keep: int) -> List[str]:
    pattern = re.compile(re.escape(database.name) + r"\.pre-dream-\d{8}-\d{6}-\d{6}")
    backups = sorted(path for path in database.parent.iterdir() if pattern.fullmatch(path.name))
    removed = []
    for old in backups[:-keep]:
        old.unlink()
        for suffix in SIDECARS:
            Path(f"{old}{suffix}").unlink(missing_ok=True)
        removed.append(str(old))
    return removed


def protected_ids(run) -> set:
    return set(run.protect) | set(run.withheld)


def entry_for(action, resumed=False) -> dict:
    target = plan.touched_ids(action) or [f"{action['memoir']}/{action['concept']}"]
    entry = {"n": action["_n"], "op": action["op"], "ids": target}
    if resumed:
        entry["resumed"] = True
    return entry


def apply_action(action, run, db, log: Log, key: str, updates: Updates) -> None:
    op = action["op"]
    if op in ("rewrite", "edit") and not log.is_done(key, "update"):
        if op == "rewrite":
            updates.update(action["id"], action["content"], plan.effective_importance(action, run),
                           action.get("keywords", ""))
        else:
            updates.update(action["id"], plan.planned_edit_text(action, run))
        log.write(stage="plan", key=key, n=action["_n"], step="update", status="OK", id=action["id"])
    elif op == "promote" and not log.is_done(key, "promote"):
        memoir.promote_concept(action, db)
        log.write(stage="plan", key=key, n=action["_n"], step="promote", status="OK",
                  id=f"{action['memoir']}/{action['concept']}")
    for memory_id in plan.removed_ids(action):
        step = f"forget:{memory_id}"
        if log.is_done(key, step):
            continue
        icm("forget", memory_id, db=db)
        log.write(stage="plan", key=key, n=action["_n"], step=step, status="OK", id=memory_id)


def expected_memoirs(specs: List[dict]) -> Dict[str, dict]:
    expected = {}
    for spec in specs:
        entry = expected.setdefault(spec["memoir"], {"concepts": {}, "links": []})
        entry["concepts"].update({concept["name"]: concept["definition"] for concept in spec["concepts"]})
        entry["links"] += [list(link) for link in memoir.spec_links(spec)]
    return expected


def critical_changes(run, actions: List[dict], notes: Dict[str, Optional[str]], covered: List[dict]) -> List[dict]:
    outcome = {}
    for action in actions:
        for memory_id in plan.touched_ids(action):
            outcome[memory_id] = (notes.get(memory_id), action.get("reason", ""))
    for entry in covered:
        outcome[entry["id"]] = (None, f"held by the memoir concept {entry['memoir']}/{entry['concept']}")
    return [{"id": memory_id, "topic": run.memories[memory_id].get("topic"),
             "before": run.memories[memory_id].get("summary"), "after": after, "reason": reason}
            for memory_id, (after, reason) in sorted(outcome.items()) if run.is_critical(memory_id)]


def run_stages(run, validated, memoir_specs, feedback_docs, db, log, resume, keys=None,
               resumed: Iterable[dict] = (), allow_cover: bool = True, hold_critical: bool = False,
               keep_dir=None, warm: bool = True) -> dict:
    log = log if isinstance(log, Log) else Log(log, resume)
    keys = keys or {}
    resumed = list(resumed)
    live = {memory["id"]: memory for memory in list_memories("--all", db=db)}
    every = plan.Validated(run=resumed + list(validated.run), skipped=[], warnings=[])
    notes = plan.after_view(run, every)
    report = {
        "applied": [entry_for(action, resumed=True) for action in resumed],
        "memoirs": [], "covered": list(log.covered), "cover_skipped": [],
        "cover": {"ran": False, "reason": ""},
        "feedback": {"recorded": 0, "skipped": 0},
        "expected": {
            "notes": notes,
            "memoirs": {},
            "protected": {memory_id: (live.get(memory_id) or {}).get("updated_at")
                          for memory_id in sorted(protected_ids(run)) if memory_id in run.memories},
            "before": len(live),
        },
    }
    numbers = {entry["n"] for entry in report["applied"]}
    total = len(validated.run)
    pending = sum(action["op"] in ("rewrite", "edit") for action in validated.run)
    with Updates(db, pending, warm=warm) as updates:
        for index, action in enumerate(validated.run, 1):
            key = keys.get(action["_n"]) or digest(action)
            try:
                apply_action(action, run, db, log, key, updates)
            except DreamError as error:
                log.write(stage="plan", key=key, n=action["_n"], status="FAIL", detail=str(error))
                raise DreamError(f"stopped at action {action['_n']} ({index} of {total}), which may be partly "
                                 f"applied; earlier actions are done: {error}")
            if action["_n"] not in numbers:
                numbers.add(action["_n"])
                report["applied"].append(entry_for(action))
    report["writes"] = updates.writes
    report["writes_note"] = updates.note
    failed = [check for check in verify(run, report, db) if check["result"] == FAIL]
    if failed:
        raise DreamError("the plan actions did not land as planned: " + describe_failures(failed))

    keep = Path(keep_dir) if keep_dir else Path(run.dir) / REPLACED_MEMOIRS
    promoted = {}
    for action in every.run:
        if action["op"] == "promote":
            promoted.setdefault(action["memoir"], set()).add(action["concept"])
    for spec in memoir_specs:
        key = f"memoir:{spec['memoir']}:{digest(spec)}"
        if log.is_done(key, "apply"):
            report["memoirs"].append({"name": spec["memoir"], "mode": "resumed"})
            continue
        result = memoir.apply_spec(spec, run, db, keep, promoted)
        log.write(stage="memoir", key=key, step="apply", status="OK", name=spec["memoir"], mode=result["mode"])
        report["memoirs"].append(result)
    report["expected"]["memoirs"] = expected_memoirs(memoir_specs)

    if not memoir_specs:
        report["cover"]["reason"] = "no memoir specs"
    elif not allow_cover:
        report["cover"]["reason"] = "--no-cover"
    elif not cover.cover_allowed(run):
        report["cover"]["reason"] = "no memoir-search hook or CLAUDE.md line was detected"
    else:
        report["cover"] = {"ran": True, "reason": ""}
    if memoir_specs and report["cover"]["ran"]:
        texts = {memory_id: text for memory_id, text in notes.items() if isinstance(text, str)}
        planned = cover.plan_forgets(memoir_specs, run, db, protected_ids(run),
                                     hold_critical=hold_critical, expected=texts)
        already = {entry["id"] for entry in report["covered"]}
        report["cover_skipped"] = [entry for entry in planned["skipped"] if entry.get("id") not in already]
        for action in planned["actions"]:
            if action["id"] in already:
                continue
            name, _, concept = action["covered_by"].partition("/")
            icm("forget", action["id"], db=db)
            log.write(stage="cover", key="cover", step=f"forget:{action['id']}", status="OK", id=action["id"],
                      covered_by=action["covered_by"])
            report["covered"].append({"id": action["id"], "memoir": name, "concept": concept})
    elif memoir_specs:
        report["cover_skipped"] = [{**claim, "why": report["cover"]["reason"]}
                                   for claim in cover.claims(memoir_specs)]

    for doc in feedback_docs:
        key = f"feedback:{digest(doc)}"
        if log.is_done(key, "record"):
            continue
        result = feedback.apply_feedback(doc, run, db)
        log.write(stage="feedback", key=key, step="record", status="OK",
                  recorded=result.get("recorded", 0), skipped=result.get("skipped", 0))
        for name in ("recorded", "skipped"):
            value = result.get(name, 0)
            report["feedback"][name] += len(value) if isinstance(value, list) else int(value or 0)
    report["critical_changes"] = critical_changes(run, every.run, notes, report["covered"])
    report["critical"] = [entry["id"] for entry in report["critical_changes"]]
    return report


def describe_failures(failed: List[dict]) -> str:
    return "; ".join(f"{check['check']}: {', '.join(map(str, check['bad'][:5]))}" for check in failed)


def rehearse(run, pending, specs, docs, log: Log, keys, resumed, options) -> dict:
    directory = Path(run.dir)
    copy = directory / REHEARSAL_FILE
    keep = directory / REHEARSAL_KEEP
    try:
        copy_database(run.database, copy)
        with icm_options("--no-embeddings"):
            validated = validate(pending, run, str(copy), options["hold_critical"])
            partial = run_stages(run, validated, specs, docs, str(copy), log.dry(), True, keys=keys,
                                 resumed=resumed, allow_cover=options["allow_cover"],
                                 hold_critical=options["hold_critical"], keep_dir=keep, warm=False)
            checks = verify(run, partial, str(copy))
        failed = [check for check in checks if check["result"] == FAIL]
        if failed:
            raise DreamError("verify failed on the copy: " + describe_failures(failed))
        return {"ran": True, "ok": True, "skipped": len(validated.skipped)}
    except DreamError as error:
        raise DreamError(f"rehearsal on a copy failed, so the live database was not changed "
                         f"and no backup was made: {error}")
    finally:
        for path in directory.glob(REHEARSAL_FILE + "*"):
            path.unlink(missing_ok=True)
        shutil.rmtree(keep, ignore_errors=True)


def validate(actions, run, db, hold_critical):
    if not actions:
        return plan.Validated(run=[], skipped=[], warnings=[])
    return plan.validate(actions, run, db, hold_critical=hold_critical)


def check_inputs(specs, docs, run) -> None:
    problems = []
    if specs:
        checked = memoir.check_specs(specs, run, run.database)
        problems += checked.get("errors", [])
    for doc in docs:
        checked = feedback.check_feedback(doc, run, run.database)
        problems += checked.get("errors", [])
    if problems:
        raise DreamError("memoir or feedback files fail their check:\n  " + "\n  ".join(problems))


def review_gate(run, approved: bool) -> None:
    if run.review and not approved:
        error = DreamError("review mode: show the check output to the user and rerun apply with --approve "
                           "once they agree; nothing was changed")
        error.code = REVIEW_EXIT
        raise error


def counts(report: dict, skipped: List[dict], after: int) -> dict:
    applied = report["applied"]
    forgotten = {memory_id for memory_id, text in report["expected"]["notes"].items() if text is None}
    forgotten |= {entry["id"] for entry in report["covered"]}
    return {
        "before": report["expected"]["before"],
        "after": after,
        "rewritten": sum(entry["op"] == "rewrite" for entry in applied),
        "edited": sum(entry["op"] == "edit" for entry in applied),
        "promoted": sum(entry["op"] == "promote" for entry in applied),
        "forgotten": len(forgotten),
        "covered": len(report["covered"]),
        "skipped": len(skipped),
        "drift": sum(entry["status"] == "DRIFT" for entry in skipped),
    }


def gather_inputs(args, run) -> Dict[str, list]:
    given = {"plans": args.plans, "memoir": args.memoir, "feedback": args.feedback, "questions": args.questions}
    if not any(given.values()):
        return plan.accepted_inputs(run)
    return given


def blank_report(run, asked: dict) -> dict:
    return {
        "backup": None, "rehearsal": {"ran": False, "ok": True, "skipped": 0}, "applied": [], "skipped": [],
        "memoirs": [], "covered": [], "cover_skipped": [], "cover": {},
        "feedback": {"recorded": 0, "skipped": 0}, "questions": asked["questions"],
        "unverifiable": asked["unverifiable"], "writes": "", "writes_note": "",
        "warnings": [], "critical": [], "critical_changes": [],
        "withheld": [{"id": memory_id, "topic": info.get("topic"), "kind": info.get("kind")}
                     for memory_id, info in sorted(run.withheld.items())],
        "verify": [], "counts": {}, "removed_backups": [], "history": None, "error": None,
        "expected": {"notes": {}, "memoirs": {}, "protected": {}, "before": 0},
    }


def finish_report(run, report: dict) -> int:
    save_json(Path(run.dir) / REPORT_FILE, report)
    remember_sources(run)
    print(reporting.write_report(run, report), end="")
    return 0


def nothing_to_write(run, asked: dict) -> int:
    report = blank_report(run, asked)
    total = note_count(run.database)
    report["expected"]["before"] = total
    report["counts"] = counts(report, [], total)
    report["history"] = history.record(run, [], backup=history.load_history(run.database).get("backup"),
                                       db=run.database)
    return finish_report(run, report)


def remember_sources(run) -> None:
    try:
        from . import sources
    except ImportError:
        return
    try:
        sources.remember(run)
    except (DreamError, OSError) as error:
        print(f"warning: the sources of these memories were not remembered: {error}", file=sys.stderr)


def earlier_backup(report_path: Path) -> Optional[Path]:
    if not report_path.is_file():
        return None
    previous = load_json(report_path).get("backup")
    if isinstance(previous, str) and Path(previous).is_file():
        return Path(previous)
    return None


def apply(args):
    run = load_run(args.dir)
    db = run.database
    inputs = gather_inputs(args, run)
    hold_critical = bool(args.hold_critical or run.hold_critical)
    options = {"hold_critical": hold_critical, "allow_cover": not args.no_cover}
    actions = plan.load_actions(inputs["plans"])
    asked = plan.load_questions(inputs["questions"])
    specs = [load_json(path) for path in inputs["memoir"]]
    docs = [load_json(path) for path in inputs["feedback"]]
    if not (actions or specs or docs):
        return nothing_to_write(run, asked)
    review_gate(run, args.approve)
    check_inputs(specs, docs, run)
    log = Log(Path(args.log) if args.log else Path(run.dir) / LOG_FILE, args.resume)
    pending, resumed, keys = split_resumed(actions, log)
    validate(pending, run, db, hold_critical)

    rehearsal = rehearse(run, pending, specs, docs, log, keys, resumed, options)
    validated = validate(pending, run, db, hold_critical)
    path = Path(run.dir) / REPORT_FILE
    target = earlier_backup(path) if args.resume else None
    if target is None:
        database, target = backup(db)
        print(f"Backup: {target}", flush=True)
    else:
        database = Path(db).resolve()
        print(f"Backup (taken before the interrupted apply): {target}", flush=True)
    report = {**blank_report(run, asked), "backup": str(target), "rehearsal": rehearsal,
              "skipped": [skip.to_dict() for skip in validated.skipped], "warnings": validated.warnings,
              "critical": sorted(set(validated.critical))}
    log.start()
    try:
        partial = run_stages(run, validated, specs, docs, db, log, args.resume, keys=keys, resumed=resumed,
                             allow_cover=options["allow_cover"], hold_critical=hold_critical)
        report.update(partial)
        report["verify"] = verify(run, report, db)
    except DreamError as error:
        report["error"] = str(error)
        save_json(path, report)
        raise DreamError(f"{error}\nthe live database may be partly changed; the backup is {target} "
                         f"and the log is {log.path}")
    report["counts"] = counts(report, report["skipped"], note_count(db))
    failed = [check for check in report["verify"] if check["result"] == FAIL]
    if failed:
        report["error"] = "verify failed: " + describe_failures(failed)
        save_json(path, report)
        print_checks(report["verify"])
        raise DreamError(f"{report['error']}\nthe backup is {target}; report: {path}")
    report["history"] = history.record(run, history.updated_ids_from_report(report), backup=str(target), db=db)
    report["removed_backups"] = remove_old_backups(database, args.keep_backups)
    return finish_report(run, report)


def verify_command(args):
    run = load_run(args.dir)
    path = Path(run.dir) / REPORT_FILE
    if not path.is_file():
        raise DreamError(f"no {REPORT_FILE} in {args.dir}; run apply first")
    checks = verify(run, load_json(path), run.database)
    print_checks(checks)
    if any(check["result"] == FAIL for check in checks):
        raise DreamError("verify failed")
    return 0


def register(commands):
    applier = commands.add_parser(
        "apply", help="rehearse on a copy, back up, apply plans, memoirs, cover and feedback, then verify")
    applier.add_argument("plans", nargs="*")
    applier.add_argument("--dir", required=True)
    applier.add_argument("--memoir", action="append", default=[], metavar="FILE")
    applier.add_argument("--feedback", action="append", default=[], metavar="FILE")
    applier.add_argument("--questions", action="append", default=[], metavar="FILE",
                         help="open questions for the report; without any file, apply uses the accepted ones")
    applier.add_argument("--approve", action="store_true", help="needed when the run was read with --review")
    applier.add_argument("--hold-critical", action="store_true",
                         help="skip actions that touch critical notes (default: apply and report them)")
    applier.add_argument("--keep-backups", type=positive, default=3, metavar="N",
                         help="dream backups to keep next to the database (default: 3)")
    applier.add_argument("--no-cover", action="store_true", help="never forget notes a memoir covers")
    applier.add_argument("--resume", action="store_true", help="skip work the log records as done")
    applier.add_argument("--log", metavar="PATH", help=f"apply log (default: DIR/{LOG_FILE})")
    applier.set_defaults(run=apply)
    verifier = commands.add_parser("verify", help="re-run the post-apply checks against the live database")
    verifier.add_argument("--dir", required=True)
    verifier.set_defaults(run=verify_command)
