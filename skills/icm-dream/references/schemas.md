# Files in a dream directory

`dream.py` reads and writes only these names inside `<dir>`.

| File | Written by | Holds |
|---|---|---|
| `state.json` | `read` | the run state: database, memories as read, withheld ids, review mode |
| `memories-NN.md` | `read` | memories for reviewers, grouped |
| `memoirs/<name>.json` | `read` | memoirs already stored, as `icm memoir export` returns them |
| `read.json`, `groups.json` | `read` | topics and memoirs in detail; the ids of each group |
| `workflow-args.json` | `read` | the arguments for the review workflow |
| `sources.json` | `read` | where each memory came from, when known |
| `sources-found.jsonl` | `sources --add` | origins that reviewers worked out |
| `flagged.txt` | `flag` | ids of possible secrets that the patterns missed |
| `plan-*.json` | reviewers | plan actions |
| `questions-*.json` | the last reviewer | questions for the user, and claims that could not be checked |
| `accepted/*.json` | `accept` | one marker per accepted file, with its checksum |
| `check.txt` | `check` | every before and after |
| `after-NN.md` | `check --emit-after` | memories as they will be after the plans |
| `sweep-NN.md` | `sweep` | stored concepts that may repeat a corrected claim |
| `memoir-*.json` | memoir writers | memoir specs |
| `feedback-*.json` | feedback writers | feedback records |
| `rehearsal.db` | `apply` | the copy the run is rehearsed on, deleted afterwards |
| `apply-log.jsonl` | `apply` | one line per step, read by `--resume` |
| `report.json`, `report.md` | `apply` | what happened, for scripts and for people |
| `scratch/` | anyone | working files; `finish` deletes the whole folder |

`check`, `sweep` and `apply` use the accepted files when none are named. A file
edited after it was accepted has to be accepted again.

## Plan

```json
{"actions": [
  {"op": "rewrite", "id": "01A", "content": "...", "absorb": ["01B"],
   "importance": "high", "keywords": "a,b", "reason": "..."},
  {"op": "edit", "id": "01D", "replacements": [{"find": "exact text, once", "replace": "x"}], "reason": "..."},
  {"op": "forget", "id": "01C", "reason": "..."},
  {"op": "promote", "memoir": "m", "concept": "c", "definition": "...", "labels": "type:decision", "reason": "..."}]}
```

Each id appears at most once across `rewrite`, `edit`, `forget` and `absorb`,
in all plans together. The exception is an action with `"supersedes": true`: it
replaces any action of another plan on the same memories, and must cover every
memory that action touched. `{"op": "keep", "id": "01D", "supersedes": true,
"reason": "..."}` only drops the earlier action.
A survivor's importance becomes the highest of its own, the absorbed memories'
and any explicit value: a merge never lowers it. `promote` links the concept
`part-of` the memoir's `overview` when one exists.

## Questions

```json
{"questions": [{"question": "Did the office move happen in May?", "ids": ["01A"],
   "checked": ["calendar: no entry for the move", "shared folder: only the plan"],
   "why_user": "nothing written says whether it took place"}],
 "unverifiable": [{"ids": ["01B"], "why": "came from a mailbox that is not connected here"}]}
```

`accept` rejects a question that does not say what was checked and why only the
user can answer it. How to store or tidy a memory is never a question.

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
`--full` or `--since` is given. It also keeps the ids the user ruled not to be
secrets (`ruling --not-secret`), each for the kind of match it was ruled on.

`icm-dream-sources.json`, in the same place, remembers where memories came from,
because session transcripts are deleted after a while. `finish` leaves the last
report there as `icm-dream-last-report.md` and `.json`.
