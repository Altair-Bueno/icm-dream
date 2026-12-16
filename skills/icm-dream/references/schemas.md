# Files in a dream directory

`dream.py` reads and writes only these names inside `<dir>`.

| File | Written by | Holds |
|---|---|---|
| `state.json` | `read` | the run state: database, memories as read, withheld ids, review mode |
| `memories-NN.md` | `read` | memories for reviewers, grouped |
| `memoirs/<name>.json` | `read` | memoirs already stored, as `icm memoir export` returns them |
| `plan-*.json` | reviewers | plan actions |
| `after-NN.md` | `check --emit-after` | memories as they will be after the plans |
| `memoir-*.json` | memoir writers | memoir specs |
| `feedback-*.json` | feedback writers | feedback records |
| `rehearsal.db` | `apply` | the copy the run is rehearsed on, deleted afterwards |
| `apply-log.jsonl` | `apply` | one line per step, read by `--resume` |
| `report.json` | `apply` | what happened |

## Plan

```json
{"actions": [
  {"op": "rewrite", "id": "01A", "content": "...", "absorb": ["01B"],
   "importance": "high", "keywords": "a,b", "reason": "..."},
  {"op": "edit", "id": "01D", "replacements": [{"find": "exact text, once", "replace": "x"}], "reason": "..."},
  {"op": "forget", "id": "01C", "reason": "..."},
  {"op": "promote", "memoir": "m", "concept": "c", "definition": "...", "labels": "type:decision", "reason": "..."}],
 "questions": ["optional, carried to the report"]}
```

Each id appears at most once across `rewrite`, `edit`, `forget` and `absorb`.
A survivor's importance becomes the highest of its own, the absorbed memories'
and any explicit value: a merge never lowers it. `promote` links the concept
`part-of` the memoir's `overview` when one exists.

## Memoir spec

See `memoir-brief.md`.

## Feedback

See `feedback-brief.md`.

## Report (`report.json`)

```json
{"backup": "path", "rehearsal": {"ran": true, "ok": true},
 "applied": [{"n": 1, "op": "rewrite", "ids": ["01A"]}],
 "skipped": [{"n": 2, "op": "forget", "ids": ["01C"], "status": "DRIFT", "detail": ""}],
 "memoirs": [{"name": "m", "mode": "created", "concepts": 7, "links": 6}],
 "cover": {"ran": false, "reason": "no memoir-search hook or CLAUDE.md line was detected"},
 "covered": [{"id": "01E", "memoir": "m", "concept": "c"}],
 "cover_skipped": [{"id": "01F", "memoir": "m", "concept": "c", "why": "token missing: v2.3"}],
 "feedback": {"recorded": 3, "skipped": 1},
 "questions": [],
 "withheld": [{"id": "01G", "topic": "t", "kind": "password"}],
 "verify": [{"check": "forgotten_absent", "result": "PASS", "bad": []}],
 "counts": {"before": 0, "after": 0, "rewritten": 0, "edited": 0, "forgotten": 0, "drift": 0},
 "removed_backups": []}
```

Skip statuses:

| Status | Meaning | What to do |
|---|---|---|
| `DRIFT` | the memory changed after `read` | another session wrote it; a later dream picks it up |
| `HELD` | protected or withheld memory | nothing; it is listed so the user knows |
| `HELD_CRITICAL` | critical memory, run with `--hold-critical` | ask the user in the final report |
| `RAW_EXCERPT` | forgetting would lose a raw excerpt | nothing |
| `SECRET` | the new text matches a secret pattern | rewrite without it, in a later dream |

An action is atomic: if any id it touches is skipped, the whole action is,
so a `forget` never runs without the `rewrite` that absorbs it.

## History (`icm-dream-state.json`, next to the database)

Written only after a live apply passes verification. `read` uses its
`last_export_at` to focus on memories created or changed since, unless
`--full` or `--since` is given.
