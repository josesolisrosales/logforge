# Configuration files

Everything the CLI can do, a file can do. JSON and YAML are both first-class, and
the format is inferred from the extension (`.json`, `.yaml`, `.yml`).

## Start from a generated one

Do not write a config from scratch — generate one and edit it:

```console
$ logforge init-config -o logforge.yaml -f csv -c 100 --seed 7 --config-format yaml
slim configuration written to /path/to/logforge.yaml
```

```yaml
total_logs: 100
seed: 7
time:
  duration: 1d
output:
  format: csv
  file_path: null
```

That is the whole file. `init-config` writes only what you asked for plus the
essentials, because a starter config listing all 40-odd settings is a starter
config nobody edits.

For the full surface — every field, every default, ready to edit — use `--full`,
which writes 162 lines instead of 7:

```console
$ logforge init-config -o logforge-full.yaml --full --config-format yaml
full configuration written to /path/to/logforge-full.yaml
```

## Use it

```bash
logforge generate --config logforge.yaml
```

Flags you type still win. See [Precedence](precedence.md).

## Validate it

```console
$ logforge validate-config logforge.yaml
warning: --seed is set but the time window is anchored to 'now'; output will differ between runs. Pin --start-time or --end-time for byte-identical output.
Time: 100 logs (given) over 1d (given) at 0.00115741 logs/s (derived) from
      2026-08-19T21:43:50.560805+00:00 to 2026-08-20T21:43:50.560805+00:00 [UTC, even, jitter 10%]
```

followed by a table of every resolved setting. `validate-config` exits non-zero on
an invalid file, which makes it a usable pre-commit or CI check. It takes one file
at a time, so loop:

```bash
for cfg in configs/*.yaml; do logforge validate-config "$cfg" || exit 1; done
```

`generate --validate-only` is the equivalent when the config comes partly from
flags, and `generate --dry-run` additionally shows **where each value came from**
(see [Precedence](precedence.md)).

## Shape

Six top-level keys, four of them nested sections:

```yaml
total_logs: 100000
seed: 20260820

level_distribution:      # relative weights; also the level vocabulary
  INFO: 0.9
  ERROR: 0.1

time:                    # window, rate, distribution, timezone
  start_time: '2026-03-01T00:00:00+00:00'
  duration: 1h

output:                  # format, destination, rotation, labels
  format: json
  file_path: app.jsonl
  if_exists: overwrite

performance:             # batch size, workers
  batch_size: 50000

custom_fields:           # merged into every record
  service: checkout
  env: staging

message_templates:       # per level, or '*' for a fallback
  '*': ['something happened']

anomaly_config:          # off by default
  enabled: true
  base_rate: 0.02
```

Full field-by-field detail in the [Reference](reference.md).

`level_distribution` accepts both the bare mapping above and the explicit
`{levels: {...}}` form; they are identical.

## Unknown keys are errors

Every model rejects extra keys (`extra="forbid"` on all of them):

```console
$ logforge validate-config bad.json
Configuration error:
  verbose: Extra inputs are not permitted
```

This is a deliberate 1.1.0 change. In 1.0.0 a typo like `total_log: 5000000` was
accepted and ignored, and you got 1000 lines with no indication why.

Keys removed in 1.1.0 get a message that tells you what to write instead, rather
than the generic one:

```console
$ logforge validate-config old.json
Configuration error:
  <config>: 'log_levels' has been removed; level_distribution.levels is now
the single source of truth for the level vocabulary. Rewrite:
"level_distribution": {"INFO": 0.9, "ERROR": 0.1}
```

The full list of removed keys is in the [changelog](../changelog.md).

## Save the config a run actually used

```bash
logforge generate -c 5000 --rate 250 --seed 7 --print-config > resolved.json
```

`--print-config` writes the fully resolved config as JSON, plus an `origins` map
saying whether each value came from a flag, the file, or a default. Strip
`origins` and you have a config file that reproduces the run:

```bash
logforge generate -c 5000 --rate 250 --seed 7 --print-config \
  | python -c 'import json,sys; json.dump(json.load(sys.stdin)["config"], sys.stdout, indent=2)' \
  > repro.json

logforge generate --config repro.json
```

Round-tripping is guaranteed: a printed config re-validates without edits. (In
1.0.0 it did not — `time.jitter` was emitted for distributions that reject it,
and a saved config failed to load.)

## Warnings

Non-fatal problems are reported and the run continues:

```console
$ logforge validate-config weights.json
╭────────────────────────── Configuration warnings ──────────────────────────╮
│ warning: level_distribution.levels sums to 0.950, not 1.0; weights were    │
│ normalized (effective: INFO=0.947, ERROR=0.053).                           │
╰────────────────────────────────────────────────────────────────────────────╯
```

There are four:

| Warning | Cause |
|---|---|
| level weights normalized | weights all `<= 1` but not summing to 1 — probably meant to be probabilities |
| file will be written uncompressed | `file_path` ends in `.gz`/`.bz2`/`.xz` with no `compression` |
| label file will be empty | `labels_path` set but anomalies disabled |
| output will differ between runs | `seed` set but the window is anchored to `now` |

The last one is the one to care about. See [Determinism](../getting-started/determinism.md).

## Errors you are likely to hit

`total_logs`, `time.duration` and `time.rate` are three legs of one triangle;
give at most two:

```console
Configuration error:
  <config>: Inconsistent volume: total_logs=1000 over time.duration=1h implies
time.rate=0.277778/s, but time.rate=5/s was given. Specify at most two of
total_logs, time.duration, time.rate.
```

Same for the window (`start_time`, `end_time`, `duration`):

```console
Configuration error:
  <config>: Inconsistent time window: time.start_time..time.end_time spans 1h,
but time.duration is 2h. Specify at most two of time.start_time,
time.end_time, time.duration.
```

Both are new in 1.1.0. Previously the extra leg was silently ignored, so a config
that said `rate: 5` produced something else entirely. See [Time and
volume](time.md).

## YAML and JSON gotchas

- **Quote your timestamps.** Unquoted `2026-03-01T00:00:00+00:00` is a YAML
  timestamp, which mostly works, but unquoted `09:00` is *sexagesimal* in
  YAML 1.1. Quote them and stop thinking about it.
- **Quote a `'|'` delimiter** — bare `|` starts a YAML block scalar.
- **`null` means "unset"**, and for `output.file_path` unset means stdout.
- **A malformed file is reported with the parser's line and column**, as a CLI
  usage error rather than a traceback:

    ```console
    $ logforge validate-config broken.yaml
    Error: Invalid value for 'CONFIG_FILE': Invalid YAML in '/tmp/broken.yaml': while parsing a block mapping
      in "<unicode string>", line 4, column 2:
         bad
         ^
    ```

- **An unknown extension is an error**, not a guess:

    ```console
    $ logforge validate-config logforge.conf
    Error: Invalid value for 'CONFIG_FILE': Cannot infer the config format from 'logforge.conf'. Use a .json, .yaml or .yml extension, or pass --config-format.
    ```

    `--config-format json|yaml` overrides the inference.

## From Python

```python
from logforge.core.config import LogConfig

config = LogConfig.from_file("logforge.yaml")
config = LogConfig.from_mapping({"total_logs": 100, "output": {"format": "json"}})
config.to_file("saved.yaml")
```

`from_mapping` is the single validation entry point — every other loader funnels
through it. See the [Python API](../reference/python-api.md) for the mutation
rules, which matter more than they look like they do.
