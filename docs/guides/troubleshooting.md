# Troubleshooting

Symptoms, in the order people hit them. Every message below is copied from a real
run of this version.

## "It refuses to write my file"

```console
$ logforge generate -c 5 -o app.log
Output error: Output file 'app.log' already exists. Pass --force to overwrite
it, --append to append to it, or set output.if_exists.
```

Deliberate, and new in 1.1.0 — 1.0.0 truncated silently. Pick one:
`--force` to replace, `--append` to add, or `output.if_exists` in the config file.
See [Output](output.md#existing-files-are-not-overwritten).

## "Two seeded runs still differ"

Most likely you pinned the seed but not the window:

```console
$ logforge generate -c 3 -f json --anomalies --seed 5 -q
warning: --seed is set but the time window is anchored to 'now'; output will
differ between runs. Pin --start-time or --end-time for byte-identical output.
```

`--seed` fixes the *content*; the timestamps still hang off whatever "now" was.
Pin both:

```bash
logforge generate -c 3 -f json --seed 5 --start-time 2026-01-01T00:00:00+00:00 --duration 1h
```

Determinism holds across worker counts and batch sizes but **not** across
LogForge versions or formatter changes. See
[Determinism](../getting-started/determinism.md).

## "The `anomaly` key disappeared from my output"

Also deliberate, also new in 1.1.0: `output.annotate_anomalies` now defaults to
`false`, so anomaly-enabled runs no longer leak generator metadata into the log
lines they are pretending to be.

```console
$ logforge generate -c 3 -f json --anomalies --anomaly-rate 1.0 --seed 5 -q | head -1
{"timestamp":"2026-08-19T22:49:47.236054+00:00","level":"WARNING","message":"Request to /dashboard/metrics/rollup took 13945.823ms, 193.7x the 72ms baseline","thread_id":32,"response_time":13945.823}
```

Two ways back:

- `--labels-out labels.jsonl` — the supported path. Ground truth lands in a
  separate file and your logs stay realistic. See
  [Out-of-band labels](../anomalies/labels.md).
- `--annotate` — restores the old inline key, extras and all:

```console
$ logforge generate -c 3 -f json --anomalies --anomaly-rate 1.0 --annotate --seed 5 -q | head -1
{"timestamp":"...","level":"WARNING","message":"Request to /dashboard/metrics/rollup took 13945.823ms, 193.7x the 72ms baseline","thread_id":32,"response_time":13945.823,"anomaly":{"type":"high_latency","severity":0.4784076736670474,"correlation_id":"corr_0001","response_time":13945.823,"normal_response_time":72,"anomaly_multiplier":193.692,"endpoint":"/dashboard/metrics/rollup"}}
```

## "My config file stopped loading"

1.1.0 forbids unknown keys instead of ignoring them. A typo is now an error
rather than a setting that quietly did nothing:

```console
$ logforge validate-config bad.json
Configuration error:
  totl_logs: Extra inputs are not permitted
```

Six fields were removed outright. Each one names its replacement:

| Removed | Message says | Use |
|---|---|---|
| `log_levels` | `'log_levels' has been removed; level_distribution.levels is now the single source of truth…` | `level_distribution.levels` |
| `time.interval` | `time.interval has been removed. A numeric 'interval: N' becomes 'time.rate: 1/N'…` | `time.rate` / `time.distribution` |
| `performance.use_numpy` | `…numpy is a hard dependency and every array path is unconditional, so the flag never had an effect.` | delete it |
| `performance.memory_limit` | `…it never had an effect and a portable per-worker memory cap does not exist. Use performance.batch_size…` | `performance.batch_size` |
| `performance.precompute_timestamps` | `…setting it to false discarded the whole time model.` | delete it |
| pattern `start_time` | `'start_time' in an anomaly pattern has been renamed to 'start_offset'…` | `start_offset` |

`logforge validate-config FILE` is the fast way to check a file: it resolves,
reports, and exits non-zero without generating anything.

## "Inconsistent volume"

```console
$ logforge generate -c 1000 --duration 1h --rate 5
Configuration error:
  <config>: Inconsistent volume: total_logs=1000 over time.duration=1h implies
time.rate=0.277778/s, but time.rate=5/s was given. Specify at most two of
total_logs, time.duration, time.rate.
```

Count, duration and rate form a triangle: any two determine the third. Give two,
never three. See [Time, count and rate](../configuration/time.md).

## "My levels came out wrong"

Values in `level_distribution.levels` are **relative weights**, normalized for
you. If they look like probabilities but do not sum to 1, LogForge says so:

```console
$ logforge generate --config lv2.yaml -q --force
warning: level_distribution.levels sums to 0.900, not 1.0; weights were
normalized (effective: INFO=0.889, ERROR=0.111).
```

`{INFO: 5, ERROR: 99}` is legal and means 5 % INFO — not a mistake, and no
warning, because those are clearly weights rather than probabilities.

## "It says the label file will be empty"

```console
$ logforge generate --config nolabels.yaml -q --force
warning: output.labels_path is set but anomaly_config.enabled is false;
the label file will be empty.
```

Labels are ground truth about injected anomalies; with injection off there is
nothing to record. Add `--anomalies` / `anomaly_config.enabled: true`.

## "Label line numbers do not match my log file"

Three known causes, all documented in
[Out-of-band labels](../anomalies/labels.md):

- **Rotation.** `--max-file-size` discards earlier segments; the labels still
  number the full logical stream. Do not rotate a file you intend to label.
- **`--append`.** Line numbers are relative to the run, not to the file you
  appended to. Add the previous line count yourself.
- **A CSV header.** Numbers are physical lines including the header row, so the
  first data row is line 2.

## "It is much slower than the benchmark says"

Check `--seed` first. Re-seeding per record is what makes runs reproducible and
it costs roughly 5x:

| | 1 000 000 `standard` |
|---|---|
| `--seed 1`, 1 worker | 21.2 s |
| no seed, 1 worker | 3.9 s |

Then check the worker count: parallel mode engages automatically only above
100 000 logs, and `--labels-out` forces sequential generation. Full numbers and
the reasoning in [Performance](performance.md).

## "It used more memory than I expected"

Peak RSS grows with the **record count**, roughly 60 MB per million: 175 MB at
1 000 000 records, 793 MB at 10 000 000. `--batch-size` barely moves it (the same
10 M run peaked at 758 MB with a 10x smaller batch), because the generator
materializes one timestamp per record when it starts.

LogForge does warn about the batching component up front:

```console
$ logforge generate -c 600000 -f json -o /dev/null --batch-size 200000 --workers 8 -q --force
warning: High memory usage expected (~3125MB) - consider reducing batch size
or workers
```

If a run is getting OOM-killed, **split it** into several processes with disjoint
`--start-time`/`--end-time` windows. Tuning `--batch-size` will not save a run
that is too large for the machine. Numbers in
[Performance](performance.md#-batch-size).

## "`--rate` does not slow it down"

`--rate` shapes the *timestamps in the output*, not the wall clock. LogForge
always generates as fast as it can. If you need logs arriving in real time, pipe
through a pacer:

```bash
logforge generate -f json -c 100000 | pv -L 10k
```

## "Compression did nothing" / "the file is not a `.gz`"

LogForge writes the compressed stream at exactly the path you gave and does not
add a suffix, so `-o app.log --compression gzip` is a gzip file named `app.log`.
The reverse mistake gets a warning:

```console
$ logforge generate -c 5 -o w.log.gz -q --force
warning: output.file_path ends in '.gz' but output.compression is not set;
the file will be written uncompressed.
```

Compression to stdout is rejected rather than ignored — pipe through `gzip`
instead. See [Compression](output.md#compression).

## "Bash completion does not work on macOS"

macOS ships bash 3.2; the script needs 4.4, and the exit code is still `0` so a
redirect looks successful:

```console
$ logforge completion bash > out.bash
Shell completion is not supported for Bash versions older than 4.4.
```

Use zsh, or `brew install bash`. See [Shell completion](completion.md).

## Reading the exit code

| Code | Means |
|---|---|
| `0` | success |
| `1` | LogForge rejected the run (config error, output file exists) |
| `2` | Click rejected the command line (unknown option, unknown format, bad duration) |

## Still stuck

`logforge generate --dry-run` prints the fully resolved configuration with the
origin of every value (default, config file, or flag) and generates nothing. It
answers "why is it using *that*?" faster than reading precedence rules — see
[CLI and config precedence](../configuration/precedence.md).

If the resolved config looks right and the output still does not, that is a bug
worth filing: [open an issue](https://github.com/josesolisrosales/logforge/issues)
with the `--dry-run` output and the LogForge version from `logforge --version`.
