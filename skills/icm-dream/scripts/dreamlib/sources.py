import json
import os
import re
import shutil
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

from . import history
from .core import DreamError, load_json, load_run, now_iso, parse_time, save_json
from .patterns import secret_kind

CACHE_FILE = "icm-dream-sources.json"
CACHE_VERSION = 1
SOURCES_FILE = "sources.json"
FOUND_FILE = "sources-found.jsonl"
GROUPS_FILE = "groups.json"
TOLD = "told by the user"
NAMED = "its text names "
MAX_CALLS = 40
MAX_HINT = 200
MAX_FOUND = 300
SCAN_MARGIN = 120

STORED_RE = re.compile(r"Stored(?: memory)?: *([A-Za-z0-9_-]+)")
STORE_COMMAND_RE = re.compile(r"\bicm\b.*\b(?:store|remember)\b", re.DOTALL)
PATH_RE = re.compile(r"(?<![\w:/.])(?:~|/)[\w.@+-]*(?:/[\w.@+-]+)+")
URL_RE = re.compile(r"https?://[^\s'\"<>)]+")
QUOTED_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
COMMAND_RE = re.compile(r"[a-z][a-z0-9_.+-]{0,19}")
ASSIGN_RE = re.compile(r"[A-Za-z_]\w*=\S*")

PATH_KEYS = ("file_path", "notebook_path", "path")
PLACE_PARAMS = ("project_id", "projectKey", "repo")
HOUSEKEEPING = {
    "StructuredOutput", "ToolSearch", "Agent", "Workflow", "Skill", "advisor", "SendMessage", "TodoWrite",
    "Monitor", "ListAgents", "ScheduleWakeup", "EnterPlanMode", "ExitPlanMode",
}
WRAPPERS = {"sudo", "env", "time", "timeout", "nohup", "command", "exec", "xargs"}
PLUMBING = {
    "awk", "basename", "bash", "cat", "cd", "chmod", "cp", "cut", "date", "diff", "dirname", "do", "done", "echo", "else",
    "export", "fd", "fi", "file", "find", "for", "grep", "head", "icm", "id", "if", "jq", "kill", "ln", "ls", "mkdir",
    "mktemp", "mv", "nproc", "paste", "printf", "ps", "pwd", "read", "realpath", "rg", "rm", "sed", "set", "sh", "sleep", "sort",
    "source", "stat", "tail", "tee", "test", "then", "touch", "tr", "tree", "true", "uniq", "wait", "wc", "which",
    "while", "zsh",
}
SKIPPED_PLACES = ("/scratchpad", "/tool-results", "/.claude/", "/dev/", "/proc/")


def short(path: Path) -> str:
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


@lru_cache(maxsize=None)
def git_root(folder: str) -> Optional[str]:
    path = Path(folder)
    try:
        for candidate in (path, *path.parents):
            if (candidate / ".git").exists():
                return str(candidate)
    except OSError:
        pass
    return None


@lru_cache(maxsize=None)
def place_of(text: str, is_file: bool) -> Optional[str]:
    path = Path(os.path.normpath(os.path.expanduser(text)))
    if not path.is_absolute() or any(part in f"{path}/" for part in SKIPPED_PLACES):
        return None
    folder = path.parent if is_file else path
    place = Path(git_root(str(folder)) or folder)
    return None if place == Path(place.anchor) else short(place)


@lru_cache(maxsize=None)
def installed(name: str) -> bool:
    return shutil.which(name) is not None


def host_of(url) -> Optional[str]:
    try:
        return urlsplit(str(url)).hostname
    except ValueError:
        return None


def command_names(command: str) -> List[str]:
    text = QUOTED_RE.sub(" ", command.split("<<", 1)[0])
    names = []
    for piece in re.split(r"[;|&\n()]+", text):
        for word in piece.split():
            if ASSIGN_RE.fullmatch(word) or word in WRAPPERS:
                continue
            if COMMAND_RE.fullmatch(word) and word not in PLUMBING and installed(word):
                names.append(word)
            break
    return names


def is_housekeeping(name: str) -> bool:
    return name in HOUSEKEEPING or name.startswith(("Task", "Cron")) or name.startswith("mcp__icm")


def is_store(name: str, given: dict) -> bool:
    if name == "Bash":
        return bool(STORE_COMMAND_RE.search(str(given.get("command", ""))))
    return name.startswith("mcp__") and name.endswith("icm_memory_store")


def describe_call(name: str, given: dict, cwd: Optional[str]) -> List[tuple]:
    if name == "AskUserQuestion":
        return [("told", "")]
    found = []
    if name.startswith("mcp__"):
        server, _, tool = name[len("mcp__"):].partition("__")
        server = re.sub(r"^claude_ai_", "", server).replace("_", " ")
        if "icm" in server.lower().split():
            return []
        found.append(("connector", (server, tool)))
        for key in PLACE_PARAMS:
            value = given.get(key)
            if isinstance(value, (str, int)) and len(str(value)) <= 60:
                found.append(("param", (server, f"{key}={value}")))
    elif name == "Bash":
        command = str(given.get("command", ""))
        names = command_names(command)
        if not names and re.match(r"\s*icm\b", command):
            return []
        found += [("command", item) for item in names]
        places = {place_of(text, False) for text in PATH_RE.findall(command)
                  if git_root(os.path.normpath(os.path.expanduser(text)))}
        if cwd and not places:
            places.add(place_of(cwd, False))
        found += [("place", place) for place in sorted(filter(None, places))]
        found += [("host", host_of(url)) for url in URL_RE.findall(command)]
    elif name == "WebSearch":
        found.append(("host", "web search"))
    else:
        for key in PATH_KEYS:
            if isinstance(given.get(key), str):
                found.append(("place", place_of(given[key], key != "path")))
                break
    if isinstance(given.get("url"), str):
        found.append(("host", host_of(given["url"])))
    return [(kind, value) for kind, value in found if value]


def top(counter: Counter, limit: int) -> List[str]:
    return [str(value) for value, _ in counter.most_common(limit)]


def hint_for(calls: List[tuple]) -> Optional[str]:
    kinds: Dict[str, Counter] = {}
    for name, given, cwd in reversed(calls[-MAX_CALLS:]):
        for kind, value in describe_call(name, given, cwd):
            kinds.setdefault(kind, Counter())[value] += 1
    parts = []
    if "told" in kinds:
        parts.append(TOLD)
    if "place" in kinds:
        parts.append("files in " + ", ".join(top(kinds["place"], 3)))
    servers: Dict[str, List[str]] = {}
    for server, tool in [value for value, _ in kinds.get("connector", Counter()).most_common()]:
        servers.setdefault(server, []).append(tool)
    for server, tools in list(servers.items())[:3]:
        params = [param for (owner, param), _ in kinds.get("param", Counter()).most_common() if owner == server]
        parts.append(f"connector {server} ({', '.join(tools[:2] + params[:2])})")
    if "host" in kinds:
        parts.append("web " + ", ".join(top(kinds["host"], 3)))
    if "command" in kinds:
        parts.append("ran " + ", ".join(top(kinds["command"], 4)))
    text = ""
    for part in parts:
        if secret_kind(part):
            continue
        joined = f"{text}; {part}" if text else part
        if len(joined) <= MAX_HINT:
            text = joined
    return text or None


def result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    return ""


def user_spoke(entry: dict) -> bool:
    if entry.get("type") != "user" or entry.get("isMeta"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "text" for block in content)


def scan_file(path: Path, wanted: set) -> Dict[str, str]:
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    if b"Stored" not in data:
        return {}
    found: Dict[str, str] = {}
    calls: List[tuple] = []
    last: List[tuple] = []
    spoke = False
    stores = set()
    for line in data.splitlines():
        if b'"tool_use"' not in line and b'"user"' not in line:
            continue
        if b'"tool_result"' in line and b"Stored" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if user_spoke(entry):
            spoke = True
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = str(block.get("name", ""))
                given = block.get("input") if isinstance(block.get("input"), dict) else {}
                if is_store(name, given):
                    stores.add(block.get("id"))
                elif not is_housekeeping(name):
                    calls.append((name, given, entry.get("cwd")))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in stores:
                ids = [item for item in STORED_RE.findall(result_text(block)) if item in wanted]
                if not ids:
                    continue
                if not calls and not spoke:
                    calls = last
                hint = hint_for(calls) or TOLD
                for memory_id in ids:
                    found.setdefault(memory_id, hint)
                last, calls, spoke = calls, [], False
    return found


def text_hint(text: Optional[str]) -> Optional[str]:
    text = text or ""
    places: Counter = Counter()
    home = Path.home()
    for item in PATH_RE.findall(text):
        path = Path(os.path.normpath(os.path.expanduser(item)))
        root = git_root(str(path))
        try:
            known = root or (home in path.parents and path.exists())
        except OSError:
            continue
        place = place_of(item, not root and path.is_file()) if known else None
        if place:
            places[place] += 1
    for url in URL_RE.findall(text):
        host = host_of(url)
        if host:
            places[host] += 1
    hint = NAMED + ", ".join(top(places, 3))
    return hint if places and len(hint) <= MAX_HINT and not secret_kind(hint) else None


def cache_path(database) -> Path:
    return Path(database).resolve().parent / CACHE_FILE


def load_cache(database) -> dict:
    path = cache_path(database)
    empty = {"scanned_at": None, "sources": {}, "missed": []}
    if not path.is_file():
        return empty
    try:
        data = load_json(path)
    except DreamError:
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
        return empty
    return {**empty, **data}


def save_cache(database, data: dict) -> None:
    save_json(cache_path(database), {**data, "version": CACHE_VERSION})


def seconds(text: Optional[str]) -> Optional[float]:
    try:
        stamp = parse_time(text)
    except DreamError:
        return None
    return stamp.timestamp() if stamp else None


def transcripts(since: Optional[float]) -> List[Path]:
    base = history.claude_dir() / "projects"
    found = []
    for folder, _, names in os.walk(base):
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            path = Path(folder, name)
            try:
                modified = path.stat().st_mtime
            except OSError:
                continue
            if since is None or modified >= since - SCAN_MARGIN:
                found.append((modified, path))
    return [path for _, path in sorted(found)]


def collect(memories: Iterable[dict], database) -> Dict[str, str]:
    memories = list(memories)
    cache = load_cache(database)
    sources = cache["sources"]
    missed = set(cache.get("missed") or ())
    scanned = seconds(cache.get("scanned_at"))
    unknown = [memory for memory in memories if memory["id"] not in sources]
    if unknown:
        started = now_iso()
        unseen = [memory for memory in unknown if memory["id"] not in missed]
        older = scanned is None or any((seconds(memory.get("created_at")) or 0) < scanned for memory in unseen)
        wanted = {memory["id"] for memory in unknown}
        for path in transcripts(None if older else scanned):
            for memory_id, hint in scan_file(path, wanted).items():
                sources.setdefault(memory_id, {"hint": hint, "how": "session"})
            wanted -= set(sources)
            if not wanted:
                break
        missed |= wanted
        cache.update(scanned_at=started, sources=sources, missed=sorted(missed - set(sources)))
        save_cache(database, cache)
    return {memory["id"]: sources[memory["id"]]["hint"] for memory in memories
            if isinstance(sources.get(memory["id"]), dict) and sources[memory["id"]].get("hint")}


def found_sources(run_dir) -> Dict[str, str]:
    path = Path(run_dir) / FOUND_FILE
    found: Dict[str, str] = {}
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("hint"), str):
            found.update({memory_id: entry["hint"] for memory_id in entry.get("ids") or ()})
    return found


def hints(run_dir) -> Dict[str, str]:
    path = Path(run_dir) / SOURCES_FILE
    known = load_json(path) if path.is_file() else {}
    return {**(known if isinstance(known, dict) else {}), **found_sources(run_dir)}


def atoms(hint: str) -> List[str]:
    found = []
    for part in hint.split("; "):
        if part.startswith("connector "):
            found.append(part.partition(" (")[0])
            continue
        prefix = next((item for item in ("files in ", NAMED, "web ", "ran ") if part.startswith(item)), None)
        if prefix is None:
            found.append(part)
        else:
            found += [prefix + item for item in part[len(prefix):].split(", ")]
    return found


def summarize(ids: Iterable[str], known: Dict[str, str], limit: int = 6) -> List[str]:
    counts: Counter = Counter()
    for memory_id in ids:
        if memory_id in known:
            counts.update(dict.fromkeys(atoms(known[memory_id]), 1))
    return [f"{atom} ({count} {'memory' if count == 1 else 'memories'})"
            for atom, count in counts.most_common(limit)]


def group_ids(run_dir, name: str) -> List[str]:
    path = Path(run_dir) / GROUPS_FILE
    groups = load_json(path) if path.is_file() else {}
    if name not in groups:
        raise DreamError(f"no group named {name} in {run_dir}; known: {', '.join(sorted(groups)) or 'none'}")
    return groups[name]


def add(run, ids: List[str], text: str) -> None:
    text = " ".join(text.split())
    if not text or len(text) > MAX_FOUND:
        raise DreamError(f"a source must be 1 to {MAX_FOUND} characters")
    if secret_kind(text):
        raise DreamError("the source text matches a secret pattern; name the place, not its credentials")
    line = json.dumps({"ids": ids, "hint": text, "at": now_iso()}, ensure_ascii=False) + "\n"
    with (Path(run.dir) / FOUND_FILE).open("a", encoding="utf-8") as handle:
        handle.write(line)


def remember(run) -> int:
    found = found_sources(run.dir)
    if not found:
        return 0
    cache = load_cache(run.database)
    cache["sources"].update({memory_id: {"hint": hint, "how": "found"} for memory_id, hint in found.items()})
    cache["missed"] = [memory_id for memory_id in cache.get("missed") or () if memory_id not in found]
    save_cache(run.database, cache)
    return len(found)


def command(args):
    run = load_run(args.dir)
    ids = list(dict.fromkeys(args.ids + (group_ids(args.dir, args.group) if args.group else [])))
    unknown = [memory_id for memory_id in ids if memory_id not in run.memories]
    if unknown:
        raise DreamError("never read: " + ", ".join(unknown))
    if args.add is not None:
        if not ids:
            raise DreamError("--add needs the ids it applies to")
        add(run, ids, args.add)
        print(f"source recorded for {len(ids)} memories")
        return
    known = hints(args.dir)
    chosen = ids or sorted(run.memories)
    if not args.ids:
        for line in summarize(chosen, known, 12):
            print(f"# {line}")
    for memory_id in chosen:
        print(f"{memory_id}: {known.get(memory_id, 'unknown')}")


def register(commands):
    parser = commands.add_parser("sources", help="show or record where memories came from, to verify them there")
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--dir", required=True)
    parser.add_argument("--group", metavar="NAME", help="all memories of a group printed by read")
    parser.add_argument("--add", metavar="TEXT", help="record the source you found for these ids")
    parser.set_defaults(run=command)
