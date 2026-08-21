# ML dataset cookbook

End to end: from nothing to a labelled train/test split, with a baseline scored
against it and an honest account of what the resulting benchmark does and does
not measure. Every command and every number on this page was run on this
repository's working tree.

The rule that shapes everything here: **labels live in a sidecar**
(`--labels-out`), never in the log line. See
[Out-of-band labels](labels.md) for why.

## 0. Decide what you are testing

The config depends entirely on the answer:

| You are testing | Shape the dataset like this |
|---|---|
| a text classifier / log parser | one format, wide type mix, `message` is the feature |
| an alerting threshold | one performance type, wide `severity_range` |
| a rate/burst detector | a [`burst` or `spike` pattern](patterns.md), low `base_rate` |
| an incident grouper | high `correlation_probability`, short `correlation_window` |
| a pipeline's throughput | no anomalies at all; see the [performance guide](../guides/performance.md) |

This page builds the first: a binary anomaly classifier over JSON records, with
six types, a spike halfway through, and a 1.6 % positive rate.

## 1. The config

```yaml title="dataset.yaml"
total_logs: 60000
time:
  duration: 6h
  distribution: exponential      # Poisson arrivals, not a metronome
level_distribution:
  DEBUG: 0.20
  INFO: 0.60
  WARNING: 0.14
  ERROR: 0.05                    # normal traffic has errors too - see step 4
  CRITICAL: 0.01
output:
  format: json
anomaly_config:
  enabled: true
  base_rate: 0.01
  correlation_probability: 0.3
  correlation_window: 5m
  anomaly_types:
    failed_auth:    {weight: 1.0, severity_range: [0.2, 1.0]}
    brute_force:    {weight: 1.0, severity_range: [0.2, 1.0]}
    high_latency:   {weight: 1.0, severity_range: [0.2, 1.0]}
    slow_query:     {weight: 1.0, severity_range: [0.2, 1.0]}
    memory_spike:   {weight: 1.0, severity_range: [0.2, 1.0]}
    database_error: {weight: 1.0, severity_range: [0.2, 1.0]}
  format_mappings: {}            # do not filter by format; all six types fire
  patterns:
    - pattern_type: spike
      anomaly_types: [failed_auth, brute_force]
      base_rate: 0.01
      peak_rate: 0.35
      start_offset: 2h
      duration: 1h
```

Four decisions worth calling out:

- **`format_mappings: {}`.** With the default mappings, `json` only admits six
  specific types and `failed_auth`/`brute_force` are not among them — the spike
  would inject nothing. Emptying the map makes every configured type eligible.
  See [how injection works](index.md#format-determines-which-types-can-fire).
- **`severity_range: [0.2, 1.0]`** on every type, so severity is a real
  distribution rather than a constant, and roughly a quarter of anomalies land
  above the `0.8` level-escalation threshold.
- **`distribution: exponential`**, so inter-arrival gaps look like arrivals
  rather than a fixed cadence. A model that keys off timestamp regularity would
  otherwise cheat.
- **No `seed` and no `start_time` in the file.** Both come from the CLI per
  split, which is what makes the two splits different runs of the same
  distribution.

## 2. Generate and join, one script

```python title="make_dataset.py"
#!/usr/bin/env python3
"""Build a labelled train/test dataset from two LogForge runs."""

import json
import pathlib
import subprocess
import sys

OUT = pathlib.Path(".")
CFG = OUT / "dataset.yaml"

SPLITS = {
    "train": {"seed": 1001, "start": "2026-03-01T00:00:00+00:00"},
    "test": {"seed": 2002, "start": "2026-03-08T00:00:00+00:00"},
}


def generate(split: str, spec: dict) -> None:
    args = [
        sys.executable, "-m", "logforge.cli", "generate",
        "--config", str(CFG),
        "--seed", str(spec["seed"]),
        "--start-time", spec["start"],
        "-o", str(OUT / f"{split}.jsonl"),
        "--labels-out", str(OUT / f"{split}.labels.jsonl"),
        "--force", "--quiet",
    ]
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode:
        raise SystemExit(proc.stderr)


def join(split: str) -> int:
    labels = {}
    with open(OUT / f"{split}.labels.jsonl") as fh:
        for raw in fh:
            rec = json.loads(raw)
            labels[rec["line"]] = rec

    rows = 0
    with open(OUT / f"{split}.jsonl") as src, \
            open(OUT / f"{split}.dataset.jsonl", "w") as dst:
        for lineno, text in enumerate(src, start=1):
            label = labels.get(lineno)
            record = json.loads(text)
            dst.write(json.dumps({
                "line": lineno,
                "timestamp": record["timestamp"],
                "level": record["level"],
                "message": record["message"],
                "label": 1 if label else 0,
                "type": label["type"] if label else None,
                "severity": label["severity"] if label else None,
                "correlation_id": label["correlation_id"] if label else None,
            }) + "\n")
            rows += 1

    assert set(labels) <= set(range(1, rows + 1)), "label points past the file"
    print(f"{split}: {rows} rows, {len(labels)} positives "
          f"({len(labels) / rows:.2%})")
    return rows


for name, spec in SPLITS.items():
    generate(name, spec)
    join(name)
```

```console
$ python make_dataset.py
train: 60000 rows, 971 positives (1.62%)
test: 60000 rows, 964 positives (1.61%)
```

120 000 labelled records in **3.3 s wall**, generation and join together, on the
machine described in the [performance guide](../guides/performance.md). Cheap
enough to regenerate in a test fixture rather than commit.

Two invariants that make this script trustworthy:

- `enumerate(fh, start=1)` matches the sidecar's 1-based `line` exactly. No
  off-by-one adjustment, ever — see
  [`line` counts written lines](labels.md#line-counts-written-lines-including-headers).
- The `assert` fails loudly if the sidecar and the log came from different runs,
  which is the failure mode that silently produces a garbage dataset.

## 3. Look at it before you train on it

```console
$ head -2 train.dataset.jsonl
{"line": 1, "timestamp": "2026-03-01T00:00:00.225979+00:00", "level": "INFO", "message": "Processing 497 items", "label": 0, "type": null, "severity": null, "correlation_id": null}
{"line": 2, "timestamp": "2026-03-01T00:00:00.233744+00:00", "level": "WARNING", "message": "Slow query: 4843ms", "label": 0, "type": null, "severity": null, "correlation_id": null}
```

Note line 2: a `WARNING` about a slow query, `label: 0`. That is a normal record
from the default templates, and it is exactly the kind of near-miss that stops
`level` from being a usable label.

```console
$ grep -o '"type": "[a-z_]*"' train.labels.jsonl | sort | uniq -c | sort -rn
 337 "type": "failed_auth"
 305 "type": "brute_force"
 100 "type": "slow_query"
  80 "type": "high_latency"
  78 "type": "database_error"
  71 "type": "memory_spike"
```

The mix is not uniform even though every weight is `1.0`: the spike ran for an
hour of the six and, while a pattern is active, only its types are candidates.
That is the intended behaviour, and it is why you check the sidecar instead of
assuming the config.

## 4. Baselines, and what they reveal

Two baselines, both stdlib, scored on the held-out split.

```python title="evaluate.py (excerpt)"
def score(name, rows, predict):
    tp = fp = fn = tn = 0
    for row in rows:
        pred, actual = predict(row), row["label"]
        ...
    precision = tp / (tp + fp)
    recall = tp / (tp + fn)
```

```console
$ python evaluate.py
level in {ERROR, CRITICAL}         P=0.131 R=0.559 F1=0.212 (tp=539 fp=3571 fn=425 tn=55465)
naive Bayes on message tokens      P=1.000 R=1.000 F1=1.000 (tp=964 fp=0 fn=0 tn=59036)
vocabulary 582 tokens; train positives 971, negatives 59029
positives the level rule misses, by type: [('failed_auth', 238), ('high_latency', 69), ('slow_query', 64), ('memory_spike', 54)]
levels of the negatives: [('INFO', 35323), ('DEBUG', 11709), ('WARNING', 8433), ('ERROR', 2980), ('CRITICAL', 591)]
```

Read those two lines carefully, because they are the whole point of the page.

**The level field is a weak signal, and that is by design.** `P=0.131` — because
3571 perfectly normal records are `ERROR` or `CRITICAL` (you configured 6 % of
them to be) — and `R=0.559`, because anomalies below severity `0.8` keep their
type's *low* level. A dataset where `level` alone scored 1.0 would be a dataset
where the label had leaked into a field. Keep some ERROR/CRITICAL in
`level_distribution` and this stays honest.

**The message text, on the other hand, is trivially separable.** A 30-line naive
Bayes on nothing but message tokens gets a perfect score, because the anomaly
messages use vocabulary the ten default
[message templates](../configuration/message-templates.md) never use:
`threshold`, `baseline`, `consecutive`, `Brute-force`, `examined`. Nothing was
leaked — the two populations genuinely have disjoint vocabularies, which is a
property of the *generator*, not of real logs.

So: **treat F1 on the default corpus as a smoke test, not as a benchmark.**

## 5. Making it hard: decoy templates

Give the normal records the anomalies' vocabulary. `message_templates` with a
`'*'` fallback replaces the default corpus wholesale:

```yaml title="hard.yaml (the delta)"
message_templates:
  '*':
    - 'Memory usage {memory_percent}% of 8192MB is within the 80.0% threshold'
    - 'CPU usage {memory_percent}% is within the 70.0% threshold (load average 1.{item_count})'
    - 'Request to {api_endpoint} took {response_time}ms, 1.1x the {query_time}ms baseline'
    - 'Authentication succeeded for user {username} via oauth from {ip_address} (0 consecutive failures)'
    - 'Query on table events: INDEX SCAN took {query_time}ms and examined {item_count} rows'
    - 'Service {service_name} available: 0.0% of requests failing, up for {item_count}s'
    - 'Database sessions returned 00000 during COMMIT (retry 0)'
    - 'Request volume {item_count}/min on {api_endpoint} is 1.0x the {batch_size}/min baseline'
```

Same generator, same seeds, same 1.61 % positive rate — a different problem:

```console
$ python evaluate.py          # on the hard split
level in {ERROR, CRITICAL}         P=0.131 R=0.559 F1=0.212 (tp=539 fp=3571 fn=425 tn=55465)
naive Bayes on message tokens      P=1.000 R=0.860 F1=0.925 (tp=829 fp=0 fn=135 tn=59036)
vocabulary 399 tokens; train positives 971, negatives 59029
```

Recall drops from 1.000 to 0.860 and the vocabulary shrinks from 582 tokens to
399: a bag of words no longer separates the classes on its own, because the
words are now shared and only the *numbers* differ. A model that cannot read
`96.15%` as larger than `80.0%` starts missing 14 % of the positives. That is a
benchmark you can learn something from.

You can push further: bring the numeric ranges closer, raise the positive rate,
or drop `severity_range` to `[0.2, 0.5]` so the level never escalates. Each is
one line of config and one regeneration.

## 6. Recipes

### A holdout that is genuinely out of sample

Different `--seed` **and** a different `--start-time`, as in step 2. Same seed
with a different window still shares every RNG draw's position, so the *content*
repeats with different timestamps; different seeds give independent content. Use
both.

### Class-balanced by type

```yaml
anomaly_config:
  base_rate: 0.10
  patterns: []          # patterns skew the mix; drop them for a balanced set
  anomaly_types:
    failed_auth:  {weight: 1.0}
    high_latency: {weight: 1.0}
    slow_query:   {weight: 1.0}
```

Then verify, do not assume:

```bash
grep -o '"type": "[a-z_]*"' labels.jsonl | sort | uniq -c
```

### Multi-format, one label schema

The sidecar's five fields are identical for every format, so the same joiner
works across a matrix:

```bash
for fmt in json logfmt syslog apache_combined; do
  logforge generate --config dataset.yaml -f "$fmt" --seed 1001 \
    --start-time 2026-03-01T00:00:00+00:00 \
    -o "corpus-$fmt.log" --labels-out "corpus-$fmt.labels.jsonl" --force --quiet
done
```

Same seed, same window, same anomaly rate — but **not** the same anomalies:
type selection depends on the eligible set, which depends on the format. Treat
each format as its own dataset, not as a rendering of one dataset.

### Evaluating an incident grouper

`correlation_id` gives you ground-truth groups:

```python
groups = collections.defaultdict(list)
for rec in labels:
    if rec["correlation_id"]:
        groups[rec["correlation_id"]].append(rec["line"])
```

Score your grouper against `groups` with something set-based — pairwise F1, or
adjusted Rand index. Read the caveat in
[correlation groups](index.md#correlation-groups) first: the members share a time
window and nothing else.

### Regenerating in CI instead of committing data

The config is 40 lines and the run is seconds; the dataset is megabytes. Commit
`dataset.yaml` and `make_dataset.py`, regenerate in the job, and pin the LogForge
version — `logforge==1.1.0` — because output is byte-stable across runs but not
across versions. See the [CI guide](../guides/ci.md).

## What LogForge does not give you

Stated plainly, because a synthetic benchmark that overstates its realism is
worse than no benchmark.

- **No entity continuity.** Every record is an independent draw. `user_id` in one
  line has no relationship to `user_id` in the next; there are no sessions, no
  request traces spanning lines, no user who logs in and later does something.
  A model that needs sequence structure will find none.
- **No causality.** `correlation_id` groups by arrival time. A `disk_full` is
  never followed by the `database_error` it would cause in a real system.
- **No realistic vocabulary distribution.** Messages come from a small template
  corpus. Real logs have a long tail — stack traces, third-party libraries,
  truncated payloads, mojibake. Yours will not, unless you write the templates.
- **Anomaly messages are self-describing.** They state what is wrong, including
  the baseline they violate. Real anomalous logs usually do not announce
  themselves, which is why step 5 exists.
- **No label noise.** The sidecar is exactly right. Real ground truth is
  mislabelled, late, and incomplete. If your system needs to be robust to bad
  labels, corrupt the sidecar yourself.
- **Anomaly rate is a probability, not a quota.** `base_rate: 0.01` plus an
  hour-long spike over 60 000 records gave 971 positives in one split and 964 in
  the other. Count the sidecar; never assume the row count.
- **Not a replay.** LogForge does not learn from a real corpus. Its distributions
  are the ones in the config, no more.

Use it for what it is good at: a known-ground-truth corpus you can regenerate
deterministically, in any of eleven formats, at whatever rate and shape you need,
without touching production data.

## Checklist

- [ ] `--labels-out` set, `--annotate` **not** set
- [ ] `format_mappings: {}` (or a mapping that admits the types you configured)
- [ ] `--seed` **and** `--start-time` pinned, and different per split
- [ ] `level_distribution` keeps some ERROR/CRITICAL in the normal traffic
- [ ] positive rate confirmed from the sidecar, not from the config
- [ ] type mix confirmed from the sidecar
- [ ] a trivial baseline scored before anything expensive — if it hits 1.0, the
      dataset is leaking
- [ ] the LogForge version pinned wherever the dataset gets regenerated
