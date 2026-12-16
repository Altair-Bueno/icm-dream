# ICM CLI facts and traps

Observed on the ICM versions this plugin was developed against. `dream.py`
already handles them; read this when doing something by hand or when a
command behaves unexpectedly. If `icm --version` differs, check a doubtful
item with `--help` on a copy (`icm backup -o copy.db`, then `ICM_DB=copy.db`).

## Reading

- Pass `--read-only` on every read. Without it, `list` and `recall` also
  raise `last_accessed` and `access_count` and run decay, which skews the
  statistics a dream reads.
- `--db PATH` on a missing path silently creates an empty database there,
  and every read then reports no memories. `--read-only` refuses a missing
  path instead.
- The database runs in WAL mode: recent writes sit in the `-wal` file next
  to it. Copy it with `icm backup -o`, not with `cp` on the main file alone.
- `icm recall` never returns memoir concepts. Only `icm memoir search-all`
  and `icm memoir search` do.

## Writing memories

- `icm update ID --content=TEXT [--importance=X] [--keywords=a,b]` replaces
  the text, importance and keywords in place. It keeps the raw excerpt,
  `created_at` and the topic. It cannot move a memory to another topic.
- Passing `--keywords=` with an empty value stores one empty keyword: pass
  it only when there are keywords.
- Use `--flag=value` for every text value. A text starting with `-` is
  otherwise read as an option.
- Every `icm update` loads the embedding model, about 2.5 s for a short text.
  `forget` takes milliseconds. One `icm serve` process loads it once, and its
  `icm_memory_update` tool then takes about 0.6 s and stores the same vector.
  `apply` uses that, and falls back to the command.
- `--no-embeddings` makes an update instant but **keeps the old vector**, and
  `icm embed` does not notice. Use it only on a copy that is thrown away, as
  the rehearsal does.
- `icm forget ID` deletes one memory, raw excerpt included. `icm forget
  --topic` deletes a whole topic, and `icm consolidate` collapses a topic
  into one summary: neither belongs in a dream.
- Refreshing a memory with its own text resets its weight and hides the
  stale signal. Never do it.

## Memoirs

- `memoir create` fails if the name exists, `add-concept` on a duplicate
  name, `link` on a duplicate (source, target, relation). `refine` changes
  the definition only, not the labels.
- The concept graph must stay acyclic over all relations together: after
  `a part-of overview`, `overview related-to a` is rejected. Link children
  to `overview`, never the reverse.
- There is no command to delete one concept. Correct a wrong one with an update
  spec that names only that concept. Removing it altogether means
  rebuilding: export the memoir, `memoir delete` it (concepts and links go
  with it), then create it again. `dream.py apply` does this for a spec with
  `"rebuild": true`, exporting the old memoir into the scratch directory
  first. Never run `icm memoir delete` outside that path.
- `memoir export` returns links with `source` and `target` names and
  underscores in relations (`part_of`). Specs use `to` and `part-of`.

## Feedback

- `icm feedback record --topic --context --predicted --corrected [--reason]`
  has no counterpart to delete a record, so everything is checked first.
  `dream.py` tags the context with `[source note ID]` so a second run skips
  records it already made.

## Health

- `icm health` flags any topic with more than 5 memories as needing
  consolidation, and calls a memory stale when its weight is below 0.5 and
  it has not been used for over 14 days. Neither says a memory is wrong.
