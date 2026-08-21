# Precedence

Three sources, one order:

```text
defaults  <  --config file  <  flags you actually typed
```

"Actually typed" is the important part. LogForge asks click which
`ParameterSource` each option came from and only overrides the config file for
options whose source is the command line — so a flag left alone does **not**
clobber your file with its default, and a flag you typed wins even when its value
happens to equal the default.

## Worked example

```yaml
# p.yaml
total_logs: 2
seed: 20260820
time:
  start_time: '2026-03-01T09:00:00+00:00'
  end_time: '2026-03-01T09:00:12+00:00'
output:
  format: json
```

The file alone gives JSON:

```console
$ logforge generate --config p.yaml -q
{"timestamp":"2026-03-01T09:00:00+00:00","level":"WARNING","message":"Slow query: 1809ms","thread_id":20}
{"timestamp":"2026-03-01T09:00:05.515810+00:00","level":"INFO","message":"User whitetodd logged in","thread_id":31,"session_id":"2b919d06-fd53-4a12-98bf-5aacb897fcbf","request_id":"9bbf2270-9894-43b6-8dc3-8c9279c86d31"}
```

`-f standard` is the *default* format, and typing it still beats the file:

```console
$ logforge generate --config p.yaml -f standard -q
2026-03-01 09:00:00 - WARNING - Slow query: 1809ms
2026-03-01 09:00:05 - INFO - User whitetodd logged in
```

In 1.0.0 this was the other way round: every unset flag's default was merged in as
if you had typed it, so `--config` was overridden by defaults you never asked for
and most of the file was ignored.

## Seeing where a value came from

`--dry-run` prints the resolved config with an origin column:

```console
$ logforge generate --config p.yaml -c 3 --dry-run
Time: 3 logs (given) over 12s (derived) at 0.25 logs/s (derived) from
      2026-03-01T09:00:00+00:00 to 2026-03-01T09:00:12+00:00 [UTC, even, jitter 10%]
                       Resolved configuration (dry run)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┓
┃ Setting                   ┃ Value                            ┃ Origin      ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━┩
│ total_logs                │ 3                                │ cli         │
│ seed                      │ 20,260,820                       │ config-file │
│ time.start_time           │ 2026-03-01T09:00:00Z             │ config-file │
│ time.end_time             │ 2026-03-01T09:00:12Z             │ config-file │
│ time.duration             │ 12s                              │ default     │
│ time.rate                 │ 0.25                             │ default     │
```

Three origins: `cli`, `config-file`, `default`. `--print-config` carries the same
information as JSON under an `origins` key, which is the machine-readable version.

Note `time.duration` and `time.rate` above: they show as `default` because nobody
*set* them — they were derived from the anchored window and the count. The header
line is the authoritative summary and labels each leg `(given)`, `(derived)` or
`(default)`.

## Derived values are not "given"

The volume triangle (`total_logs` / `time.duration` / `time.rate`) and the window
triangle (`start_time` / `end_time` / `duration`) each hold three legs of which
you may set at most two. A derived leg is written back into the resolved config
but is *not* marked as given, which is what makes this legal:

```console
$ logforge generate --config p.yaml -c 3 -q | tail -1
{"timestamp":"2026-03-01T09:00:07.911283+00:00","level":"INFO","message":"User rebecca85 logged in"}
```

`-c 3` re-derives the rate from the window instead of colliding with the rate the
previous resolution wrote back. Setting two legs yourself and having them disagree
is still an error — see [Time and volume](time.md#the-two-triangles).

## Nested and structured options

Some flags set one key inside a nested mapping. Those merge **per key**, not
whole-mapping:

```yaml
# fo.yaml
output:
  format: csv
  format_options:
    fields: [level, message]
```

```console
$ logforge generate --config fo.yaml --format-option 'delimiter=;' --quiet
level;message
WARNING;Slow query: 1809ms
INFO;User whitetodd logged in
```

`fields` survived the file, `delimiter` came from the flag.

Within `format_options` the order is:

```text
defaults  <  config file  <  --format-options  <  --format-option  <  --template
```

`--format-option` wins over `--format-options` regardless of the order you type
them, and `--template` (for `-f custom`) wins over both. See
[`format_options`](../formats/format-options.md).

## Flags that replace rather than merge

| Flag | Behaviour |
|---|---|
| `--level-dist '<json>'` | replaces `level_distribution.levels` entirely |
| `--custom-fields '<json>'` | replaces `custom_fields` entirely |
| `--message-templates <file>` | replaces `message_templates` entirely |
| `--anomaly-config <file>` | replaces `anomaly_config` entirely |

These take a whole mapping, so there is no per-key merge to do: if you pass
`--level-dist '{"INFO": 1}'`, `INFO` is your only level. Merge into the file, not
on the command line.

## Flags that set a nested key

| Flag | Sets |
|---|---|
| `-c/--count` | `total_logs` |
| `-f/--format` | `output.format` |
| `-o/--output` | `output.file_path` |
| `--force` / `--append` | `output.if_exists` = `overwrite` / `append` |
| `--compression` | `output.compression` |
| `--max-file-size`, `--rotation-count` | `output.max_file_size`, `output.rotation_count` |
| `--labels-out`, `--labels-format` | `output.labels_path`, `output.labels_format` |
| `--annotate` | `output.annotate_anomalies` = `true` |
| `--start-time`, `--end-time`, `--duration`, `--rate` | the matching `time.*` |
| `--distribution`, `--timezone`, `--jitter` | the matching `time.*` |
| `--batch-size`, `--workers` | `performance.*` |
| `--anomalies`, `--anomaly-rate` | `anomaly_config.enabled`, `anomaly_config.base_rate` |
| `--template` | `output.format_options.template` |

`--force` and `--append` are mutually exclusive, and both are shorthand for the
config's `output.if_exists`. See the [output guide](../guides/output.md).

## One validation pass

The merged mapping is validated **once**, by
`LogConfig.from_mapping`. Nothing is validated twice and nothing is validated
before the merge, which is why an error message always describes the config you
effectively asked for rather than an intermediate state.

The same rule applies if you build configs in Python: merge first, validate once.
Mutating an already-validated `LogConfig` has sharp edges documented in the
[Python API reference](../reference/python-api.md).
