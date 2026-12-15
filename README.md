# icm-dream

A Claude Code plugin that cleans up [ICM](https://github.com/rtk-ai/icm)
(Infinite Context Memory), a long-term memory for coding agents. It reads the
stored memories together, then proposes to merge duplicates, correct or retire
what the code disproves, and promote lasting decisions to memoirs. Nothing
changes until you approve the plan, and a backup is taken first.

This is an independent project, not affiliated with ICM or Anthropic.

## Requirements

- [ICM](https://github.com/rtk-ai/icm) with its default SQLite database
  (developed against 0.11.6)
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

To rehearse on a copy, run `icm backup -o copy.db` and ask for the dream to use
`ICM_DB=copy.db`.

## How it works

| Step | Done by |
|---|---|
| Read the memories, grouped by project | script |
| Survey for duplicates, conflicts and false claims | Haiku, low effort |
| Judge each finding and write a plan | Sonnet |
| Try to prove the plan wrong | Sonnet |
| Investigate what is still open, read-only | Opus |
| Review the plan and ask for approval | your session and you |
| Back up and apply | script |

With about 30 memories or fewer, the session does the review itself. Models and
effort levels can be changed through the workflow's `models` and `efforts`
arguments.

**Cost:** a large store uses many tokens. An early run over roughly a thousand
memories took 45 agents and about 3 million tokens, before the survey was moved
to low effort. Start with one project to see what it costs you.

**Privacy:** memories are sent to Claude models for review. Session transcripts
are searched only if you agree. Open questions may be investigated with tools
you are already signed in to, such as `gh`, using read-only requests.

### Safety

- The script refuses a plan if any affected memory changed after it was read.
- Critical memories need explicit approval.
- Promoting a decision to a memoir never deletes the memory.
- Each run saves `<database>.pre-dream-<time>` next to the ICM database and
  keeps the newest three.

### Undo

To bring back deleted memories, leaving other changes in place:

```sh
icm --db <backup> export -o old.jsonl
icm import --from-export old.jsonl
```

To undo everything, close all sessions that use ICM and copy the backup over the
database shown by `icm config`.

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
  plugin reaches the same goal with a plan, an approval and a backup.

ICM's own `icm consolidate` is the faster choice when you only want a topic
summarised. It does not check whether memories are still true.

## Develop

```sh
python3 -m unittest discover -s tests
claude plugin validate .
```

The tests need `icm` on the `PATH` and use temporary databases. The cases in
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
