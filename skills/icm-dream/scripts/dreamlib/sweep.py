import json
import re
from pathlib import Path
from typing import Dict, List

from . import plan
from .core import FILE_CHARS, load_json, load_run
from .memoir import names_note, src_prefixes
from .patterns import tokens

COMMON = 5
DATE_RE = re.compile(r"\d{4}-\d\d-\d\d")


def dropped_tokens(action, run) -> List[str]:
    if action["op"] == "promote":
        return []
    before = set()
    for memory_id in plan.touched_ids(action):
        before.update(tokens(run.memories[memory_id].get("summary")))
    after = plan.new_text(action, run) or ""
    ids = set(run.memories)
    return sorted(token for token in before
                  if token not in after and token not in ids and not DATE_RE.fullmatch(token))


def change_text(action, run) -> str:
    target = action["id"]
    lines = [f"- {action['op']} {', '.join(plan.touched_ids(action))}: {action['reason']}"]
    if action["op"] == "edit":
        for item in action["replacements"]:
            lines += [f"  was: {item['find']}", f"  now: {item['replace'] or '(removed)'}"]
    elif action["op"] == "rewrite":
        lines += [f"  was: {run.memories[memory_id]['summary']}" for memory_id in plan.touched_ids(action)]
        lines.append(f"  now: {action['content']}")
    else:
        lines.append(f"  forgotten: {run.memories[target]['summary']}")
    return "\n".join(lines)


def stored_concepts(run) -> Dict[tuple, dict]:
    found = {}
    for name in run.memoirs:
        path = run.memoir_path(name)
        if not path.is_file():
            continue
        for concept in load_json(path).get("concepts") or []:
            found[(name, concept["name"])] = concept
    return found


def candidates(actions, run) -> List[dict]:
    concepts = stored_concepts(run)
    held = {key: set(tokens(concept.get("definition"))) for key, concept in concepts.items()}
    uses: Dict[str, int] = {}
    for found in held.values():
        for token in found:
            uses[token] = uses.get(token, 0) + 1
    rows: Dict[tuple, dict] = {}
    for action in actions:
        if action["op"] == "promote":
            continue
        ids = plan.touched_ids(action)
        dropped = {token for token in dropped_tokens(action, run) if uses.get(token, 0) <= COMMON}
        for key, concept in concepts.items():
            cited = names_note(src_prefixes(concept.get("labels")), ids)
            shared = held[key] & dropped
            if not cited and not shared:
                continue
            row = rows.setdefault(key, {"memoir": key[0], "concept": key[1],
                                        "definition": concept.get("definition", ""), "ids": [], "changes": []})
            row["ids"] += [memory_id for memory_id in ids if memory_id not in row["ids"]]
            row["changes"].append((action["_n"], change_text(action, run)))
    return [rows[key] for key in sorted(rows)]


def block(row, shown: set) -> str:
    changes = [f"- change {number}, printed in full above" if number in shown else f"- change {number}: {text[2:]}"
               for number, text in row["changes"]]
    return (f"## {row['memoir']} / {row['concept']}\nmemories: {', '.join(row['ids'])}\n\n"
            f"definition: {row['definition']}\n\nchanges:\n" + "\n".join(changes) + "\n\n")


def write_files(rows, directory: Path) -> List[str]:
    for old in directory.glob("sweep-*.md"):
        old.unlink()
    files = [""]
    shown: set = set()
    for row in rows:
        text = block(row, shown)
        if files[-1] and len(files[-1]) + len(text) > FILE_CHARS:
            files.append("")
            shown = set()
            text = block(row, shown)
        files[-1] += text
        shown.update(number for number, _ in row["changes"])
    written = []
    for number, text in enumerate(filter(None, files), 1):
        path = directory / f"sweep-{number:02d}.md"
        path.write_text(text, encoding="utf-8")
        written.append(str(path.resolve()))
    return written


def sweep(args):
    run = load_run(args.dir)
    paths = args.plans or plan.accepted_inputs(run)["plans"]
    actions = []
    if paths:
        actions = plan.validate(plan.load_actions(paths), run, run.database, run.hold_critical).run
    rows = candidates(actions, run)
    print(json.dumps({"concepts": len(rows), "files": write_files(rows, Path(run.dir))}, indent=2))


def register(commands):
    parser = commands.add_parser(
        "sweep", help="list stored memoir concepts that may still state what the plans correct")
    parser.add_argument("plans", nargs="*", help="default: the accepted plans")
    parser.add_argument("--dir", required=True)
    parser.set_defaults(run=sweep)
