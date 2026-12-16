import argparse
import json
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

IMPORTANCES = ("critical", "high", "medium", "low")
IMPORTANCE_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}
WATCHED = ("topic", "summary", "importance", "updated_at")
STORED = WATCHED + ("created_at", "weight", "access_count", "raw_excerpt")
STATE_FILE = "state.json"
FLAGGED_FILE = "flagged.txt"
FLAGGED_KIND = "possible secret"
STATE_VERSION = 2
REPORT_FILE = "report.json"
MEMOIR_DIR = "memoirs"
FILE_CHARS = 60_000
PROJECT_PREFIXES = ("context-", "decisions-")
SHARED = "shared"
WITHHELD_EXCERPT = "[withheld]"

_TIME_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?\s*(Z|[+-]\d{2}:?\d{2})?$"
)


class DreamError(Exception):
    code = 1


_extra_options: List[str] = []


@contextmanager
def icm_options(*options: str):
    before = len(_extra_options)
    _extra_options.extend(options)
    try:
        yield
    finally:
        del _extra_options[before:]


def icm(*args: str, db: Optional[str] = None) -> str:
    env = None
    if db is not None:
        env = {**os.environ, "ICM_DB": str(db)}
    try:
        result = subprocess.run(["icm", *args, *_extra_options],capture_output=True, text=True, env=env)
    except FileNotFoundError:
        raise DreamError("icm is not on PATH")
    if result.returncode != 0:
        raise DreamError(f"icm {' '.join(args[:3])} failed: {result.stderr.strip()}")
    return result.stdout


def list_memories(*selector: str, db: Optional[str] = None) -> list:
    output = icm("--read-only", "list", *selector, "--format", "json", db=db).strip()
    try:
        return json.loads(output) if output else []
    except json.JSONDecodeError:
        return []


def count_memories(db: Optional[str] = None) -> int:
    return len(list_memories("--all", db=db))


def database_path(db: Optional[str] = None) -> Path:
    if db is not None:
        return Path(db).resolve()
    lines = icm("--read-only", "export").splitlines()
    if not lines:
        raise DreamError("icm export printed nothing")
    header = json.loads(lines[0])
    return Path(header["db_path"]).resolve()


def load_json(path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise DreamError(f"cannot read {path}: {error}")


def save_json(path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def parse_time(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    match = _TIME_RE.match(text.strip())
    if not match:
        raise DreamError(f"not an ISO date or time: {text!r}")
    year, month, day, hour, minute, second, fraction, zone = match.groups()
    micro = int((fraction or "0")[:6].ljust(6, "0"))
    try:
        stamp = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0), micro)
    except ValueError as error:
        raise DreamError(f"not an ISO date or time: {text!r} ({error})")
    offset = 0
    if zone and zone != "Z":
        digits = zone[1:].replace(":", "")
        offset = (1 if zone[0] == "+" else -1) * (int(digits[:2]) * 60 + int(digits[2:]))
    return stamp.replace(tzinfo=timezone.utc) - timedelta(minutes=offset)


def time_key(text: Optional[str]) -> Optional[tuple]:
    stamp = parse_time(text)
    if stamp is None:
        return None
    fraction = _TIME_RE.match(text.strip()).group(7) or ""
    return stamp.replace(microsecond=0), int(fraction[:9].ljust(9, "0"))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def id_list(text: str) -> List[str]:
    return [item for item in (part.strip() for part in text.split(",")) if item]


def importance_rank(level: Optional[str]) -> int:
    return IMPORTANCE_RANK.get(level or "", 0)


@dataclass
class Run:
    dir: Path
    database: str
    exported_at: str
    since: Optional[str]
    review: bool
    protect: set
    withheld: dict
    memories: dict
    memoirs: dict
    not_secret: set = field(default_factory=set)
    hold_critical: bool = False
    memoir_search: dict = field(default_factory=dict)
    partial: bool = False
    version: int = STATE_VERSION

    @property
    def incremental(self) -> bool:
        return self.since is not None

    def focus_ids(self) -> set:
        return {memory_id for memory_id, memory in self.memories.items() if memory.get("focus", True)}

    def is_protected(self, memory_id) -> Optional[str]:
        if memory_id in self.protect:
            return "protected"
        if memory_id in self.withheld:
            return f"withheld ({self.withheld[memory_id].get('kind', 'secret')})"
        return None

    def is_withheld(self, memory_id) -> bool:
        return memory_id in self.withheld

    def is_critical(self, memory_id) -> bool:
        return self.memories.get(memory_id, {}).get("importance") == "critical"

    def critical_ids(self, ids: Optional[Iterable[str]] = None) -> List[str]:
        chosen = self.memories if ids is None else ids
        return [memory_id for memory_id in chosen if self.is_critical(memory_id)]

    def cover_allowed(self) -> bool:
        return bool(self.memoir_search.get("detected"))

    def memoir_path(self, name: str) -> Path:
        entry = self.memoirs.get(name) or {}
        return Path(self.dir) / entry.get("file", f"{MEMOIR_DIR}/{name}.json")

    def to_json(self) -> dict:
        return {
            "version": self.version,
            "database": self.database,
            "exported_at": self.exported_at,
            "since": self.since,
            "review": self.review,
            "hold_critical": self.hold_critical,
            "protect": sorted(self.protect),
            "not_secret": sorted(self.not_secret),
            "withheld": self.withheld,
            "memoir_search": self.memoir_search,
            "partial": self.partial,
            "memories": self.memories,
            "memoirs": self.memoirs,
        }

    def save(self) -> None:
        save_json(Path(self.dir) / STATE_FILE, self.to_json())


def run_from_json(directory, data: dict) -> Run:
    if not isinstance(data, dict) or "database" not in data or not isinstance(data.get("memories"), dict):
        raise DreamError(f"{Path(directory) / STATE_FILE} is not a dream run state; run read first")
    return Run(
        dir=Path(directory).resolve(),
        database=data["database"],
        exported_at=data.get("exported_at") or "",
        since=data.get("since"),
        review=bool(data.get("review", False)),
        protect=set(data.get("protect") or ()),
        withheld=dict(data.get("withheld") or {}),
        memories=data["memories"],
        memoirs=dict(data.get("memoirs") or {}),
        not_secret=set(data.get("not_secret") or ()),
        hold_critical=bool(data.get("hold_critical", False)),
        memoir_search=dict(data.get("memoir_search") or {}),
        partial=bool(data.get("partial", False)),
        version=int(data.get("version", 1)),
    )


def load_run(dir) -> Run:
    run = run_from_json(dir, load_json(Path(dir) / STATE_FILE))
    flagged = Path(dir) / FLAGGED_FILE
    if flagged.is_file():
        for memory_id in flagged.read_text(encoding="utf-8").split():
            memory = run.memories.get(memory_id)
            if memory is None or memory_id in run.withheld:
                continue
            run.withheld[memory_id] = {"topic": memory.get("topic"), "kind": FLAGGED_KIND}
            memory["withheld"] = FLAGGED_KIND
    return run


def render(id, memory, focus_marker: bool = False, source: Optional[str] = None) -> str:
    updated = memory.get("updated_at") or ""
    created = memory.get("created_at") or ""
    revised = "" if not updated or updated == created else f" revised={updated[:10]}"
    focus = " focus=yes" if focus_marker and memory.get("focus") else ""
    header = (
        f"## {id}\n"
        f"topic={memory.get('topic', '')} created={created[:10]}{revised} "
        f"importance={memory.get('importance', '')} weight={float(memory.get('weight') or 0):.2f} "
        f"uses={memory.get('access_count') or 0}{focus}\n"
    )
    if memory.get("withheld"):
        return header + f"[withheld: looks like it holds a {memory['withheld']}; not shown, never edit it]\n"
    if source:
        header += f"source: {source}\n"
    text = header + f"{memory.get('summary', '')}\n"
    if memory.get("raw_excerpt"):
        text += f"raw excerpt: {memory['raw_excerpt']}\n"
    return text


def project_of(topic: str) -> str:
    for prefix in PROJECT_PREFIXES:
        if topic.startswith(prefix) and len(topic) > len(prefix):
            return topic[len(prefix):]
    return SHARED


def group_topics(counts: Dict[str, int], min_group: int) -> Dict[str, List[str]]:
    projects: Dict[str, List[str]] = {}
    for topic in sorted(counts):
        projects.setdefault(project_of(topic), []).append(topic)
    groups: Dict[str, List[str]] = {}
    for project, topics in projects.items():
        large = sum(counts[topic] for topic in topics) >= min_group
        groups.setdefault(project if large else SHARED, []).extend(topics)
    return groups


def requested_groups(topic_args: List[str], counts: Dict[str, int], min_group: int) -> List[tuple]:
    if not topic_args:
        return list(group_topics(counts, min_group).items())
    groups = []
    for argument in topic_args:
        topics = list(dict.fromkeys(filter(None, argument.split(","))))
        projects = {project_of(topic) for topic in topics}
        groups.append((projects.pop() if len(projects) == 1 else SHARED, topics))
    return groups


def unique_name(project: str, taken: Set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", project)
    name, number = base, 2
    while name in taken:
        name, number = f"{base}-{number}", number + 1
    return name
