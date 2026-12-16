import os
import shutil
from pathlib import Path
from typing import Dict, List

from .core import FLAGGED_FILE, FLAGGED_KIND, MEMOIR_DIR, REPORT_FILE, STATE_FILE, DreamError, load_json, load_run

REPORT_TEXT = "report.md"
LAST_REPORT = "icm-dream-last-report"
STATUS_TEXT = {
    "DRIFT": "changed by another session after they were read; a later dream picks them up",
    "HELD": "protected or withheld",
    "HELD_CRITICAL": "critical, and this run holds critical memories",
    "RAW_EXCERPT": "would have lost a raw excerpt",
    "SECRET": "the new text matched a secret pattern",
}
MODE_TEXT = {
    "created": "created", "updated": "updated", "rebuilt": "rebuilt", "resumed": "stored before the interruption",
}
DREAM_FILES = (
    "memories-*.md", "after-*.md", "sweep-*.md", "check.txt", "read.json", "groups.json",
    "plan-*.json", "memoir-*.json", "feedback-*.json", "questions-*.json",
    "similar*.json", "sources*.json", "sources*.jsonl", "workflow-args.json", "rehearsal.db*", "*.json.tmp",
    "apply-log.jsonl", FLAGGED_FILE, REPORT_TEXT, REPORT_FILE, STATE_FILE,
)
SCRATCH_FOLDER = "scratch"
DREAM_FOLDERS = (MEMOIR_DIR, "accepted", "replaced-memoirs", "rehearsal-memoirs")


def plural(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def listed(ids) -> str:
    return ", ".join(f"`{item}`" for item in ids)


def quoted(text: str) -> List[str]:
    return [f"> {line}".rstrip() for line in str(text).splitlines()] or [">"]


def counts_section(report: dict) -> List[str]:
    counts = report.get("counts") or {}
    if not counts:
        return []
    if not any(report.get(name) for name in ("backup", "error")):
        return [f"Nothing needed changing. {counts['after']} memories."]
    lines = [
        f"{counts['before']} memories before, {counts['after']} after.", "",
        f"- Merged or rewritten: {counts['rewritten']}",
        f"- Edited: {counts['edited']}",
        f"- Forgotten: {counts['forgotten']}"
        + (f" ({counts['covered']} because a memoir holds everything they said)" if counts.get("covered") else ""),
    ]
    if counts.get("promoted"):
        lines.append(f"- Promoted to a memoir: {counts['promoted']}")
    failed = [check["check"] for check in report.get("verify") or [] if check.get("result") == "FAIL"]
    if failed:
        lines.append(f"- **Checks that failed afterwards:** {', '.join(failed)}")
    elif report.get("verify"):
        lines.append("- Every check afterwards passed.")
    return lines


def skipped_section(report: dict) -> List[str]:
    by_status: Dict[str, List[str]] = {}
    for entry in report.get("skipped") or []:
        by_status.setdefault(entry["status"], []).extend(entry["ids"])
    return [f"- {status}, {STATUS_TEXT.get(status, 'skipped')}: {listed(ids)}" for status, ids in by_status.items()]


def memoir_section(report: dict) -> List[str]:
    lines = []
    for entry in report.get("memoirs") or []:
        line = f"- `{entry['name']}`: {MODE_TEXT.get(entry['mode'], entry['mode'])}"
        if "concepts" in entry:
            line += (f", now {plural(entry['concepts'], 'concept', 'concepts')} "
                     f"({entry.get('added', 0)} added, {entry.get('refined', 0)} refined)")
        lines.append(line)
    if not lines:
        return []
    cover = report.get("cover") or {}
    if not cover.get("ran"):
        lines.append(f"- No memory was forgotten as covered: {cover.get('reason') or 'the step did not run'}.")
        return lines
    for entry in report.get("covered") or []:
        lines.append(f"- Forgotten because `{entry['memoir']}/{entry['concept']}` holds it: `{entry['id']}`")
    for entry in report.get("cover_skipped") or []:
        lines.append(f"- Kept although `{entry.get('memoir')}/{entry.get('concept')}` claims it: "
                     f"`{entry.get('id')}` ({entry.get('why')})")
    return lines


def feedback_section(report: dict) -> List[str]:
    feedback = report.get("feedback") or {}
    recorded, skipped = feedback.get("recorded", 0), feedback.get("skipped", 0)
    if not recorded and not skipped:
        return []
    return [f"{plural(recorded, 'correction', 'corrections')} recorded, {skipped} already there."]


def critical_section(report: dict) -> List[str]:
    lines = []
    for entry in report.get("critical_changes") or []:
        lines += [f"`{entry['id']}` ({entry['topic']})", "", "Before:", "", *quoted(entry["before"]), ""]
        if entry["after"] is None:
            lines += ["After: forgotten, " + (entry.get("reason") or "no reason given"), ""]
        else:
            lines += ["After:", "", *quoted(entry["after"]), ""]
    return lines[:-1]


def withheld_section(report: dict) -> List[str]:
    entries = report.get("withheld") or []
    flagged = [entry for entry in entries if entry.get("kind") == FLAGGED_KIND]
    matched = [entry for entry in entries if entry.get("kind") != FLAGGED_KIND]
    lines = []
    if flagged:
        lines.append("Flagged by a reviewer, please look at these:")
        lines += [f"- `{entry['id']}` in `{entry['topic']}`" for entry in flagged]
    if matched:
        if flagged:
            lines.append("")
        lines.append("Matched a secret pattern, so they were not shown or changed:")
        lines += [f"- `{entry['id']}` in `{entry['topic']}`: {entry['kind']}" for entry in matched]
    return lines


def unverifiable_section(report: dict) -> List[str]:
    return [f"- {listed(entry['ids'])}: {entry['why']}" for entry in report.get("unverifiable") or []]


def backup_section(run, report: dict) -> List[str]:
    target = report.get("backup")
    if not target:
        return []
    lines = [f"- Backup: `{target}`"]
    for old in report.get("removed_backups") or []:
        lines.append(f"- Removed old backup: `{old}`")
    lines += [
        f"- To bring back forgotten memories: `icm --db \"{target}\" export -o old.jsonl`, "
        "then `icm import --from-export old.jsonl`. Memories that still exist are left as they are.",
        f"- To undo everything: close every session that uses ICM and copy the backup over `{run.database}`. "
        "This also loses whatever was stored since.",
    ]
    return lines


def question_section(report: dict) -> List[str]:
    lines = []
    for number, entry in enumerate(report.get("questions") or [], 1):
        lines.append(f"{number}. {entry['question']}")
        if entry.get("checked"):
            lines.append(f"   - Checked: {'; '.join(entry['checked'])}")
        if entry.get("why_user"):
            lines.append(f"   - Why you: {entry['why_user']}")
        if entry.get("ids"):
            lines.append(f"   - Memories: {listed(entry['ids'])}")
    return lines


def next_section(report: dict) -> List[str]:
    if report.get("error"):
        return ["The run stopped early. Fix the cause and run `apply --resume`, or restore the backup."]
    if report.get("questions"):
        return ["Answer the open questions. Keep the dream folder until the answers are applied, then run `finish`."]
    return ["Nothing is waiting for an answer. Run `finish` to delete the dream folder, "
            "which holds copies of the memories."]


def render(run, report: dict) -> str:
    sections = [
        ("Result", counts_section(report)),
        ("Skipped changes", skipped_section(report)),
        ("Memoirs", memoir_section(report)),
        ("Feedback", feedback_section(report)),
        ("Critical memories changed", critical_section(report)),
        ("Possible secrets", withheld_section(report)),
        ("Could not be verified here", unverifiable_section(report)),
        ("Backup and undo", backup_section(run, report)),
        ("Open questions", question_section(report)),
        ("What to do next", next_section(report)),
    ]
    parts = ["# Dream report"]
    if report.get("error"):
        parts.append(f"**The dream did not finish:** {report['error']}")
    parts += [f"## {title}\n\n" + "\n".join(lines) for title, lines in sections if lines]
    return "\n\n".join(parts) + "\n"


def load_report(directory) -> dict:
    path = Path(directory) / REPORT_FILE
    if not path.is_file():
        raise DreamError(f"no {REPORT_FILE} in {directory}; run apply first")
    return load_json(path)


def write_report(run, report: dict) -> str:
    text = render(run, report)
    (Path(run.dir) / REPORT_TEXT).write_text(text, encoding="utf-8")
    return text


def report_command(args):
    run = load_run(args.dir)
    print(write_report(run, load_report(args.dir)), end="")
    return 0


def keep_private(source: Path, target: Path) -> None:
    temporary = target.with_name(target.name + ".tmp")
    temporary.unlink(missing_ok=True)
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(source.read_text(encoding="utf-8"))
    os.replace(temporary, target)


def remove_if_empty(folder: Path) -> None:
    if not any(folder.iterdir()):
        folder.rmdir()


def clear_folder(directory: Path) -> List[str]:
    scratch = directory / SCRATCH_FOLDER
    if scratch.is_dir() and not scratch.is_symlink():
        shutil.rmtree(scratch)
    for name in DREAM_FOLDERS:
        folder = directory / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            if path.is_file():
                path.unlink()
        remove_if_empty(folder)
    for pattern in DREAM_FILES:
        for path in directory.glob(pattern):
            if path.is_file() and not path.is_symlink():
                path.unlink()
    left = sorted(str(path) for path in directory.iterdir())
    if not left:
        directory.rmdir()
    return left


def finish(args):
    run = load_run(args.dir)
    if args.abandon:
        if (Path(run.dir) / REPORT_FILE).is_file():
            raise DreamError("this dream was applied; run finish without --abandon")
        print_left(Path(run.dir))
        return 0
    report = load_report(args.dir)
    if report.get("error"):
        raise DreamError("the apply did not finish, so the folder is kept: " + str(report["error"]))
    questions = report.get("questions") or []
    if questions and not args.drop_questions:
        raise DreamError(f"{plural(len(questions), 'question is', 'questions are')} still open; apply the answers "
                         "first, or use --drop-questions if the user does not want to answer")
    directory = Path(run.dir)
    write_report(run, report)
    parent = Path(run.database).parent
    for name, suffix in ((REPORT_TEXT, ".md"), (REPORT_FILE, ".json")):
        target = parent / f"{LAST_REPORT}{suffix}"
        keep_private(directory / name, target)
        print(f"Kept: {target}")
    print_left(directory)
    return 0


def print_left(directory: Path) -> None:
    left = clear_folder(directory)
    if left:
        print(f"Deleted the dream files. Not written by the dream, so left in {directory}:")
        for path in left:
            print(f"  {path}")
    else:
        print(f"Deleted: {directory}")


def register(commands):
    reporter = commands.add_parser("report", help="print the final report of an applied dream")
    reporter.add_argument("--dir", required=True)
    reporter.set_defaults(run=report_command)
    finisher = commands.add_parser("finish", help="keep the last report and delete the dream folder")
    finisher.add_argument("--dir", required=True)
    finisher.add_argument("--drop-questions", action="store_true",
                          help="finish although questions are open; the kept report still lists them")
    finisher.add_argument("--abandon", action="store_true", help="delete the folder of a dream that was never applied")
    finisher.set_defaults(run=finish)
