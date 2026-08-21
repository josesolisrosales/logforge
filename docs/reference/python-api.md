# Python API

The importable surface is deliberately small. Four names, and everything else is
an implementation detail that may move between releases:

```python
from logforge import LogConfig, LogFormat, LogGenerator, __version__
```

```pycon
>>> import logforge
>>> logforge.__all__
['LogGenerator', 'LogFormat', 'LogConfig', '__version__']
```

If you find yourself importing from `logforge.core.*`, you are using a private
API. It exists, it is typed, and it is not covered by any stability promise.

!!! tip "The CLI is usually the better tool"
    Anything you can do here you can do with `logforge generate`, including
    [config files](../configuration/files.md), [label sidecars](../anomalies/labels.md)
    and compression. Reach for the API when you need records *in memory* — feeding
    a parser under test, a stream consumer, or a training loop — rather than a
    file.

## `LogConfig`

A Pydantic v2 model. Construct it from keyword arguments, a mapping, or a file:

```python
from logforge import LogConfig

config = LogConfig(
    total_logs=5,
    seed=42,
    time={"start_time": "2026-01-01T00:00:00+00:00", "duration": "1h"},
    output={"format": "json"},
)
```

| Constructor | Use |
|---|---|
| `LogConfig(**kwargs)` | literal code; nested dicts are coerced |
| `LogConfig.from_mapping(dict)` | data that arrived as a dict (env, API, YAML you parsed yourself) |
| `LogConfig.from_file(path)` | a `.json` / `.yaml` / `.yml` file |
| `config.to_mapping()` / `config.to_file(path)` | serialize |
| `config.revalidated()` | a fresh, fully re-resolved copy |

Validation is strict in both directions: unknown keys are rejected, and so is
assignment after construction.

```pycon
>>> from pydantic import ValidationError
>>> try:
...     LogConfig(total_logs=5, log_levels={"INFO": 1.0})
... except ValidationError as exc:
...     print(exc.errors()[0]["msg"])
Value error, 'log_levels' has been removed; level_distribution.levels is now the single source of truth for the level vocabulary. Rewrite: "level_distribution": {"INFO": 0.9, "ERROR": 0.1}
```

Because `validate_assignment=True`, mutating a config validates immediately
rather than at generation time. Build a new config (or `model_copy`) instead of
poking at an existing one.

### Resolving the time model

`resolve_time()` is pure — no clock read unless the window is unanchored, and
idempotent either way. It returns the resolved `(start, end, duration, count,
rate, distribution, tz)` that generation will use:

```pycon
>>> resolved = config.resolve_time()
>>> resolved.count, resolved.duration, resolved.start.isoformat(), resolved.end.isoformat()
(1000, datetime.timedelta(seconds=3600), '2026-01-01T00:00:00+00:00', '2026-01-01T01:00:00+00:00')
```

The 1.0.0 helpers `get_logs_per_second()`, `get_total_duration()`,
`get_effective_start_time()` and `get_effective_end_time()` are gone; each of them
recomputed a different subset of this. See
[Time, count and rate](../configuration/time.md).

### Advisories

`config_warnings()` returns the same non-fatal advisories the CLI prints. Pure,
no IO — call it before you generate and surface them however you like:

```pycon
>>> LogConfig(total_logs=10, output={"file_path": "out.gz"}).config_warnings()
["output.file_path ends in '.gz' but output.compression is not set; the file will be written uncompressed."]
```

## `LogGenerator`

```python
from logforge import LogGenerator

generator = LogGenerator(config)
```

Construction is not free: the generator resolves the time model and materializes
the timestamp for every record, so build it once per config and reuse it. That
also means peak memory scales with `total_logs` — see
[Performance](../guides/performance.md#-batch-size).

### Records in memory

`generate_batch(count, start_idx=0)` yields **dicts**, not strings:

```pycon
>>> for record in generator.generate_batch(3):
...     print(record["timestamp"].isoformat(), record["level"], record["message"])
2026-01-01T00:00:39.449671+00:00 DEBUG Debug message: fetch completed
2026-01-01T00:11:51.198495+00:00 WARNING Slow query: 3887ms
2026-01-01T00:24:51.638100+00:00 WARNING Slow query: 2456ms
```

`start_idx` is the record's global index, and record *n* is identical however you
cut the batches — `generate_batch(1000)` and ten `generate_batch(100, i*100)`
calls produce the same 1000 records. That is what makes parallel generation
deterministic, and it is the contract to rely on if you shard work yourself.

To get the text a file would contain, hand a record to the configured formatter:

```pycon
>>> for record in generator.generate_batch(2):
...     print(generator.formatter.format(record))
{"timestamp":"2026-01-01T00:00:39.449671+00:00","level":"DEBUG","message":"Debug message: fetch completed","component":"auth"}
{"timestamp":"2026-01-01T00:11:51.198495+00:00","level":"WARNING","message":"Slow query: 3887ms"}
```

`generate_single_log(timestamp=None, level=None)` makes exactly one record. The
first argument is a **timestamp, not an index**; it defaults to the end of the
resolved window and never to `datetime.now()`:

```pycon
>>> from datetime import datetime, timezone
>>> generator.generate_single_log(datetime(2026, 1, 1, tzinfo=timezone.utc))
{'timestamp': datetime.datetime(2026, 1, 1, 0, 0, tzinfo=datetime.timezone.utc), 'level': 'DEBUG', 'message': 'Debug message: flush completed', 'session_id': 'e7896325-7dff-4fbe-9631-bead4e611a87', 'trace_id': '3ac3a4aa-afbb-4859-beb2-10c53df12656'}
```

It is a convenience for tests, not a way to build a corpus. Unlike
`generate_batch`, it does **not** re-seed per record, so its content depends on
whatever RNG state the generator happens to be in — two consecutive calls with
the same timestamp return different records, and there is no index you can use to
reproduce one. When you need reproducibility, use `generate_batch(1, index)`.

### Writing a file

`generate()` runs the whole configured pipeline — batching, parallelism,
compression, rotation, label sidecar — and writes wherever `output` says:

```python
config = LogConfig(
    total_logs=1000,
    seed=42,
    time={"start_time": "2026-01-01T00:00:00+00:00", "duration": "1h"},
    output={"file_path": "app.log", "format": "json", "if_exists": "overwrite"},
)
generator = LogGenerator(config)
generator.generate()
```

It takes an optional `progress_callback`. With no `file_path` it writes to stdout,
which is rarely what you want from library code.

Label sidecars work the same way as on the CLI:

```python
config = LogConfig(
    total_logs=2000,
    seed=7,
    time={"start_time": "2026-01-01T00:00:00+00:00", "duration": "1h"},
    output={
        "file_path": "labelled.jsonl",
        "format": "json",
        "labels_path": "labelled.labels.jsonl",
        "if_exists": "overwrite",
    },
    anomaly_config={"enabled": True, "base_rate": 0.05},
)
LogGenerator(config).generate()
```

That run wrote 98 label lines for 2000 records. See
[Out-of-band labels](../anomalies/labels.md).

### Statistics and estimates

```pycon
>>> stats = generator.get_performance_stats()
>>> stats["total_logs_generated"], round(stats["logs_per_second"])
(1000, 53011)
>>> sorted(stats)
['cpu_usage_avg', 'cpu_usage_max', 'cpu_usage_min', 'duration_seconds', 'logs_per_second', 'memory_usage_avg', 'memory_usage_max', 'memory_usage_min', 'peak_cpu_usage_percent', 'peak_memory_usage_mb', 'system_cpu_usage_avg', 'system_cpu_usage_max', 'system_cpu_usage_min', 'system_memory_usage_avg', 'system_memory_usage_max', 'system_memory_usage_min', 'total_logs_generated']
```

This is **not** identical to `--stats-json`: the CLI adds `bytes_written`,
`output_files` and `anomalies_injected`, which the raw dict does not carry. Do not
write a script against one and expect the other.

`estimate_generation_time()` measures a small sample and extrapolates —
`0.0283` seconds for the config above. `validate_config()` returns a list of
problems and `[]` when there are none.

## `LogFormat`

A `StrEnum`, so it compares and formats as a string while still being
enumerable:

```pycon
>>> from logforge import LogFormat
>>> LogFormat.JSON == "json"
True
>>> [f.value for f in LogFormat][:4]
['standard', 'json', 'apache_common', 'apache_combined']
```

`output.format` accepts either the enum or the plain string. Identity checks
(`config.output.format is "json"`) do not work and never did; use `==`.

## Gotchas

- **Model equality is stricter than data equality.** `LogConfig.from_file(p)` of a
  file you just wrote compares `to_mapping()`-equal to the original but `==`-unequal,
  because a round trip turns a *derived* `time.rate` into a *given* one. Compare
  `to_mapping()`, not models:

    ```pycon
    >>> config.to_file("saved.yaml")
    >>> reloaded = LogConfig.from_file("saved.yaml")
    >>> reloaded.to_mapping() == config.to_mapping()
    True
    >>> reloaded == config
    False
    >>> config.volume_origins()["rate"], reloaded.volume_origins()["rate"]
    ('derived', 'given')
    ```

- **`generate()` respects `if_exists`.** The default is `error`, so a second call
  raises rather than truncating. Set `if_exists="overwrite"` in library code that
  is supposed to be idempotent.
- **Timestamps are timezone-aware.** Every `record["timestamp"]` is an aware
  `datetime`, UTC unless `time.timezone` says otherwise. Comparing one to a naive
  `datetime` raises `TypeError`.
- **`records` are dicts with optional keys.** `component`, `session_id`,
  `request_id`, `thread_id` and friends appear probabilistically. Use
  `record.get(...)`.
- **Seeded output is stable within a release, not across releases.** If you assert
  on exact bytes, pin the version.
