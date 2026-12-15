#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ALLOWED = {
    "rewrite": {"op", "id", "content", "absorb", "importance", "keywords", "reason"},
    "edit": {"op", "id", "replacements", "reason"},
    "forget": {"op", "id", "reason"},
    "promote": {"op", "memoir", "concept", "definition", "labels", "reason"},
}
REQUIRED = {
    "rewrite": ("id", "content", "reason"),
    "edit": ("id", "reason"),
    "forget": ("id", "reason"),
    "promote": ("memoir", "concept", "definition", "reason"),
}
IMPORTANCES = ("critical", "high", "medium", "low")
WATCHED = ("topic", "summary", "importance", "updated_at")
STORED = WATCHED + ("created_at", "weight", "access_count", "raw_excerpt")
STATE_FILE = "state.json"
FILE_CHARS = 60_000
PROJECT_PREFIXES = ("context-", "decisions-")
SHARED = "shared"


class DreamError(Exception):
    pass


def icm(*args):
    try:
        result = subprocess.run(["icm", *args], capture_output=True, text=True)
    except FileNotFoundError:
        raise DreamError("icm is not on PATH")
    if result.returncode != 0:
        raise DreamError(f"icm {' '.join(args[:3])} failed: {result.stderr.strip()}")
    return result.stdout


def list_memories(*selector):
    output = icm("--read-only", "list", *selector, "--format", "json").strip()
    try:
        return json.loads(output) if output else []
    except json.JSONDecodeError:
        return []


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise DreamError(f"cannot read {path}: {error}")


def load_state(args):
    state = load_json(Path(args.dir) / STATE_FILE)
    os.environ["ICM_DB"] = state["database"]
    return state["memories"]


def database_path():
    header = json.loads(icm("--read-only", "export").splitlines()[0])
    return Path(header["db_path"]).resolve()


def load_actions(args):
    actions = []
    for path in args.plans:
        plan = load_json(path)
        if not isinstance(plan, dict) or not isinstance(plan.get("actions"), list):
            raise DreamError(f"{path} needs an 'actions' list")
        actions += plan["actions"]
    if not actions:
        raise DreamError("the plan has no actions")
    return actions


def render(memory_id, memory):
    revised = "" if memory["updated_at"] == memory["created_at"] else f" revised={memory['updated_at'][:10]}"
    text = (
        f"## {memory_id}\n"
        f"topic={memory['topic']} created={memory['created_at'][:10]}{revised} "
        f"importance={memory['importance']} weight={memory['weight']:.2f} uses={memory['access_count']}\n"
        f"{memory['summary']}\n"
    )
    if memory.get("raw_excerpt"):
        text += f"raw excerpt: {memory['raw_excerpt']}\n"
    return text


def project_of(topic):
    for prefix in PROJECT_PREFIXES:
        if topic.startswith(prefix) and len(topic) > len(prefix):
            return topic[len(prefix):]
    return SHARED


def group_all_topics(min_group):
    counts = {}
    for memory in list_memories("--all"):
        counts[memory["topic"]] = counts.get(memory["topic"], 0) + 1
    projects = {}
    for topic in sorted(counts):
        projects.setdefault(project_of(topic), []).append(topic)
    groups = {}
    for project, topics in projects.items():
        large = sum(counts[topic] for topic in topics) >= min_group
        groups.setdefault(project if large else SHARED, []).extend(topics)
    return groups


def requested_groups(args):
    if not args.topics:
        return list(group_all_topics(args.min_group).items())
    groups = []
    for argument in args.topics:
        topics = list(dict.fromkeys(filter(None, argument.split(","))))
        projects = {project_of(topic) for topic in topics}
        groups.append((projects.pop() if len(projects) == 1 else SHARED, topics))
    return groups


def unique_name(project, taken):
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", project)
    name, number = base, 2
    while name in taken:
        name, number = f"{base}-{number}", number + 1
    return name


def read(args):
    directory = Path(args.dir)
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("memories-*.md"):
        old.unlink()
    state = {}
    groups = []
    written = 0
    for project, topics in requested_groups(args):
        files = [""]
        counts = {}
        for topic in topics:
            memories = sorted(list_memories("--topic", topic), key=lambda m: m["created_at"])
            counts[topic] = len(memories)
            for memory in memories:
                if memory["id"] in state:
                    raise DreamError(f"topic {topic} is listed in more than one group")
                state[memory["id"]] = {field: memory.get(field) for field in STORED}
                text = render(memory["id"], memory) + "\n"
                if files[-1] and len(files[-1]) + len(text) > FILE_CHARS:
                    files.append("")
                files[-1] += text
        paths = []
        for text in filter(None, files):
            written += 1
            path = directory.resolve() / f"memories-{written:02d}.md"
            path.write_text(text, encoding="utf-8")
            paths.append(str(path))
        name = unique_name(project, {group["name"] for group in groups})
        groups.append({"name": name, "topics": counts, "characters": sum(map(len, files)), "files": paths})
    saved = {"database": str(database_path()), "memories": state}
    (directory / STATE_FILE).write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"groups": groups}, indent=2))


def show(args):
    state = load_state(args)
    unknown = [memory_id for memory_id in args.ids if memory_id not in state]
    if unknown:
        raise DreamError("never read: " + ", ".join(unknown))
    print("\n".join(render(memory_id, state[memory_id]) for memory_id in args.ids))


def removed_ids(action):
    return [action["id"]] if action["op"] == "forget" else action.get("absorb", [])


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


def validate(actions, state):
    problems = []
    seen = set()
    for number, action in enumerate(actions, 1):
        op = action.get("op") if isinstance(action, dict) else None
        if op not in ALLOWED:
            problems.append(f"action {number}: unknown op {op!r}")
            continue
        unknown = set(action) - ALLOWED[op]
        if unknown:
            problems.append(f"action {number}: unexpected fields {sorted(unknown)}")
        invalid = [
            field
            for field in REQUIRED[op]
            if not isinstance(action.get(field), str) or not action[field].strip()
        ]
        if invalid:
            problems.append(f"action {number}: missing or empty {invalid}")
        if action.get("importance", "high") not in IMPORTANCES:
            problems.append(f"action {number}: importance must be one of {IMPORTANCES}")
        for field in ("keywords", "labels"):
            if not isinstance(action.get(field, ""), str):
                problems.append(f"action {number}: {field} must be a comma-separated string")
        absorb = action.get("absorb", [])
        if not isinstance(absorb, list) or not all(isinstance(i, str) for i in absorb):
            problems.append(f"action {number}: absorb must be a list of ids")
            continue
        if "id" in invalid:
            continue
        for memory_id in touched_ids(action):
            if memory_id in seen:
                problems.append(f"action {number}: {memory_id} is used more than once")
            seen.add(memory_id)
            if memory_id not in state:
                problems.append(f"action {number}: {memory_id} was never read")
        if op == "edit" and action["id"] in state:
            try:
                edited(state[action["id"]]["summary"], action.get("replacements"))
            except DreamError as error:
                problems.append(f"action {number}: {error}")
    if problems:
        raise DreamError("invalid plan:\n  " + "\n  ".join(problems))
    current = {memory["id"]: memory for memory in list_memories("--all")}
    changed = [
        memory_id
        for memory_id in sorted(seen)
        if memory_id not in current
        or any(current[memory_id][field] != state[memory_id][field] for field in WATCHED)
    ]
    if changed:
        raise DreamError("changed or deleted since they were read:\n  " + "\n  ".join(changed))
    return actions


def critical_ids(actions, state):
    touched = [memory_id for action in actions for memory_id in touched_ids(action)]
    return [memory_id for memory_id in touched if state[memory_id]["importance"] == "critical"]


def describe(number, action, state):
    target = action.get("id") or f"{action['memoir']}/{action['concept']}"
    lines = [f"[{number}] {action['op']} {target}", f"    reason: {action['reason']}"]
    for memory_id in touched_ids(action):
        memory = state[memory_id]
        if action["op"] == "edit":
            lines.append(f"    ~ {memory_id} ({memory['topic']}, {memory['importance']}), rest unchanged")
            for item in action["replacements"]:
                lines += [f"      - {item['find']}", f"      + {item['replace'] or '(removed)'}"]
            continue
        verb = "-" if memory_id in removed_ids(action) else "~"
        lines.append(
            f"    {verb} {memory_id} ({memory['topic']}, {memory['importance']}): {memory['summary']}"
        )
    after = action.get("content") or action.get("definition")
    if after:
        lines.append(f"    + {after}")
    if action.get("importance"):
        lines.append(f"    importance: {action['importance']}")
    return "\n".join(lines)


def check(args):
    state = load_state(args)
    actions = validate(load_actions(args), state)
    for number, action in enumerate(actions, 1):
        print(describe(number, action, state))
    removed = sum(len(removed_ids(action)) for action in actions)
    counts = {op: sum(action["op"] == op for action in actions) for op in ALLOWED}
    print(
        f"\n{counts['rewrite']} rewritten, {counts['edit']} edited, {counts['promote']} promoted, "
        f"{removed} memories deleted. Nothing has been changed."
    )
    critical = critical_ids(actions, state)
    if critical:
        print("Critical memories affected: " + ", ".join(critical))


def promote(action):
    memoir, concept = action["memoir"], action["concept"]
    try:
        icm("--read-only", "memoir", "show", memoir)
    except DreamError:
        icm("memoir", "create", "--name", memoir)
    common = ("--memoir", memoir, "--name", concept, "--definition", action["definition"])
    try:
        icm("--read-only", "memoir", "inspect", "--memoir", memoir, concept)
    except DreamError:
        labels = ("--labels", action["labels"]) if action.get("labels") else ()
        icm("memoir", "add-concept", *common, *labels)
    else:
        icm("memoir", "refine", *common)


def rewrite(action):
    options = []
    for field in ("importance", "keywords"):
        if action.get(field):
            options += [f"--{field}", action[field]]
    icm("update", action["id"], f"--content={action['content']}", *options)


def backup():
    database = database_path()
    target = database.with_name(f"{database.name}.pre-dream-{datetime.now():%Y%m%d-%H%M%S-%f}")
    icm("backup", "--output", str(target))
    if not target.is_file():
        raise DreamError(f"no backup was written to {target}")
    return database, target


def remove_old_backups(database, keep):
    pattern = re.compile(re.escape(database.name) + r"\.pre-dream-\d{8}-\d{6}-\d{6}")
    backups = sorted(path for path in database.parent.iterdir() if pattern.fullmatch(path.name))
    for old in backups[:-keep]:
        old.unlink()
        print(f"Removed old backup: {old}")


def apply(args):
    state = load_state(args)
    actions = validate(load_actions(args), state)
    critical = critical_ids(actions, state)
    if critical and not args.allow_critical:
        raise DreamError(
            "the plan changes critical memories; pass --allow-critical once the user agrees:\n  "
            + "\n  ".join(critical)
        )
    database, target = backup()
    print(f"Backup: {target}")
    for number, action in enumerate(actions, 1):
        try:
            if action["op"] == "rewrite":
                rewrite(action)
            elif action["op"] == "edit":
                content = edited(state[action["id"]]["summary"], action["replacements"])
                icm("update", action["id"], f"--content={content}")
            elif action["op"] == "promote":
                promote(action)
            for memory_id in removed_ids(action):
                icm("forget", memory_id)
        except DreamError as error:
            raise DreamError(
                f"stopped at action {number} of {len(actions)}, which may be partly applied; "
                f"earlier actions are done: {error}"
            )
        print(f"[{number}] {action['op']} done")
    remove_old_backups(database, args.keep_backups)


def positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main():
    parser = argparse.ArgumentParser(description="Read ICM memories and apply a reviewed plan")
    commands = parser.add_subparsers(dest="command", required=True)
    reader = commands.add_parser("read", help="write memories to files for review")
    reader.add_argument(
        "topics", nargs="*", help="comma-separated topics, one group per argument; default: all, grouped by project"
    )
    reader.add_argument(
        "--min-group", type=positive, default=20, help="smaller projects join the shared group (default: 20)"
    )
    reader.set_defaults(run=read)
    shower = commands.add_parser("show", help="print memories in full")
    shower.add_argument("ids", nargs="+")
    shower.set_defaults(run=show)
    checker = commands.add_parser("check", help="validate plans and print before and after")
    checker.add_argument("plans", nargs="+")
    checker.set_defaults(run=check)
    applier = commands.add_parser("apply", help="back up, then carry out the plans")
    applier.add_argument("plans", nargs="+")
    applier.add_argument("--allow-critical", action="store_true")
    applier.add_argument("--keep-backups", type=positive, default=3)
    applier.set_defaults(run=apply)
    for command in (reader, shower, checker, applier):
        command.add_argument("--dir", required=True)
    args = parser.parse_args()
    try:
        args.run(args)
    except DreamError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
