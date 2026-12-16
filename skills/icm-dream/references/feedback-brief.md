# Writing feedback records

Read this before writing a `feedback-*.json` file, whether you are a workflow
stage or the session doing a small dream by hand. You write files only in the
dream's scratch directory and run no `icm` command that writes: `dream.py apply`
records the feedback later, after a backup.

## Why

ICM keeps a separate store for prediction corrections (`icm feedback record`):
what the assistant predicted or did, what turned out to be right, and why.
Agents search it before repeating a mistake. A vague or invented record teaches
the wrong lesson, and the CLI has no command to delete one, so twenty solid
records beat seventy weak ones. Recording none is a fine outcome.

## What qualifies

Look through the memories as they were read (`memories-*.md`, or
`python3 <script> show --dir <dir> <id>...`) for ones where the assistant was
corrected. Quote from that text, not from `after-*.md`: the check compares
the quote with the memory as read. Keep a memory as a record only if its own
text states both sides:

- **predicted:** what the assistant did, assumed or proposed;
- **corrected:** what the user or reality showed to be right.

Reject a memory, with one of these reasons, when:

- `rule-only`: it states a standing rule but no wrong behaviour;
- `predicted-not-stated`: the wrong side could only be guessed;
- `duplicate-of:<id>`: another memory teaches the same lesson more clearly;
- `other: <why>`: anything else.

Never use a withheld memory (shown as a stub) as a source.

## Shape

```json
{"records": [
   {"topic": "feedback-<project>", "context": "...", "predicted": "...",
    "corrected": "...", "reason": "...", "source_id": "<full memory id>",
    "evidence_quote": "text copied exactly from the memory"}],
 "rejected": [{"source_id": "<full memory id>", "reason": "rule-only"}]}
```

- `context`, `predicted`, `corrected` and `reason` are each non-empty and at
  most 300 characters, written only from what the memory supports. Keep exact
  values: versions, paths, numbers, names.
- `topic` matches `feedback-<lowercase-kebab>`. Use the source topic if it
  already starts with `feedback-`; otherwise `feedback-<project>`, where the
  project is the source topic without its `context-`, `decisions-` or
  similar prefix. Memories from `preferences` go to `feedback-global`.
- `evidence_quote` is at least 10 characters copied exactly from the memory,
  same case and punctuation, and supports the corrected side. The check
  compares it character by character; paraphrase fails.
- No secrets in any field.
- `apply` prefixes the context with `[source note <id>]` and skips a record
  already present, so a later dream never records it twice. Do not add the
  prefix yourself.

## Validate

```bash
python3 <script> accept --dir <dir> --feedback <dir>/feedback-<group>.json
```

This checks the file and registers it. Only accepted files are recorded. Fix
every error it reports and run it again until it succeeds. Each memory
yields at most one record. A side whose words do not occur in the memory at
all is an error, and a warning that few of them do means the record says more
than the memory does: rewrite it closer to the source or reject it.
