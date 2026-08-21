# Using LogForge in CI

Two jobs LogForge is good at in a pipeline: **producing fixtures** your tests
consume, and **validating the configs** that produce them. It is a poor fit for a
throughput gate on shared runners — see the last section.

## Exit codes

Everything below depends on these. All four were observed on this version:

| Code | Means | Example |
|---|---|---|
| `0` | success | a completed `generate`, a `validate-config` that passed |
| `1` | LogForge rejected the run | bad config, unknown key, output file exists |
| `2` | Click rejected the command line | unknown option, unknown format, bad `--duration` |

```console
$ logforge generate -c 5 -o a.log -q ; echo "exit $?"
Output error: Output file 'a.log' already exists. Pass --force to overwrite
it, --append to append to it, or set output.if_exists.
exit 1
```

`1` versus `2` matters: `2` means *you* typed something wrong and no amount of
retrying will help, while `1` can be a legitimate "the file is already there"
that `--force` resolves.

## Validating configs

If you commit config files, validate them. `validate-config` resolves the file,
prints what it derived, and exits non-zero if anything is wrong — it generates
nothing:

```console
$ logforge validate-config fixtures.yaml ; echo "exit $?"
Time: 5,000 logs (given) over 1h (given) at 1.39 logs/s (derived) from
      2026-01-01T00:00:00+00:00 to 2026-01-01T01:00:00+00:00 [UTC, even, jitter 10%]
                            Resolved configuration
...
exit 0
```

A config that uses a field removed in 1.1.0 fails with the rewrite instruction,
which is exactly what you want in a pull request:

```console
$ logforge validate-config broken.yaml ; echo "exit $?"
Configuration error:
  performance: performance.memory_limit has been removed; it never had an
effect and a portable per-worker memory cap does not exist. Use
performance.batch_size to bound memory.
exit 1
```

```yaml title=".github/workflows/fixtures.yml (fragment)"
- name: Validate log configs
  run: |
    for f in test/configs/*.yaml; do
      logforge validate-config "$f"
    done
```

The loop works because a failure exits non-zero and `set -e` is the default for
`run:` blocks in GitHub Actions.

## Generating fixtures reproducibly

Pin a `seed` and pin the time window. Both matter: without `seed` the content
moves, and without `start_time` the window is relative to *now*, so yesterday's
fixture and today's differ.

```yaml title="test/configs/fixtures.yaml"
total_logs: 5000
seed: 42
time:
  start_time: '2026-01-01T00:00:00+00:00'
  duration: 1h
output:
  file_path: fixtures.log
  format: json
  if_exists: overwrite
anomaly_config:
  enabled: true
  base_rate: 0.02
```

```console
$ logforge generate --config test/configs/fixtures.yaml -o a.log --force -q
$ logforge generate --config test/configs/fixtures.yaml -o b.log --force -q
$ cmp a.log b.log && echo identical
identical
```

Two runs of that config produced byte-identical files here. See
[Determinism](../getting-started/determinism.md) for what the guarantee does and
does not cover.

`if_exists: overwrite` (or `--force`) is the right choice inside CI, where the
workspace may be a warm cache. Leave the default `error` for local use, where
clobbering a file you meant to keep is the worse failure.

## Generate, or commit the output?

| | Commit the fixture | Generate in CI |
|---|---|---|
| Review diff when generation changes | yes — you see it | no — silent |
| Repo size | grows | flat |
| Needs LogForge at test time | no | yes |
| Catches a LogForge upgrade changing bytes | yes, loudly | no |

Committing the file and regenerating it in a scheduled job is the honest middle:
the diff shows up in a pull request rather than inside a green test run. If you
do that, pin the version — `pip install 'logforge==1.1.0'`, not `>=`. Formatter
output is only guaranteed stable within a release.

```yaml title=".github/workflows/regen-fixtures.yml (fragment)"
- run: pip install 'logforge==1.1.0'
- run: logforge generate --config test/configs/fixtures.yaml --force -q
- run: git diff --exit-code test/fixtures/    # fails if the bytes moved
```

## Labelled datasets in CI

A [label sidecar](../anomalies/labels.md) is two files that must stay in sync.
Regenerate both in the same step, never one:

```bash
logforge generate --config test/configs/fixtures.yaml \
  -o fixtures.log --labels-out fixtures.labels.jsonl --force -q
```

Also assert the invariant, because a config edit that turns anomalies off leaves
you with an empty label file and a green build:

```console
$ wc -l < fixtures.labels.jsonl
     104
$ test "$(wc -l < fixtures.labels.jsonl)" -gt 0
```

LogForge warns in that case, but a warning in CI logs is a warning nobody reads.

## Throughput checks: read this before you add one

`--stats-json` gives you machine-readable numbers per run:

```bash
logforge generate -c 200000 -f json -o /dev/null --stats-json stats.json -q --force
```

```json
{"total_logs_generated": 200000, "duration_seconds": 1.988814115524292, "logs_per_second": 100562.43991775769}
```

That 200 000-record run measured 100 562 logs/s. On the same machine, minutes
apart, a 1 000 000-record run of the same format measured 340 699 logs/s (see
[Performance](performance.md)) — 3.4x apart, because start-up cost is amortized
over 5x more records and because nothing else was competing. On a hosted runner
the spread is wider still.

So:

- **Do not gate on an absolute number.** It will fail on a noisy Tuesday and
  teach everyone to re-run the job.
- If you must track throughput, record `logs_per_second` as an artifact and look
  at the trend, or compare against a floor so low it only catches a real
  regression (an order of magnitude, not 10 %).
- Do not gate on `peak_cpu_usage_percent`; it is sampled and reads `0.0` for
  short runs.
- Fix `-c`, `-f`, `--workers`, `--batch-size` and `--seed` if you compare at
  all. Changing any of them changes the number by more than most regressions
  would.

## Container images

LogForge itself is pure Python; its dependencies (`orjson`, `numpy`,
`pydantic-core`) ship binary wheels, so a slim base image is usually enough:

```dockerfile
FROM python:3.12-slim
RUN pip install --no-cache-dir 'logforge==1.1.0'
ENTRYPOINT ["logforge"]
```

Streaming to stdout is the natural container mode — no volume, no `--force`:

```bash
docker run --rm logforge generate -f json -c 10000
```
