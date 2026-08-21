# Performance and benchmarking

## Measured numbers

--8<-- "docs/_includes/perf.md"

## What actually costs time

In descending order, on the runs above:

1. **A pinned `--seed`** — about 5x. Reproducibility re-seeds the RNG per record.
2. **Sequential vs parallel** — about 2-4x, once you are over 100 000 logs.
3. **The formatter** — `apache_combined` is roughly 1.7x the cost of `standard`
   unseeded (149 k vs 253 k lines/s), because it renders more fields per line.
4. **Compression** — `gzip` is free within noise; `lzma` more than doubles the
   wall time. See the [output guide](output.md#compression).
5. **Anomaly injection** — proportional to the rate; at 2 % it is not
   measurable against the noise in these runs.

`--batch-size` is not on that list. It moves memory, not time — and less than you
would expect; see below.

## The knobs

| Knob | Default | Effect |
|---|---|---|
| `--workers N` | `min(cpu_count, 8)` above 100 000 logs, else 1 | process-level parallelism |
| `--batch-size N` | `10000` | records held per batch; does **not** bound total memory |
| `output.buffer_size` | `65536` | write buffer in bytes; config file only |
| `--seed` | unset | reproducibility, at ~5x the cost |

### `--workers`

Parallel generation engages **automatically** when `total_logs > 100 000` and you
have not said `--workers 1`. Auto-detection is `min(cpu_count, 8)` — capped at 8
because each worker holds its own batch and memory grows with the count.

```bash
logforge generate -c 10000000 -f json -o big.jsonl --workers 8    # explicit
logforge generate -c 10000000 -f json -o big.jsonl --workers 1    # opt out
```

Reasons to pass `--workers 1` anyway:

- You are measuring something else and want one variable.
- You are writing an [anomaly label sidecar](../anomalies/labels.md) — labels are
  not written from workers, so a parallel run with `--labels-out` falls back to
  sequential generation.
- You are on a shared machine or in a container with a CPU quota, where
  `cpu_count` lies and eight workers thrash.

Determinism is **not** a reason: seeded output is byte-identical regardless of
worker count. That is the point of re-seeding per record.

### `--batch-size`

Records generated, formatted and written per batch. It bounds how many *formatted
lines* are held at once, and LogForge warns when `batch_size * workers` looks
expensive:

```console
$ logforge generate -c 600000 -f json -o /dev/null --batch-size 200000 --workers 8 -q --force
warning: High memory usage expected (~3125MB) - consider reducing batch size
or workers
```

It does **not** bound total memory, and this is the one place where the obvious
mental model is wrong. Measured on `standard`, unseeded, one worker:

| Records | `--batch-size` | Peak RSS |
|---|---|---|
| 1 000 000 | 100 000 | 175 MB |
| 2 000 000 | 100 000 | 244 MB |
| 5 000 000 | 100 000 | 450 MB |
| 10 000 000 | 100 000 | 793 MB |
| 10 000 000 | 10 000 (default) | 758 MB |

Roughly 60 MB per million records, and a 10x smaller batch bought 4 %. The
generator materializes one timestamp object per record when it starts, so peak
RSS scales with `-c` no matter how you batch.

Practical consequence: if a run is getting OOM-killed, **split it** — several
processes with disjoint time windows, or `--append` in chunks — rather than
tuning `--batch-size` and hoping.

## `logforge benchmark`

```console
$ logforge benchmark -c 20000
running benchmark with 20,000 logs...
Running benchmark iteration 1/3
Running benchmark iteration 2/3
Running benchmark iteration 3/3
╭──────────────────────────── Benchmark results ─────────────────────────────╮
│ Benchmark Results (3 iterations):                                          │
│   Average duration: 0.08 seconds                                           │
│   Average logs/second: 256,030                                             │
│   Range: 252,544 - 260,515 logs/second                                     │
│   Average memory usage: 66.4 MB                                            │
│   Average CPU usage: 0.0%                                                  │
╰────────────────────────────────────────────────────────────────────────────╯
```

Three iterations by default, output to `/dev/null`, statistics on **stderr** so
the panel does not end up in a pipe. Options: `-c`, `-f`, `-i/--iterations`,
`--workers`, `--seed`, `--log-output`, `--output` (JSON results),
`--target-rate`.

Note that `benchmark` does **not** pin a seed unless you pass `--seed`, so its
default figure is the unseeded one. That is why `benchmark -c 20000` reports
~256 k logs/s while the seeded table above shows ~47 k for the same format: they
are measuring two different things. Compare like with like.

`--target-rate` grades a measurement against a number **you** choose:

```bash
logforge benchmark -c 1000000 --target-rate 100000
# 256.0% of the --target-rate 100,000 logs/s
```

There is no built-in target. A tool that ships a hardcoded "expected" throughput
is asserting something about your hardware that it cannot know; in 1.0.0 that
assertion was `250 000 logs/s` and it was not measured on anything.

## Per-run statistics

Any `generate` run can emit the same measurements as JSON:

```bash
logforge generate -c 1000000 -f json -o /dev/null --stats-json run.json --quiet --force
```

```json
{
  "total_logs_generated": 1000000,
  "duration_seconds": 2.9,
  "logs_per_second": 340699,
  "peak_memory_usage_mb": 182,
  "bytes_written": 0,
  "output_files": ["/dev/null"],
  "anomalies_injected": 0
}
```

(Values abbreviated; the real file carries full float precision.) This is the
right hook for a regression check in CI — see the [CI guide](ci.md).

## Estimating before you commit to a big run

`generate --benchmark` measures a small sample with *your* config on *this*
machine, prints the extrapolation, and then runs (output defaults to
`os.devnull`):

```console
$ logforge generate -c 200000 -f apache_combined --benchmark
estimated time: 0.35s (measured)
```

The estimate is measured, not a hardcoded per-log constant, and it divides by the
worker count when parallel mode would engage. Anomaly injection is excluded from
the sample so the measurement cannot disturb a later run's anomaly RNG stream.

`--dry-run` is the other pre-flight: it resolves the config, prints it with
origins, and generates nothing. It does not estimate time or size.

## Re-measuring these numbers

```bash
scripts/measure_performance.sh                       # 1M records, all rows
COUNT=100000 FORMATS=json scripts/measure_performance.sh
```

The script prints provenance (machine, OS, Python, LogForge version) and one
`--stats-json` block per configuration. Paste the results into
`docs/_includes/perf.md`, which is the single source for both this page and the
README, then run `python scripts/gen_docs_samples.py` to sync the README copy.
CI checks that the two agree.

## Honest limitations

- **Nothing here is a rate limiter.** `--rate` shapes timestamps; it does not
  pace writes. LogForge generates as fast as it can. If you need 500 real
  logs/second arriving in real time, pipe through something that paces.
- **`peak_cpu_usage_percent` is often `0.0`** for short runs — it is sampled, and
  a run that finishes in 80 ms may not be sampled at all. Do not build a check on
  it.
- **`bytes_written` is 0 for `/dev/null`** and counts *compressed* bytes when
  compression is on.
- **Numbers do not transfer between machines.** Python version, disk, and core
  count all move them. Measure yours.
