import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .core import DreamError, icm, list_memories
from .patterns import secret_kind

RELATIONS = (
    "part-of", "depends-on", "related-to", "contradicts", "refines",
    "alternative-to", "caused-by", "instance-of", "superseded-by",
)
KEBAB = re.compile(r"^[a-z0-9][a-z0-9-]*$")
OVERVIEW = "overview"
CAP = 0.30
SHORT, LONG = 150, 900


def relation_name(text: str) -> str:
    return str(text).replace("_", "-")


def stored_memoir(name: str, db: str) -> Optional[dict]:
    try:
        output = icm("--read-only", "memoir", "export", f"--memoir={name}", "--format=json", db=db)
    except DreamError as error:
        if "memoir not found" in str(error):
            return None
        raise
    try:
        data = json.loads(output)
    except json.JSONDecodeError as error:
        raise DreamError(f"memoir export of {name} is not JSON: {error}")
    return {
        "description": (data.get("memoir") or {}).get("description", ""),
        "concepts": {
            concept["name"]: {
                "definition": concept.get("definition", ""),
                "labels": list(concept.get("labels") or []),
            }
            for concept in data.get("concepts") or []
        },
        "links": [
            (link["source"], link["target"], relation_name(link["relation"]))
            for link in data.get("links") or []
        ],
        "raw": data,
    }


def spec_links(spec: dict) -> List[tuple]:
    edges = []
    for concept in spec.get("concepts") or []:
        if not isinstance(concept, dict):
            continue
        for link in concept.get("links") or []:
            if isinstance(link, dict):
                edges.append((concept.get("name"), link.get("to"), link.get("relation")))
    return edges


def src_prefixes(labels) -> List[str]:
    return [label[4:] for label in labels or [] if isinstance(label, str) and label.startswith("src:")]


def names_note(prefixes: List[str], ids) -> bool:
    return any(prefix and memory_id.startswith(prefix) for prefix in prefixes for memory_id in ids)


def reaches(graph: Dict[str, set], start: str, goal: str) -> bool:
    seen, todo = set(), [start]
    while todo:
        node = todo.pop()
        if node == goal:
            return True
        if node in seen:
            continue
        seen.add(node)
        todo.extend(graph.get(node, ()))
    return False


def cycle_links(base: List[tuple], added: List[tuple]) -> List[tuple]:
    graph: Dict[str, set] = {}
    for source, target, _ in base:
        graph.setdefault(source, set()).add(target)
    closing = []
    for source, target, relation in added:
        if reaches(graph, target, source):
            closing.append((source, target, relation))
            continue
        graph.setdefault(source, set()).add(target)
    return closing


def structure_errors(spec: dict) -> List[str]:
    errors = []
    if not isinstance(spec, dict):
        return ["a memoir spec must be a JSON object"]
    name = spec.get("memoir")
    if not isinstance(name, str) or not KEBAB.match(name):
        errors.append("memoir name must be kebab-case")
    description = spec.get("description")
    if not isinstance(description, str) or len(description.strip()) < 10:
        errors.append("description missing or under 10 characters")
    if not isinstance(spec.get("rebuild", False), bool):
        errors.append("rebuild must be true or false")
    sources = spec.get("sources")
    if not isinstance(sources, list) or not sources or not all(isinstance(i, str) and i for i in sources):
        errors.append("sources must be a non-empty list of note ids")
    concepts = spec.get("concepts")
    if not isinstance(concepts, list) or not concepts:
        errors.append("concepts must be a non-empty list")
        return errors
    for number, concept in enumerate(concepts, 1):
        if not isinstance(concept, dict):
            errors.append(f"concept {number} is not an object")
            continue
        label = concept.get("name", number)
        if not isinstance(concept.get("name"), str):
            errors.append(f"concept {number} has no name")
        if not isinstance(concept.get("definition"), str) or not concept["definition"].strip():
            errors.append(f"concept {label} has no definition")
        labels = concept.get("labels", [])
        if not isinstance(labels, list) or not all(isinstance(item, str) for item in labels):
            errors.append(f"concept {label}: labels must be a list of strings")
        covers = concept.get("covers", [])
        if not isinstance(covers, list) or not all(isinstance(item, str) for item in covers):
            errors.append(f"concept {label}: covers must be a list of ids")
        links = concept.get("links", [])
        if not isinstance(links, list) or not all(
            isinstance(link, dict) and isinstance(link.get("to"), str) and isinstance(link.get("relation"), str)
            for link in links
        ):
            errors.append(f"concept {label}: links must be a list of {{to, relation}}")
    return errors


def check_one(spec: dict, run, db: str, live_ids: set, promoted=None) -> dict:
    errors = structure_errors(spec)
    warnings: List[str] = []
    name = spec.get("memoir") if isinstance(spec, dict) else None
    stats = {"memoir": name, "concepts": 0, "links": 0, "def_chars": 0, "src_chars": 0, "ratio": None}
    if errors:
        return {"errors": errors, "warnings": warnings, "stats": stats}
    stored = stored_memoir(name, db)
    rebuild = bool(spec.get("rebuild", False))
    concepts = spec["concepts"]
    names = [concept["name"] for concept in concepts]
    stored_concepts = stored["concepts"] if stored else {}
    stored_links = stored["links"] if stored else []
    kept_names = set() if rebuild else set(stored_concepts)
    base_links = [] if rebuild else stored_links
    edges = spec_links(spec)
    stats["concepts"] = len(names)
    stats["links"] = len(edges)

    updating = stored is not None and not rebuild
    if names.count(OVERVIEW) != 1 and not (updating and OVERVIEW in stored_concepts and OVERVIEW not in names):
        errors.append("exactly one concept must be named overview")
    for duplicate in sorted({n for n in names if names.count(n) > 1}):
        errors.append(f"duplicate concept name: {duplicate}")
    for concept_name in names:
        if not KEBAB.match(concept_name):
            errors.append(f"concept name not kebab-case: {concept_name}")
    for concept in concepts:
        labels = concept.get("labels", [])
        if any("," in label for label in labels):
            errors.append(f"label with a comma: {concept['name']}")
        refining = updating and concept["name"] in stored_concepts
        if not refining and not any(label.startswith("type:") for label in labels):
            errors.append(f"no type: label: {concept['name']}")
        if not refining and not any(prefix for prefix in src_prefixes(labels)):
            errors.append(f"no src: label: {concept['name']}")
        if secret_kind(concept["definition"]) or any(secret_kind(label) for label in labels):
            errors.append(f"definition matches a secret pattern: {concept['name']}")
        length = len(concept["definition"])
        if length < SHORT:
            warnings.append(f"short definition: {concept['name']}")
        elif length > LONG:
            warnings.append(f"long definition: {concept['name']}")
    if secret_kind(spec["description"]):
        errors.append("description matches a secret pattern")

    targets = set(names) | kept_names
    stored_keys = set(base_links)
    new_edges = []
    for source, target, relation in edges:
        if relation not in RELATIONS:
            errors.append(f"bad relation {relation}: {source} -> {target}")
        if source == target:
            errors.append(f"self link: {source}")
            continue
        if target not in targets:
            errors.append(f"dangling link: {source} -> {target}")
            continue
        if source == OVERVIEW:
            errors.append(f"link out of overview (children link to it): overview -> {target}")
            continue
        if (source, target, relation) not in stored_keys and (source, target, relation) not in new_edges:
            new_edges.append((source, target, relation))
    for source, target, relation in cycle_links(base_links, new_edges):
        errors.append(f"link closes a cycle: {source} -{relation}-> {target}")
    linked = {node for source, target, _ in edges + base_links for node in (source, target)}
    if len(names) > 1:
        for concept_name in names:
            if concept_name not in linked and concept_name not in kept_names:
                errors.append(f"unlinked concept: {concept_name}")

    sources = spec["sources"]
    unread = [i for i in sources if i not in run.memories]
    if unread:
        errors.append("sources never read: " + ", ".join(unread))
    source_set = set(sources)
    for concept in concepts:
        for covered in concept.get("covers", []):
            if covered not in source_set:
                errors.append(f"{concept['name']} covers a note not in the sources: {covered}")
        for prefix in src_prefixes(concept.get("labels")):
            if prefix and not names_note([prefix], sources):
                warnings.append(f"src:{prefix} matches no source note: {concept['name']}")
        old = stored_concepts.get(concept["name"])
        if old and not rebuild:
            missing = [label for label in concept.get("labels", []) if label not in old["labels"]]
            if missing:
                warnings.append(
                    f"stored concept {concept['name']} keeps its labels (refine cannot add "
                    f"{', '.join(missing)}); cover skips notes it does not cite"
                )

    covered_ids = {memory_id for concept in concepts for memory_id in concept.get("covers", [])}
    lengths = {i: len(run.memories[i].get("summary") or "") for i in sources if i in run.memories}
    src_chars = sum(lengths.values())
    allowed = sum(size if memory_id in covered_ids else CAP * size for memory_id, size in lengths.items())
    def_chars = 0
    for concept in concepts:
        old = (stored_concepts.get(concept["name"]) or {}).get("definition")
        if concept["definition"] != old:
            def_chars += max(0, len(concept["definition"]) - len(old or ""))
    stats["def_chars"], stats["src_chars"] = def_chars, src_chars
    if src_chars:
        stats["ratio"] = round(def_chars / src_chars, 3)
    if def_chars > allowed:
        errors.append(
            f"definitions add {def_chars} chars, over the {int(allowed)} allowed ({int(CAP * 100)}% of the "
            "sources, plus all of each covered one): merge or cut concepts"
        )

    if stored:
        if rebuild:
            by_name = {concept["name"]: concept for concept in concepts}
            gone = sorted(set(stored_concepts) - set(names) - set(promoted or ()))
            if gone:
                warnings.append("rebuild deletes these stored concepts: " + ", ".join(gone))
            for concept_name, old in sorted(stored_concepts.items()):
                prefixes = [p for p in src_prefixes(old["labels"]) if p]
                if not prefixes or names_note(prefixes, live_ids):
                    continue
                carried = by_name.get(concept_name)
                if not carried or carried["definition"] != old["definition"]:
                    errors.append(
                        f"rebuild must carry concept {concept_name} verbatim: it holds notes already forgotten"
                    )
    elif rebuild:
        warnings.append("rebuild set but the memoir is not stored yet; it is created")
    return {"errors": errors, "warnings": warnings, "stats": stats}


def check_specs(specs: List[dict], run, db: str, promoted=None) -> dict:
    errors: List[str] = []
    warnings: List[str] = []
    stats = []
    live_ids = {memory["id"] for memory in list_memories("--all", db=db)} | set(run.memories)
    seen: Dict[str, set] = {}
    repeated = [spec.get("memoir") for spec in specs if isinstance(spec, dict)]
    stored_names = {name for name in repeated if isinstance(name, str) and repeated.count(name) > 1
                    and stored_memoir(name, db) is not None}
    rebuilt = set()
    for number, spec in enumerate(specs, 1):
        name = spec.get("memoir") if isinstance(spec, dict) else None
        tag = name if isinstance(name, str) and name else f"spec {number}"
        if isinstance(name, str):
            concepts = spec.get("concepts")
            names = {concept.get("name") for concept in concepts if isinstance(concept, dict)} \
                if isinstance(concepts, list) else set()
            if name in seen:
                if spec.get("rebuild") or name in rebuilt or name not in stored_names:
                    errors.append(f"{tag}: memoir is in more than one spec, which only updates of a stored one allow")
                for twice in sorted(str(item) for item in names & seen[name]):
                    errors.append(f"{tag}: concept {twice} is in more than one spec")
            seen.setdefault(name, set()).update(names)
            if spec.get("rebuild"):
                rebuilt.add(name)
        result = check_one(spec, run, db, live_ids, (promoted or {}).get(name))
        errors += [f"{tag}: {text}" for text in result["errors"]]
        warnings += [f"{tag}: {text}" for text in result["warnings"]]
        stats.append(result["stats"])
    return {"errors": errors, "warnings": warnings, "stats": stats}


def keep_copy(stored: dict, name: str, keep_dir) -> Path:
    keep = Path(keep_dir)
    keep.mkdir(parents=True, exist_ok=True)
    existing = sorted(keep.glob(f"memoir-{name}.pre-rebuild-*.json"))
    if existing:
        return existing[0]
    path = keep / f"memoir-{name}.pre-rebuild-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    path.write_text(json.dumps(stored["raw"], ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def confirm_stored(spec: dict, db: str) -> dict:
    name = spec["memoir"]
    stored = stored_memoir(name, db)
    if stored is None:
        raise DreamError(f"memoir {name} is not stored after apply")
    problems = []
    for concept in spec["concepts"]:
        old = stored["concepts"].get(concept["name"])
        if old is None:
            problems.append(f"concept {concept['name']} missing")
        elif old["definition"] != concept["definition"]:
            problems.append(f"concept {concept['name']} has another definition")
    have = set(stored["links"])
    for link in spec_links(spec):
        if link not in have:
            problems.append(f"link {link[0]} -{link[2]}-> {link[1]} missing")
    if problems:
        raise DreamError(f"memoir {name} does not match its spec: " + "; ".join(problems))
    return stored


def apply_spec(spec: dict, run, db: str, keep_dir, promoted=None) -> dict:
    checked = check_specs([spec], run, db, promoted)
    if checked["errors"]:
        raise DreamError("memoir spec fails its check:\n  " + "\n  ".join(checked["errors"]))
    name = spec["memoir"]
    stored = stored_memoir(name, db)
    kept = None
    if stored is None:
        mode = "created"
        icm("memoir", "create", f"--name={name}", f"--description={spec['description']}", db=db)
        stored = {"concepts": {}, "links": []}
    elif spec.get("rebuild"):
        mode = "rebuilt"
        kept = keep_copy(stored, name, keep_dir)
        icm("memoir", "delete", name, db=db)
        icm("memoir", "create", f"--name={name}", f"--description={spec['description']}", db=db)
        stored = {"concepts": {}, "links": []}
    else:
        mode = "updated"
    added = refined = linked = 0
    for concept in spec["concepts"]:
        old = stored["concepts"].get(concept["name"])
        common = (f"--memoir={name}", f"--name={concept['name']}", f"--definition={concept['definition']}")
        if old is None:
            labels = concept.get("labels") or []
            extra = (f"--labels={','.join(labels)}",) if labels else ()
            icm("memoir", "add-concept", *common, *extra, db=db)
            added += 1
        elif old["definition"] != concept["definition"]:
            icm("memoir", "refine", *common, db=db)
            refined += 1
    have = set(stored["links"])
    for source, target, relation in spec_links(spec):
        if (source, target, relation) in have:
            continue
        icm("memoir", "link", f"--memoir={name}", f"--from={source}", f"--to={target}",
            f"--relation={relation}", db=db)
        have.add((source, target, relation))
        linked += 1
    final = confirm_stored(spec, db)
    result = {
        "name": name, "mode": mode, "concepts": len(final["concepts"]), "links": len(final["links"]),
        "added": added, "refined": refined, "linked": linked,
    }
    if kept:
        result["previous"] = str(kept)
    return result


def promote_concept(action: dict, db: str) -> None:
    memoir, concept = action["memoir"], action["concept"]
    stored = stored_memoir(memoir, db)
    if stored is None:
        icm("memoir", "create", f"--name={memoir}", db=db)
        stored = {"concepts": {}, "links": []}
    common = (f"--memoir={memoir}", f"--name={concept}", f"--definition={action['definition']}")
    if concept in stored["concepts"]:
        icm("memoir", "refine", *common, db=db)
        return
    labels = (f"--labels={action['labels']}",) if action.get("labels") else ()
    icm("memoir", "add-concept", *common, *labels, db=db)
    if concept != OVERVIEW and OVERVIEW in stored["concepts"]:
        if (concept, OVERVIEW, "part-of") not in set(stored["links"]):
            icm("memoir", "link", f"--memoir={memoir}", f"--from={concept}", f"--to={OVERVIEW}",
                "--relation=part-of", db=db)
