import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import history, sources
from .core import (
    FLAGGED_FILE,
    FILE_CHARS,
    MEMOIR_DIR,
    REPORT_FILE,
    STATE_FILE,
    STORED,
    WITHHELD_EXCERPT,
    DreamError,
    Run,
    database_path,
    icm,
    id_list,
    list_memories,
    load_json,
    load_run,
    now_iso,
    positive,
    render,
    requested_groups,
    save_json,
    unique_name,
)
from .patterns import secret_kind

TESTED_ICM = "0.11."
ANSWERS = "answers"
READ_FILE = "read.json"
WORKFLOW_FILE = "workflow-args.json"
SCRIPT = Path(__file__).resolve().parents[1] / "dream.py"


def flatten(lists) -> List[str]:
    return list(dict.fromkeys(item for chunk in (lists or ()) for item in chunk))


def matched_kind(memory: dict) -> Optional[str]:
    return secret_kind(memory.get("summary")) or secret_kind(memory.get("raw_excerpt"))


def withheld_kind(memory: dict, not_secret, rulings: Optional[Dict[str, str]] = None) -> Optional[str]:
    if memory["id"] in not_secret:
        return None
    kind = matched_kind(memory)
    return None if kind and (rulings or {}).get(memory["id"]) == kind else kind


def print_compact(result: dict) -> None:
    lines = []
    for key, value in result.items():
        if isinstance(value, list) and value:
            rows = ",\n".join("    " + json.dumps(item, ensure_ascii=False) for item in value)
            lines.append(f"  {json.dumps(key)}: [\n{rows}\n  ]")
        else:
            lines.append(f"  {json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}")
    print("{\n" + ",\n".join(lines) + "\n}")


def pick(by_topic: Dict[str, list], ids: List[str]) -> Dict[str, list]:
    wanted = set(ids)
    chosen = {topic: [memory for memory in memories if memory["id"] in wanted]
              for topic, memories in by_topic.items()}
    missing = wanted - {memory["id"] for memories in chosen.values() for memory in memories}
    if missing:
        raise DreamError("not in the database: " + ", ".join(sorted(missing)))
    return {topic: memories for topic, memories in chosen.items() if memories}


def state_entry(memory: dict, focus: bool, kind: Optional[str]) -> dict:
    entry = {name: memory.get(name) for name in STORED}
    entry["focus"] = focus
    if kind:
        entry["summary_sha256"] = hashlib.sha256((memory.get("summary") or "").encode("utf-8")).hexdigest()
        entry["summary"] = ""
        entry["raw_excerpt"] = WITHHELD_EXCERPT if memory.get("raw_excerpt") else None
        entry["withheld"] = kind
    return entry


def memoir_names(db: str) -> List[str]:
    try:
        output = icm("--read-only", "memoir", "list", db=db)
    except DreamError:
        return []
    lines = output.splitlines()
    header = next((i for i, line in enumerate(lines) if line.startswith("Name") and "Concepts" in line), None)
    if header is None:
        return []
    column = lines[header].index("Concepts")
    names = []
    for line in lines[header + 1:]:
        if not line.strip() or set(line.strip()) == {"-"}:
            continue
        name = None
        if len(line) > column and line[column - 1] == " " and line[column:column + 1].isdigit():
            name = line[:column].strip()
        else:
            match = re.match(r"^(.+?)\s+\d+(?:\s|$)", line)
            if match:
                name = match.group(1).strip()
        if name:
            names.append(name)
    return names


def export_memoirs(directory: Path, db: str) -> Dict[str, dict]:
    target = directory / MEMOIR_DIR
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob("*.json"):
        old.unlink()
    memoirs: Dict[str, dict] = {}
    taken = set()
    for name in memoir_names(db):
        try:
            exported = json.loads(icm("--read-only", "memoir", "export", "-m", name, "-f", "json", db=db))
        except (DreamError, json.JSONDecodeError) as error:
            print(f"warning: cannot export memoir {name}: {error}", file=sys.stderr)
            continue
        safe = unique_name(name, taken)
        taken.add(safe)
        relative = f"{MEMOIR_DIR}/{safe}.json"
        (directory / relative).write_text(json.dumps(exported, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        memoirs[name] = {
            "file": relative,
            "concepts": len(exported.get("concepts") or ()),
            "links": len(exported.get("links") or ()),
        }
    return memoirs


def read(args):
    only = flatten(args.ids)
    if only and (args.topics or args.since or args.full):
        raise DreamError("--ids reads exactly those memories; do not combine it with topics, --since or --full")
    directory = Path(args.dir)
    directory.mkdir(parents=True, exist_ok=True)
    directory = directory.resolve()
    (directory / FLAGGED_FILE).unlink(missing_ok=True)
    (directory / sources.FOUND_FILE).unlink(missing_ok=True)
    for old in directory.glob("memories-*.md"):
        old.unlink()
    database = str(database_path())
    exported_at = now_iso()
    past = history.load_history(database)
    since = None if only else history.focus_since(past, args.since, args.full)
    rulings = history.not_secret_rulings(past)
    applied = past.get("applied") or {}
    not_secret = set(flatten(args.not_secret))
    protect = flatten(args.protect)
    by_topic: Dict[str, list] = {}
    everything = list_memories("--all", db=database)
    for memory in everything:
        by_topic.setdefault(memory["topic"], []).append(memory)
    if only:
        by_topic = pick(by_topic, only)
    matched = {memory["id"]: matched_kind(memory) for memory in everything if memory["id"] in not_secret}
    counts = {topic: len(memories) for topic, memories in by_topic.items()}
    state: Dict[str, dict] = {}
    withheld: Dict[str, dict] = {}
    groups = []
    seen_topics = set()
    ruled = set()
    written = 0
    members: Dict[str, List[str]] = {}
    chosen = [(ANSWERS, sorted(by_topic))] if only else requested_groups(args.topics, counts, args.min_group)
    for project, topics in chosen:
        files = [""]
        ids = []
        topic_counts = {}
        focus_count = 0
        for topic in topics:
            if topic in seen_topics:
                raise DreamError(f"topic {topic} is listed in more than one group")
            seen_topics.add(topic)
            memories = sorted(by_topic.get(topic, []), key=lambda m: m["created_at"])
            flags = [history.is_focus(memory, since, applied) for memory in memories]
            if since is not None and not any(flags):
                continue
            topic_counts[topic] = len(memories)
            for memory, focus in zip(memories, flags):
                kind = withheld_kind(memory, not_secret, rulings)
                entry = state_entry(memory, focus, kind)
                if kind:
                    withheld[memory["id"]] = {"topic": topic, "kind": kind}
                elif rulings.get(memory["id"]):
                    ruled.add(memory["id"])
                state[memory["id"]] = entry
                ids.append(memory["id"])
                focus_count += focus
                text = render(memory["id"], entry, focus_marker=since is not None) + "\n"
                if files[-1] and len(files[-1]) + len(text) > FILE_CHARS:
                    files.append("")
                files[-1] += text
        if not topic_counts and since is not None:
            continue
        paths = []
        for text in filter(None, files):
            written += 1
            path = directory / f"memories-{written:02d}.md"
            path.write_text(text, encoding="utf-8")
            paths.append(str(path))
        name = unique_name(project, {group["name"] for group in groups})
        members[name] = ids
        groups.append({"name": name, "count": len(ids), "topics": topic_counts, "characters": sum(map(len, files)),
                       "focus": focus_count, "files": paths})
    warnings = [f"--protect {memory_id} was not read" for memory_id in protect if memory_id not in state]
    warnings += [f"--not-secret {memory_id} was not read" for memory_id in sorted(not_secret) if memory_id not in state]
    detection = history.detect_memoir_search()
    run = Run(
        dir=directory,
        database=database,
        exported_at=exported_at,
        since=since,
        review=args.review,
        protect=set(protect),
        withheld=withheld,
        memories=state,
        memoirs=export_memoirs(directory, database),
        not_secret=not_secret | ruled,
        hold_critical=args.hold_critical,
        memoir_search=detection,
        partial=bool(only) or bool(set(counts) - seen_topics),
    )
    run.save()
    history.rule_not_secret(database, {memory_id: kind for memory_id, kind in matched.items() if kind})
    traced = sources.collect(everything, database)
    hints = dict(traced)
    for memory_id, entry in state.items():
        named = None if memory_id in hints or memory_id in withheld else sources.text_hint(entry.get("summary"))
        if named:
            hints[memory_id] = named
    save_json(directory / sources.SOURCES_FILE,
              {memory_id: hint for memory_id, hint in hints.items() if memory_id in state})
    save_json(directory / sources.GROUPS_FILE, members)
    workflow_args = {
        "dir": str(directory),
        "script": str(SCRIPT),
        "memoirs": True,
        "feedback": True,
        "groups": [{"name": group["name"], "files": group["files"],
                    "sources": sources.summarize(members[group["name"]], hints)} for group in groups],
    }
    save_json(directory / WORKFLOW_FILE, workflow_args)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    memoirs = [{"name": name, **info} for name, info in run.memoirs.items()]
    result = {
        "groups": groups,
        "database": database,
        "since": since,
        "incremental": since is not None,
        "review": run.review,
        "hold_critical": run.hold_critical,
        "notes": len(state),
        "traced": sum(memory_id in traced for memory_id in state),
        "focus": len(run.focus_ids()) if since is not None else len(state),
        "withheld": [{"id": memory_id, **info} for memory_id, info in withheld.items()],
        "protect": sorted(run.protect),
        "memoirs": len(memoirs),
        "cover": "enabled" if run.cover_allowed() else "disabled: no memoir search hook or CLAUDE.md line found",
        "warnings": warnings,
        "workflow_args": workflow_args,
    }
    save_json(directory / READ_FILE, {**result, "memoirs": memoirs})
    print_compact(result)


def show(args):
    run = load_run(args.dir)
    unknown = [memory_id for memory_id in args.ids if memory_id not in run.memories]
    if unknown:
        raise DreamError("never read: " + ", ".join(unknown))
    hidden = [memory_id for memory_id in args.ids if run.is_withheld(memory_id)]
    if hidden:
        raise DreamError(
            "withheld, never shown: "
            + ", ".join(f"{memory_id} ({run.withheld[memory_id].get('kind')})" for memory_id in hidden)
        )
    hints = sources.hints(args.dir)
    print("\n".join(render(memory_id, run.memories[memory_id], source=hints.get(memory_id, "unknown"))
                    for memory_id in args.ids))


def flag(args):
    run = load_run(args.dir)
    unknown = [memory_id for memory_id in args.ids if memory_id not in run.memories]
    if unknown:
        raise DreamError("never read: " + ", ".join(unknown))
    ruled = [memory_id for memory_id in args.ids if memory_id in run.not_secret]
    flagged = [memory_id for memory_id in args.ids if memory_id not in run.not_secret]
    if flagged:
        with (Path(args.dir) / FLAGGED_FILE).open("a", encoding="utf-8") as handle:
            handle.write("".join(f"{memory_id}\n" for memory_id in flagged))
        print("withheld from now on: " + ", ".join(flagged))
    if ruled:
        print("not withheld, the user ruled they hold no secret: " + ", ".join(ruled))


def ruling(args):
    database = str(database_path())
    ids = flatten(args.not_secret)
    found = {memory["id"]: memory for memory in list_memories("--all", db=database) if memory["id"] in ids}
    missing = [memory_id for memory_id in ids if memory_id not in found]
    if missing:
        raise DreamError("not in the database: " + ", ".join(missing))
    kinds = {memory_id: matched_kind(found[memory_id]) for memory_id in ids}
    history.rule_not_secret(database, {memory_id: kind for memory_id, kind in kinds.items() if kind})
    for memory_id, kind in kinds.items():
        print(f"{memory_id}: {f'not a secret ({kind}), remembered' if kind else 'matches no secret pattern'}")


def icm_version() -> Optional[str]:
    try:
        text = icm("--version").strip()
    except DreamError:
        return None
    return text.split()[-1] if text else None


def dream_backups(database: Path) -> List[dict]:
    if not database.parent.is_dir():
        return []
    prefix = database.name + ".pre-dream-"
    found = []
    for path in sorted(database.parent.iterdir()):
        if path.name.startswith(prefix):
            found.append({"path": str(path), "bytes": path.stat().st_size if path.is_file() else None})
    return found


def state_file(args) -> Optional[Path]:
    if not getattr(args, "dir", None):
        return None
    path = Path(args.dir) / STATE_FILE
    return path if path.is_file() else None


def doctor(args):
    warnings = []
    version = icm_version()
    if version is None:
        raise DreamError("icm is not on PATH or does not run")
    if not version.startswith(TESTED_ICM):
        warnings.append(f"icm {version} is untested; memoir and feedback commands were checked on {TESTED_ICM}x")
    path = state_file(args)
    run = load_run(args.dir) if path else None
    try:
        database = Path(run.database) if run else database_path()
    except DreamError as error:
        raise DreamError(f"cannot find the icm database: {error}")
    exists = database.is_file()
    notes = None
    if exists:
        notes = len(list_memories("--all", db=str(database)))
    else:
        warnings.append(f"{database} does not exist")
    detection = history.detect_memoir_search()
    if exists:
        past = history.remember_memoir_search(database, detection)
    else:
        past = {}
    if run:
        run.memoir_search = detection
        run.save()
    if not detection["detected"]:
        warnings.append(
            "no hook in settings.json and no CLAUDE.md line runs `icm memoir search-all`; "
            "covered notes will not be forgotten"
        )
    result = {
        "icm_version": version,
        "database": str(database),
        "notes": notes,
        "history": history.summary(past) if past.get("last_export_at") else None,
        "memoir_search": detection,
        "cover": "enabled" if detection["detected"] else "disabled",
        "backups": dream_backups(database),
        "warnings": warnings,
    }
    if args.health and exists:
        try:
            result["health"] = icm("--read-only", "health", db=str(database))
        except DreamError as error:
            result["health"] = f"failed: {error}"
    print(json.dumps(result, indent=2, ensure_ascii=False))


def state(args):
    path = state_file(args)
    if args.action == "get":
        database = load_run(args.dir).database if path else str(database_path())
        data = history.load_history(database)
        print(json.dumps(history.summary(data) if data else {}, indent=2, ensure_ascii=False))
        return
    if not path:
        raise DreamError("state set needs --dir with a dream run state")
    run = load_run(args.dir)
    report_path = Path(args.dir) / REPORT_FILE
    if not report_path.is_file():
        raise DreamError(f"no {REPORT_FILE} in {args.dir}; apply first")
    report = load_json(report_path)
    result = history.record(run, history.updated_ids_from_report(report), backup=report.get("backup"))
    print(json.dumps(result, indent=2, ensure_ascii=False))


def register(commands):
    reader = commands.add_parser("read", help="write memories to files for review")
    reader.add_argument(
        "topics", nargs="*", help="comma-separated topics, one group per argument; default: all, grouped by project"
    )
    reader.add_argument(
        "--min-group", type=positive, default=20, help="smaller projects join the shared group (default: 20)"
    )
    scope = reader.add_mutually_exclusive_group()
    scope.add_argument("--since", help="focus on notes created or updated after this ISO time")
    scope.add_argument("--full", action="store_true", help="read everything, ignore the history file")
    reader.add_argument("--review", action="store_true", help="apply then needs --approve")
    reader.add_argument("--hold-critical", action="store_true", help="skip actions that touch critical notes")
    reader.add_argument("--not-secret", type=id_list, action="append", default=[], metavar="ID,...",
                        help="ids the secret check flagged wrongly")
    reader.add_argument("--protect", type=id_list, action="append", default=[], metavar="ID,...",
                        help="ids no action may touch")
    reader.add_argument("--ids", type=id_list, action="append", default=[], metavar="ID,...",
                        help="read only these memories, for example to apply the user's answers")
    reader.add_argument("--dir", required=True)
    reader.set_defaults(run=read)

    shower = commands.add_parser("show", help="print memories in full")
    shower.add_argument("ids", nargs="+")
    shower.add_argument("--dir", required=True)
    shower.set_defaults(run=show)

    flagger = commands.add_parser("flag", help="withhold memories that hold a secret the patterns missed")
    flagger.add_argument("ids", nargs="+")
    flagger.add_argument("--dir", required=True)
    flagger.set_defaults(run=flag)

    ruler = commands.add_parser("ruling", help="remember a user's ruling for every later dream")
    ruler.add_argument("--not-secret", type=id_list, action="append", required=True, metavar="ID,...")
    ruler.set_defaults(run=ruling)

    doctor_parser = commands.add_parser("doctor", help="check icm, the database, history and the memoir search hook")
    doctor_parser.add_argument("--health", action="store_true", help="include icm health")
    doctor_parser.add_argument("--dir")
    doctor_parser.set_defaults(run=doctor)

    state_parser = commands.add_parser("state", help="show or record the cross-run history file")
    state_parser.add_argument("action", choices=("get", "set"))
    state_parser.add_argument("--dir")
    state_parser.set_defaults(run=state)
