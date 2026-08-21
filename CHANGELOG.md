# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] — unreleased

A correctness release. Most of the work went into making LogForge stop lying:
config keys that did nothing are gone rather than ignored, the time model has one
resolution path instead of four, generator metadata no longer leaks into the log
lines it is imitating, and the documented throughput figure is now a measurement
instead of a marketing number.

**Read the Removed and Changed sections before upgrading.** Configuration files
written for 1.0.0 may fail to load — deliberately, and with the replacement field
named in the error message.

### Added

- **YAML configuration files.** `--config app.yaml` works alongside JSON;
  `--config-format {json,yaml}` overrides extension sniffing. `pyyaml` is now a
  required dependency.
- **`time.rate`, `time.distribution`, `time.distribution_params`,
  `time.timezone`, `time.jitter`.** Volume is a triangle of `total_logs`,
  `time.duration` and `time.rate`: give any two and the third is derived. Over-
  specifying all three is an error that shows you the arithmetic.
- **Out-of-band anomaly labels.** `--labels-out labels.jsonl` (or
  `output.labels_path`) writes ground truth — line number, timestamp, type,
  severity, correlation id — to a sidecar file in `jsonl` or `csv`. This is the
  supported path for building labelled ML datasets.
- **`--annotate` / `output.annotate_anomalies`** to opt back into the inline
  `anomaly` key.
- **`output.if_exists`** with `error` / `overwrite` / `append`, plus `--force`
  and `--append` flags.
- **`output.format_options`** for per-format settings, validated per format
  rather than silently dropped.
- **New commands:** `preview` (a handful of sample lines for a format, no file
  written) and `completion` (bash/zsh/fish scripts printed to stdout).
- **`--dry-run`** prints the fully resolved configuration with the origin of
  every value — default, config file, or flag — and generates nothing.
- **`--stats-json PATH`** (`-` for stdout) writes machine-readable run
  statistics.
- **Configuration advisories.** Non-fatal problems are now reported instead of
  guessed at: level weights that do not sum to 1 and were normalized, a `.gz`
  path with no compression set, a label path with anomalies disabled, and a
  pinned `--seed` on a window anchored to "now".
- **`LogConfig` API:** `from_mapping`, `to_mapping`, `from_file`, `to_file`,
  `resolve_time`, `config_warnings`, `volume_origins`, `revalidated`.
- **A documentation site** (`mkdocs.yml`, `docs/`) with a page per format
  carrying real generated output, an anomaly reference, an ML dataset cookbook,
  and a generated CLI reference.

### Changed

- **Timestamps are timezone-aware, UTC by default.** `time.timezone` accepts
  `UTC`, `local`, IANA names, and fixed offsets. Apache and Nginx output now
  carries `+0000` where 1.0.0 emitted an empty offset preceded by a stray space.
- **`output.annotate_anomalies` defaults to `false`.** The `anomaly` key is no
  longer present in output records unless you ask for it. This changes the
  default bytes of every anomaly-enabled run; use `--labels-out` for ground truth
  or `--annotate` for the old behaviour.
- **`output.if_exists` defaults to `error`.** `logforge generate -o out.log`
  twice in a row now fails the second time instead of silently truncating.
- **Unknown configuration keys are errors** (`extra="forbid"`). A typo used to be
  a setting that quietly did nothing.
- **Validation fires on assignment** (`validate_assignment=True`). Code that
  mutated a `LogConfig` and relied on validators being skipped now raises.
- **The default time window is `[now - duration, now]`.** 1.0.0 used
  `[now - duration, now + duration]`, which produced a window twice the requested
  duration, half of it in the future.
- **`level_distribution.levels` no longer has to sum to 1.0.** Values are
  relative weights and are normalized; a set that looks like probabilities but
  does not sum to 1 gets a warning naming the effective values. Configs that were
  previously rejected now load; previously-accepted configs behave identically.
- **`output.compression` without `output.file_path` is an error** instead of
  being silently ignored, with the `| gzip >` pipe spelled out in the message.
- **`output.format` and `output.compression` are `StrEnum`-typed.** `==`, `in`
  and `isinstance(x, str)` all still work; identity checks against string
  literals do not.
- **Anomaly pattern rates combine with `max()`** against the base rate rather
  than replacing it, and a pattern outside its active window contributes 0.
- **`syslog`'s `facility` and `hostname` options pin every line when set.** Left
  unset, each record's own generated value is used — 1.0.0 pinned `localhost` and
  `<134>` unconditionally, and the intermediate fix went too far the other way and
  left both options unreachable from the CLI.
- **Four more anomaly types are on by default** — `privilege_escalation`,
  `resource_exhaustion`, `network_error` and `geographic_anomaly`, bringing the
  default `anomaly_types` map to 15. All four were already named in the default
  `format_mappings` but missing from `anomaly_types`, and the two tables
  intersect, so `syslog` advertised five relevant types and emitted two while
  `apache_combined` advertised six and emitted five. Anomaly-enabled runs now
  produce a wider mix of types for the same seed.
- **`--annotate` widens the `csv` column list** with `anomaly_type`,
  `anomaly_severity` and `anomaly_correlation_id`, so the flag has a visible
  effect on a fixed-column format. An explicit `fields` option still wins.
- **`to_file()` writes human durations:** `duration: 1d`, `correlation_window:
  5m`, `max_file_size` as an integer number of bytes.
- **`logforge benchmark` prints statistics to stderr**, so its panel cannot
  contaminate piped output, and grades against `--target-rate` only if you supply
  one. There is no built-in "expected" throughput any more.
- **`list-formats` shows a sample line per format**, `validate-config` prints the
  resolved time model and the origin of every value, `analyze` reports only what
  it actually read (no extrapolation to the whole file), and `init-config` writes
  a slim starter file instead of a dump of every default.
- **The README's performance claim.** The unsupported "250K+ logs/second" is
  gone. In its place is a table of measured runs with the machine, OS, Python
  version and exact command stated, including the ~5x cost of a pinned `--seed`
  that the old number quietly omitted.

### Removed

Each removal fails loudly on load and names its replacement.

- **`log_levels`** (top level) — use `level_distribution.levels`.
- **`time.interval`** — numeric `interval: N` becomes `time.rate: 1/N`;
  `interval: "uniform" | "normal" | "exponential"` becomes `time.distribution`;
  `interval: "poisson"` becomes `time.distribution: "exponential"`.
- **`performance.use_numpy`** — numpy is a hard dependency and every array path
  was already unconditional; the flag never had an effect.
- **`performance.memory_limit`** — never had an effect. Use
  `performance.batch_size`.
- **`performance.precompute_timestamps`** — setting it to `false` discarded the
  whole time model.
- **Anomaly pattern `start_time`** — renamed to `start_offset`, because it was
  always an offset from the start of the run rather than an absolute time.
- **`LogConfig.get_logs_per_second()`, `get_total_duration()`,
  `get_effective_start_time()`, `get_effective_end_time()`** — four helpers that
  each recomputed a different subset of the time model. Use
  `LogConfig.resolve_time()`.

### Fixed

- Anomaly injection no longer writes the `anomaly` key into records that are
  supposed to look like production logs (see Changed).
- The default time window is no longer half in the future.
- Formatter options passed for a format that does not support them are rejected
  instead of dropped.
- A pinned `--seed` now produces byte-identical output regardless of
  `--workers` and `--batch-size`.
- Compression is applied at the path you gave rather than being silently skipped
  for stdout.
- **`logs_per_second` no longer reports `0` for a fast run on Windows.**
  Durations were measured with `time.time()`, whose granularity there is about
  15.6 ms, so a run that finished inside one tick measured exactly zero seconds
  and divided down to a zero rate. All elapsed-time measurement now uses
  `time.perf_counter()`, which is monotonic and sub-microsecond on every
  platform — and immune to an NTP step mid-run.

### Documented, not fixed

Honest limitations, all covered in the docs:

- **Peak memory scales with `total_logs`**, roughly 60 MB per million records,
  because one timestamp object is materialized per record up front.
  `--batch-size` barely moves it. Split very large runs across processes.
- **Rotation discards data that labels point at.** `--max-file-size` with
  `--labels-out` leaves labels referring to lines in dropped segments.
- **`--append` label line numbers are relative to the run**, not to the file you
  appended to.
- **`--rate` shapes timestamps, not the wall clock.** LogForge always generates as
  fast as it can; pipe through a pacer if you need real-time delivery.
- **Option *values* mostly do not shell-complete** (`-f <TAB>` offers nothing);
  option names and `completion <TAB>` do.

### Packaging

- `requires-python = ">=3.12"`, tested on 3.12, 3.13 and 3.14 (Linux, plus
  macOS and Windows on 3.12).
- New required dependency: `pyyaml>=6.0`.
- `black`'s `target-version` corrected from `py38` (which the project has never
  supported) to the versions actually supported.

## [1.0.0] — 2025-07-04

First public release: 11 output formats, anomaly injection with temporal
patterns, parallel generation, compression and rotation, a Click CLI and a
JSON config file.

[1.1.0]: https://github.com/josesolisrosales/logforge/compare/1.0.0...HEAD
[1.0.0]: https://github.com/josesolisrosales/logforge/releases/tag/1.0.0
