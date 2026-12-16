# Writing a memoir spec

Read this before writing a `memoir-*.json` file, whether you are a workflow
stage or the session doing a small dream by hand. You write files only in the
dream's scratch directory and run no `icm` command that writes: `dream.py apply`
stores the memoir later, after a backup.

## Why

A memory holds one fact and is found by search. A memoir is the layer above
it: what an area is, how its parts fit, which decisions were taken and why,
the constraints, and the pitfalls that keep coming back. Once a concept holds
everything a memory says, `apply` forgets that memory (the cover step), so a
concept must be dense and exact. A vague concept loses knowledge for good.

Write a memoir only for settled knowledge people will need for months: a
project's architecture, its lasting decisions, its constraints. Progress notes,
open questions and one-off fixes stay as memories. If a group holds nothing of
that kind, write no spec; that is a fine outcome.

## Inputs

- `after-*.md`, written by `dream.py check --dir <dir> <plans> --emit-after`:
  the memories as they will be once the plans are applied. Write from these,
  not from `memories-*.md`, so the memoir describes the cleaned notes and not
  what a plan corrects or drops. Withheld memories appear as stubs: never ask
  for their text and never mention what they might hold.
- `memoirs/<name>.json`: memoirs already stored, exported by `read`. Reuse one
  when it covers the same area instead of starting a second.
- `python3 <script> show --dir <dir> <id>...` prints a memory in full.

## Shape

```json
{"memoir": "kebab-name", "description": "one sentence, at least 10 characters",
 "rebuild": false,
 "sources": ["full id of every memory you drew on"],
 "concepts": [
   {"name": "overview", "definition": "...",
    "labels": ["type:overview", "domain:area", "status:current", "src:01ABCDEFGH"],
    "covers": [],
    "links": []},
   {"name": "storage-engine", "definition": "...",
    "labels": ["type:decision", "domain:area", "status:current", "src:01ABCDEFGH"],
    "covers": ["01ABCDEFGHJKMNPQRSTVWXYZ00"],
    "links": [{"to": "overview", "relation": "part-of"}]}]}
```

Link keys are `to` and `relation`, written on the child concept. A stored
memoir in `memoirs/` uses `source` and `target`: do not copy that shape.

## Rules

- **One concept, one durable idea:** a component, a decision with its
  reason, a constraint, a pitfall with symptom, cause and fix.
- **Exactly one `overview`:** what the area is, where things live, which
  memory topics hold the details.
- **Links go from specific to general.** Every concept other than
  `overview` links to `overview` with `part-of`, or to a sibling. Never
  link out of `overview` and never link a pair both ways. ICM rejects any
  link that closes a cycle, whatever the relation, stored links included.
- **Relations:** `part-of`, `depends-on`, `related-to`, `contradicts`,
  `refines`, `alternative-to`, `caused-by`, `instance-of`, `superseded-by`.
- **Names** are short, unique and kebab-case. The memoir name is
  usually the project's.
- **Definitions** run about 150 to 900 characters. Keep verbatim
  the hashes, issue and merge request numbers, paths, versions, flags,
  commands and dates that carry meaning. Keep every never, always or
  prohibited rule, with who stated it and when. Keep the degree of
  certainty: planned, suspected, decided and done are different claims.
- **Size cap:** all definitions you add or change together stay
  within 30 percent of the characters of the memories in `sources`.
  Count both before you write, choose how many concepts fit, and write the
  file once instead of trimming it with many small edits. Fewer, denser
  concepts beat many thin ones.
- **No ephemeral status** (in progress, uncommitted, this session)
  unless it is the only record of a decision. History belongs only where it
  explains the current design: label it `status:historical` and link it
  `superseded-by` the concept that replaced it.
- **Never invent.** Inferred content gets `status:unverified` and the
  word "inferred". If two memories disagree, state both with their dates.
- **No secrets**, not even a redacted shape of one.
- **Labels:** `type:` one of `overview`, `decision`, `constraint`,
  `component`, `convention`, `pitfall`, `workflow`; `domain:<area>`;
  `status:` one of `current`, `historical`, `unverified`; and one
  `src:<first 10 characters of the id>` label for every memory the concept
  draws on. No commas inside a label.
- **`sources`** lists the full id of every memory you were given and used.
- **`covers`** lists the full ids of memories whose every fact, hash,
  path, version, flag and date is in this concept's definition. `apply`
  forgets them, so list a memory only when nothing of it would be lost. A
  covered id also needs a `src:` label on the same concept and must be in
  `sources`. Never cover a `critical` memory, one in a `preferences` topic,
  or one with a raw excerpt: `apply` skips those anyway.

## Updating a stored memoir

- Keep concept names that still fit, so the update refines them, and add
  new ones. Do not repeat stored links, and add none that closes a cycle
  with them.
- Refining changes only a stored concept's definition, never its labels. If
  it needs a new `src:` label (for example to cover a new memory), add a new
  concept or rebuild.
- A stored concept whose `src:` memories no longer exist holds memories an
  earlier dream forgot on purpose. It is the only copy: carry it into the
  spec with its definition and labels unchanged, unless the memories you
  were given contradict it.
- ICM cannot delete a single concept. If a stored concept is now wrong, or
  the stored memoir links out of `overview`, set `"rebuild": true` and
  write the whole memoir: every concept you keep, the carried ones included.
  `apply` exports the old memoir first, then deletes and recreates it.

## Validate

```bash
python3 <script> check --dir <dir> <plans>... --memoir <dir>/memoir-<group>-<n>.json
```

Fix every error it reports, including a rebuild it requires, and run it again
until it is clean. Read the warnings too: a definition outside the usual
length, or a `src:` label that matches no source. Check `covers` yourself:
cover runs after the memoir is stored and skips any covered memory with a
token (version, path, flag, number, date, id) missing from the definition, so
a sloppy `covers` list only shows up in the report. If a fact you need lives in
a memory you were not given, say so in your answer instead of guessing it.
