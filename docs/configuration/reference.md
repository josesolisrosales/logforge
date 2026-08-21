# Configuration reference

Every field, its type, its default. Unknown keys are rejected everywhere
(`extra="forbid"`), and validation re-runs on assignment
(`validate_assignment=True`).

## Top level

| Key | Type | Default | Notes |
|---|---|---|---|
| `total_logs` | `int > 0` | `1000` | one leg of the [volume triangle](time.md#the-two-triangles) |
| `seed` | `int` or `null` | `null` | see [Determinism](../getting-started/determinism.md) |
| `level_distribution` | mapping | see below | the level **vocabulary** and weights |
| `time` | section | see below | window, rate, placement |
| `output` | section | see below | format and destination |
| `performance` | section | see below | batching and workers |
| `custom_fields` | mapping | `{}` | merged into every record verbatim |
| `message_templates` | mapping | see [Message templates](message-templates.md) | per level, `'*'` fallback |
| `anomaly_config` | section | disabled | see [Anomalies](../anomalies/index.md) |

## `level_distribution`

```yaml
level_distribution:      # bare mapping
  INFO: 0.9
  ERROR: 0.1
```

```yaml
level_distribution:      # equivalent explicit form
  levels:
    INFO: 0.9
    ERROR: 0.1
```

| Key | Type | Default |
|---|---|---|
| `levels` | `dict[str, float >= 0]` | `{DEBUG: 0.25, INFO: 0.60, WARNING: 0.12, ERROR: 0.025, CRITICAL: 0.005}` |

- The **keys are the level vocabulary.** There is no separate `log_levels` list any
  more; whatever you put here is what appears in the output.
- Values are **relative weights**, normalised to sum to 1. `{INFO: 9, ERROR: 1}`
  means 90 % / 10 %.
- Must be non-empty, all weights `>= 0`, at least one `> 0`.
- If every weight is `<= 1` and the total is not within 0.01 of 1.0, you get a
  warning naming the effective probabilities — that pattern almost always means a
  typo in something meant to be a probability distribution.
- Every level needs [message templates](message-templates.md) (or a `'*'`
  fallback).

## `time`

| Key | Type | Default | Notes |
|---|---|---|---|
| `start_time` | ISO-8601 datetime or `null` | `null` | naive values are read in `timezone` |
| `end_time` | ISO-8601 datetime or `null` | `null` | defaults to `now` |
| `duration` | [duration](time.md#durations) or `null` | `1d` when nothing else fixes it | |
| `rate` | `float > 0` or `null` | derived | logs per second; `'500'`, `'30/m'` |
| `distribution` | `even` \| `uniform` \| `normal` \| `exponential` | `even` | [placement](time.md#timestamps-inside-the-window) |
| `distribution_params` | `dict[str, float]` | `{}` | `normal` only: `center`, `sigma` |
| `timezone` | `str` | `UTC` | `UTC`, `local`, IANA name, `+05:30` |
| `jitter` | `0.0`-`1.0` | `0.1` | **`even` only** |

Removed in 1.1.0: **`time.interval`**. A numeric `interval: N` becomes
`rate: 1/N`; `interval: "uniform"`/`"normal"`/`"exponential"` becomes
`distribution`; `interval: "poisson"` becomes `distribution: "exponential"`.

## `output`

| Key | Type | Default | Notes |
|---|---|---|---|
| `file_path` | path or `null` | `null` | `null` = stdout |
| `format` | [format name](../formats/index.md) | `standard` | |
| `format_options` | mapping | `{}` | [per format](../formats/format-options.md) |
| `compression` | `gzip` \| `bz2` \| `lzma` or `null` | `null` | **requires `file_path`** |
| `buffer_size` | `int > 0` | `65536` | write buffer, bytes |
| `if_exists` | `error` \| `overwrite` \| `append` | `error` | see [Output](../guides/output.md) |
| `max_file_size` | byte size or `null` | `null` | `'100MB'`; enables rotation |
| `rotation_count` | `int > 0` | `5` | segments kept |
| `labels_path` | path or `null` | `null` | anomaly [label sidecar](../anomalies/labels.md); requires `file_path` |
| `labels_format` | `jsonl` \| `csv` | `jsonl` | |
| `annotate_anomalies` | `bool` | `false` | in-line labels: **label leakage** |

Cross-field rules:

- `compression` without `file_path` is an error — compressed output to stdout is
  not supported. Pipe instead: `logforge generate … | gzip > out.log.gz`.
- `labels_path` without `file_path` is an error: label line numbers are only
  meaningful against a written file.
- `labels_path` must differ from `file_path`.
- A `file_path` ending in `.gz`/`.bz2`/`.xz` with no `compression` warns.
- `labels_path` with anomalies disabled warns.

Defaults that changed in 1.1.0: `if_exists` was effectively `overwrite` (silent
truncation) and is now `error`; `annotate_anomalies` was `true` and is now `false`.

## `performance`

| Key | Type | Default | Notes |
|---|---|---|---|
| `batch_size` | `int > 0` | `10000` | records held per batch; does not bound total memory ([why](../guides/performance.md#-batch-size)) |
| `workers` | `int > 0` or `null` | `null` | `null` = auto-detect |

Removed in 1.1.0: **`use_numpy`** (numpy is a hard dependency and every array path
is unconditional), **`memory_limit`** (never had an effect), and
**`precompute_timestamps`** (setting it false discarded the time model).

See the [performance guide](../guides/performance.md) for what these actually do
to throughput.

## `anomaly_config`

| Key | Type | Default | Notes |
|---|---|---|---|
| `enabled` | `bool` | `false` | |
| `seed` | `int` or `null` | `null` | falls back to the top-level `seed` |
| `base_rate` | `0.0`-`1.0` | `0.05` | fraction of records made anomalous |
| `patterns` | list | `[]` | [temporal patterns](../anomalies/patterns.md) |
| `anomaly_types` | `dict[type, {...}]` | 15 types weighted | [types](../anomalies/types.md) |
| `format_mappings` | `dict[format, [type]]` | 4 formats | which types suit which format |
| `correlation_probability` | `0.0`-`1.0` | `0.3` | chance a record joins a correlation group |
| `correlation_window` | duration | `5m` | correlation grouping window |

### `anomaly_types[<type>]`

| Key | Type | Default |
|---|---|---|
| `weight` | `float >= 0` | `1.0` (the built-in map overrides per type) |
| `severity_range` | `(float, float)` | `(0.1, 1.0)` |
| `format_specific` | mapping | `{}` |
| `correlation_groups` | `list[str]` | `[]` |

`severity_range` must satisfy `0 <= low <= high <= 1`. The 15 types enabled by
default and their weights:

| Type | Weight | | Type | Weight |
|---|---|---|---|---|
| `failed_auth` | 0.30 | | `resource_exhaustion` | 0.15 |
| `brute_force` | 0.25 | | `slow_query` | 0.10 |
| `suspicious_access` | 0.20 | | `database_error` | 0.10 |
| `privilege_escalation` | 0.20 | | `network_error` | 0.10 |
| `high_latency` | 0.20 | | `user_behavior` | 0.10 |
| `memory_spike` | 0.20 | | `geographic_anomaly` | 0.10 |
| `unusual_volume` | 0.15 | | | |
| `service_unavailable` | 0.15 | | | |
| `cpu_spike` | 0.15 | | | |

Every type named in the default `format_mappings` is in this map, so no mapping
entry is dead. The other five types (`data_exfiltration`, `injection_attack`,
`timeout_cascade`, `disk_full`, `time_anomaly`) are implemented but off by
default: add them to `anomaly_types` with a weight. All 20 are listed in
[Anomaly types](../anomalies/types.md).

### `patterns[]`

| Key | Type | Default | Notes |
|---|---|---|---|
| `pattern_type` | `constant` \| `burst` \| `gradual_increase` \| `gradual_decrease` \| `periodic` \| `spike` | required | |
| `anomaly_types` | `list[type]` | required | which types this pattern injects |
| `base_rate` | `float` | required | rate outside the pattern |
| `peak_rate` | `float` or `null` | `null` | must be `>= base_rate` |
| `duration` | duration or `null` | `null` | pattern length |
| `start_offset` | duration or `null` | `null` | offset from the window start |
| `period` | duration or `null` | `null` | `periodic` only |

Renamed in 1.1.0: `patterns[].start_time` → **`start_offset`**. It was always an
offset into the window, never an absolute time, and the old name made every config
using it wrong in a way that could not be detected.

## Removed keys, all together

| 1.0.0 key | Replacement |
|---|---|
| `log_levels` | `level_distribution` keys |
| `time.interval` | `time.rate` or `time.distribution` |
| `performance.use_numpy` | — (numpy always used) |
| `performance.memory_limit` | `performance.batch_size` |
| `performance.precompute_timestamps` | — (timestamps always from the time model) |
| `anomaly_config.patterns[].start_time` | `start_offset` |

Each produces a targeted error naming its replacement rather than the generic
"extra inputs are not permitted", so an old config tells you exactly what to
change.

## Also gone: four helper methods

`LogConfig.get_logs_per_second()`, `get_total_duration()`,
`get_effective_start_time()` and `get_effective_end_time()` were removed. They each
read the clock independently, so two calls in one run disagreed. Use
`config.resolve_time()` once and read `ResolvedTime.start`, `.end`, `.duration`,
`.count` and `.rate`. See the [Python API](../reference/python-api.md).
