# icm-dream

A Claude Code plugin that cleans up [ICM](https://github.com/rtk-ai/icm)
(Infinite Context Memory), a long-term memory for coding agents. It reads the
stored memories together, merges duplicates, checks claims where they came from
and corrects or retires what turns out wrong, folds settled knowledge into memoirs (linked concept graphs) and
records the corrections it finds as ICM feedback. Every change is reviewed by
models, rehearsed on a copy and verified, and a backup is always taken first.
By default the plan is applied once reviewed; ask for `--review` to approve it
yourself before anything changes.

This is an independent project, not affiliated with ICM or Anthropic.

## Requirements

- [ICM](https://github.com/rtk-ai/icm) with its default SQLite database
  (developed against 0.11.6; `dream.py doctor` warns on other versions)
- Python 3.9 or later, with no extra packages
- Claude Code. Large stores need its Workflow tool; without it, the session
  does the review itself.

## Install

```
/plugin marketplace add Altair-Bueno/icm-dream
/plugin install icm-dream@icm-dream
```

## Use

```
/icm-dream:icm-dream
```

Or ask in your own words: "dream", "clean up my ICM memories", "`icm health`
says topics need attention". Every topic is included by default. To narrow it,
name a project or topics:

```
/icm-dream:icm-dream only the current project
```

Options, in the arguments or in your own words:

| Option | Effect |
|---|---|
| `--review` | stop after the plan and wait for your approval; the script refuses to apply without it |
| `--full` | read every memory as new, instead of only what changed since the last dream |
| `--hold-critical` | skip changes to critical memories instead of applying and reporting them |
| topics or a project | narrow the dream |

Without `--review` the dream runs to the end without stopping and asks nothing.
Skipped changes, possible secrets and open questions are collected in one final
report. A question only gets there if it says what was checked and why nobody
but you can answer it.

To rehearse on a copy yourself, run `icm backup -o copy.db` and ask for the
dream to use `ICM_DB=copy.db`.

## How it works

| Step | Done by |
|---|---|
| Check icm, the database and the memoir search hook | script |
| Read the memories, grouped by project, withholding secrets, and trace where each came from | script |
| Survey for duplicates, conflicts, false claims and secrets | Haiku, low effort |
| Judge each finding and write a plan | Sonnet |
| Try to prove the plan wrong | Sonnet |
| Investigate what is still open, read-only | Opus |
| Drop every question that can be answered without you | Opus |
| Write memoirs and feedback records, and correct memoirs that repeat a wrong claim | Sonnet |
| Review the plan; with `--review`, ask for approval | your session (and you) |
| Rehearse on a copy, back up, apply, verify, report | script |

With about 30 memories or fewer, the session does the review itself. Models and
effort levels can be changed through the workflow's `models` and `efforts`
arguments.

After the first dream, later ones are incremental: they review the topics with
memories created or changed since, and leave the rest alone.

### Checking claims where they came from

Memories are not only about code, so a dream does not expect a repository or any
particular service. For each memory it looks up which tools were in use when it
was stored: a folder, a mailbox, a calendar, a document, an issue tracker, a
website. Reviewers check the claim there, with the same kind of tool, read-only.
Without a trace they use what the memory names, then the origin of its
neighbours, then whatever connected tool covers the subject. If the origin is
out of reach, the memory stays as it is and the report says it was not checked.
What you said yourself stands until you say otherwise.

### Memoirs, cover and feedback

ICM memories hold one fact each. Memoirs are the layer above: one concept per
component, decision, constraint or pitfall, linked to an `overview`. A dream
writes them from the memories as the plan leaves them, within a size cap of 30
percent of their source text (memories it replaces count in full), and keeps every version, path, issue number and
date verbatim.

When a concept holds everything a memory says, the memory is redundant and the
**cover** step forgets it. `icm recall` never returns memoir concepts, so this
only happens when your sessions also search memoirs: a hook in
`~/.claude/settings.json` or a line in `~/.claude/CLAUDE.md` that runs
`icm memoir search-all`. Without one, cover is skipped and the report says so.
Critical, `preferences` and raw-excerpt memories are never covered.

Memories that record the assistant being corrected become ICM feedback
records, each tied to a quote copied verbatim from its memory.

**Cost:** a large store uses many tokens. A `--full` run of version 0.2 over
1,420 memories took 123 agents and 10.8 million tokens, cached reads included.
Later versions use fewer readers, but start with one project to see what it costs
you, and leave `--full` out unless you need it.

**Privacy:** memories are sent to Claude models for review. A memory that
matches a secret pattern (password, token, private key and similar) is withheld:
it is never written to the review files, shown, sent to a model or changed, and
the report lists it by id, topic and kind only. Readers also flag secrets the
patterns miss, and those are left out of the plan too. To find out where a memory
came from, the script scans your session transcripts on your machine and keeps
only tool names and places (folders, sites, project names), which models do see.
The text of transcripts is read only if you agree. Claims and open questions are
checked with tools you are already signed in to, using read-only requests.

### Safety

- Every apply takes a backup first: `<database>.pre-dream-<time>` next to
  the ICM database, checked to hold every memory. The newest three are kept.
- The whole run is rehearsed on a copy and verified before the live database
  is touched, then verified again after.
- A change to a memory that changed after it was read is skipped, not
  forced, and so is anything touching a withheld or protected memory.
- Critical memories are changed when the review supports it and are quoted in
  the report; `--hold-critical` skips them instead.
- A merged memory never loses importance, and `check` warns when a merge
  drops a version, path, issue number or date.
- Promoting a decision to a memoir never deletes the memory; only cover does,
  as described above.
- With `--review`, the script itself refuses to apply until you approve.

**Upgrading from 0.2:** open questions live in a `questions-*.json` file instead
of the plan, the workflow takes the `workflow_args` that `read` prints instead of
a `repo` per group, and `check` and `apply` use the accepted files when none are
named.

**Upgrading from 0.1:** the plan is now applied without stopping unless you ask
for `--review`; critical memories no longer need a flag; a memory that changed
since it was read skips only its own change instead of the whole plan.

### Undo

To bring back deleted memories, leaving other changes in place:

```sh
icm --db <backup> export -o old.jsonl
icm import --from-export old.jsonl
```

To undo everything, memoirs and feedback included, close all sessions that use
ICM and copy the backup over the database shown by `icm config`.

## Why `icm health` still shows warnings

Its labels measure size and recent use, not correctness (checked in ICM 0.11.6):

| Label | Meaning |
|---|---|
| needs consolidation | the topic holds more than 5 memories |
| stale | weight below 0.5, and not used for more than 14 days |
| NEEDS ATTENTION | both apply to the topic |

A topic with 30 correct, distinct decisions is always flagged, and memories of a
project you have not opened lately turn stale without being wrong. A dream keeps
both on purpose. Better signs of progress are fewer wrong or repeated memories
in your sessions, and fewer changes proposed by each new dream.

## Background

The design draws on these sources, summarised here in our own words:

- [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory)
  (Anthropic, 2026) describes dreaming as an offline pass over notes and logs,
  including a wrong note corrected by checking it against the transcript. It
  also found that strong models do better with room for judgment than with fixed
  rules. Hence checking claims against evidence, and guidance instead of scores.
- [Useful Memories Become Faulty When Continuously Updated by LLMs](https://arxiv.org/abs/2605.12978)
  (Zhang et al., 2026) found that memories consolidated by a model can end up
  less useful than no memory, and recommends keeping raw episodes and gating
  consolidation. Hence leaving memories alone by default, rewriting rarely, and
  running on request instead of after every session.
- [Memory Is a Derivation: The Distributed-Evidence Paradox in Long-Term Agents](https://arxiv.org/abs/2609.36130)
  (Liu and Zhao, 2026) observed that dates, and whether something was planned,
  uncertain or done, drift over repeated rewrites. Hence preserving both, and
  editing exact snippets of long memories instead of rewriting them.
- [Dreams in Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/dreams)
  writes its result to a separate store that can be reviewed or discarded. This
  plugin reaches the same goal with a reviewed plan, a rehearsal, a backup and,
  if you want it, your approval.

The memoir, cover and feedback design (memoir specs with a size cap, forgetting
only memories whose every token a concept holds, feedback tied to a verbatim
quote, incremental runs and secret withholding) derives from an earlier internal
implementation of the same idea, rewritten here in Python and adapted to this
plugin's conservative rules.

ICM's own `icm consolidate` is the faster choice when you only want a topic
summarised. It does not check whether memories are still true.

## Develop

```sh
python3 -m unittest discover -s tests
node --test tests/workflow.test.mjs
claude plugin validate .
```

The tests need `icm` on the `PATH` and use temporary databases. The workflow test
needs Node.js and makes no model calls. The cases in
`skills/icm-dream/evals/` use invented data and run with `claude plugin eval`,
which makes billed model calls:

```sh
cd skills/icm-dream
claude plugin eval . --allow-tools Write,Edit,Bash --scaffold
```

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE) or <https://www.apache.org/licenses/LICENSE-2.0>)
- MIT license ([LICENSE-MIT](LICENSE-MIT) or <https://opensource.org/licenses/MIT>)

at your option.

Unless you explicitly state otherwise, any contribution intentionally submitted
for inclusion in the work by you, as defined in the Apache-2.0 license, shall be
dual licensed as above, without any additional terms or conditions.
