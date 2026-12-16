import json
import os
from pathlib import Path
from typing import Iterable, List, Optional

from .core import DreamError, Run, list_memories, load_json, now_iso, parse_time, save_json, time_key

HISTORY_FILE = "icm-dream-state.json"
HISTORY_VERSION = 1
SEARCH_NEEDLE = "icm memoir search-all"


def history_path(database) -> Path:
    return Path(database).resolve().parent / HISTORY_FILE


def load_history(database) -> dict:
    path = history_path(database)
    if not path.is_file():
        return {}
    data = load_json(path)
    if not isinstance(data, dict):
        raise DreamError(f"{path} is not a dream history file")
    return data


def save_history(database, data: dict) -> Path:
    path = history_path(database)
    save_json(path, {"version": HISTORY_VERSION, **{k: v for k, v in data.items() if k != "version"}})
    return path


def summary(data: dict) -> dict:
    result = {key: value for key, value in data.items() if key != "applied"}
    result["applied_ids"] = len(data.get("applied") or {})
    return result


def focus_since(data: dict, since: Optional[str] = None, full: bool = False) -> Optional[str]:
    if full:
        return None
    if since:
        parse_time(since)
        return since
    last = data.get("last_export_at")
    return last or None


def is_focus(memory: dict, since: Optional[str], applied: Optional[dict] = None) -> bool:
    if since is None:
        return True
    limit = time_key(since)
    created = time_key(memory.get("created_at"))
    updated = time_key(memory.get("updated_at"))
    recent = (created is not None and created > limit) or (updated is not None and updated > limit)
    if not recent:
        return False
    return (applied or {}).get(memory.get("id")) != memory.get("updated_at")


def record(run: Run, updated_ids: Iterable[str], backup: Optional[str] = None, db: Optional[str] = None) -> dict:
    database = db or run.database
    current = {memory["id"]: memory for memory in list_memories("--all", db=database)}
    previous = load_history(database)
    applied = {
        memory_id: current[memory_id]["updated_at"]
        for memory_id in dict.fromkeys(updated_ids)
        if memory_id in current
    }
    data = {
        "last_export_at": run.exported_at,
        "finished_at": now_iso(),
        "backup": str(backup) if backup else None,
        "notes_now": len(current),
        "applied": applied,
    }
    search = run.memoir_search or previous.get("memoir_search")
    if search:
        data["memoir_search"] = search
    save_history(database, data)
    return summary({"version": HISTORY_VERSION, **data})


def updated_ids_from_report(report: dict) -> List[str]:
    ids = []
    for entry in report.get("applied") or ():
        if entry.get("op") in ("rewrite", "edit") and entry.get("ids"):
            ids.append(entry["ids"][0])
    return ids


def claude_dir() -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def detect_memoir_search(base: Optional[Path] = None) -> dict:
    base = Path(base) if base is not None else claude_dir()
    found = []
    settings = base / "settings.json"
    if settings.is_file():
        try:
            hooks = json.loads(settings.read_text(encoding="utf-8")).get("hooks")
        except (OSError, ValueError, AttributeError):
            hooks = None
        if hooks and SEARCH_NEEDLE in json.dumps(hooks):
            found.append(str(settings))
    instructions = base / "CLAUDE.md"
    if instructions.is_file():
        try:
            if SEARCH_NEEDLE in instructions.read_text(encoding="utf-8", errors="replace"):
                found.append(str(instructions))
        except OSError:
            pass
    return {"detected": bool(found), "sources": found, "checked_at": now_iso()}


def remember_memoir_search(database, detection: dict) -> dict:
    data = load_history(database)
    data["memoir_search"] = detection
    save_history(database, data)
    return data
