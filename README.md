# LogForge

A log generator for testing, simulation, and ML dataset creation. Deterministic
output, eleven wire formats that real parsers accept, and out-of-band anomaly
labels.

[![PyPI](https://img.shields.io/pypi/v/logforge.svg)](https://pypi.org/project/logforge/)
[![Python Support](https://img.shields.io/pypi/pyversions/logforge.svg)](https://pypi.org/project/logforge/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Tests](https://github.com/josesolisrosales/logforge/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/josesolisrosales/logforge/actions/workflows/test.yml)
[![Code Quality](https://github.com/josesolisrosales/logforge/actions/workflows/code-quality.yml/badge.svg?branch=main)](https://github.com/josesolisrosales/logforge/actions/workflows/code-quality.yml)
[![codecov](https://codecov.io/gh/josesolisrosales/logforge/branch/main/graph/badge.svg)](https://codecov.io/gh/josesolisrosales/logforge)

## Features

- **Fast enough to be boring**: a million `standard` lines in 3.9 s
  single-process, 2.1 s across eight cores, on the machine named under
  [Performance](#performance). Pinning `--seed` for reproducibility costs about
  5x. Measured numbers and the exact command are there; `logforge benchmark`
  gives you yours.
- **Eleven formats**: `standard`, `json`, `apache_common`, `apache_combined`,
  `nginx`, `syslog`, `csv`, `logfmt`, `gelf`, `cef`, `custom` — each one
  documented with real generated output.
- **Parser-compatible**: Apache/Nginx lines carry a real UTC offset and pass
  `COMBINEDAPACHELOG` grok; syslog is RFC3164 with a space-padded day; GELF
  additional fields are scalars.
- **Deterministic**: pin `--seed` and the time window and you get identical
  bytes, independent of `--batch-size`, `--workers`, and the local `TZ`.
- **Anomaly injection**: 20 anomaly types with temporal patterns (burst,
  gradual, periodic, spike) and correlated event groups.
- **Labels without leakage**: `--labels-out` writes a JSONL/CSV sidecar keyed by
  line number, so the log text carries no give-away label.
- **Configurable**: JSON or YAML config files, with explicit CLI flags taking
  precedence over file values.
- **Timezone-aware**: every timestamp is tz-aware; `--timezone` takes `UTC`,
  `local`, an IANA name, or a fixed offset.

## Installation

```bash
pip install logforge
```

Requires Python 3.12 or newer.

## Quick start

Five JSON lines to stdout, reproducible because both the seed and the window are
pinned:

```bash
logforge generate -f json -c 5 --seed 42 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-01T00:05:00+00:00
```

```json
{"timestamp":"2026-03-01T00:00:03.287473+00:00","level":"DEBUG","message":"Debug message: fetch completed","component":"auth"}
{"timestamp":"2026-03-01T00:00:59.266541+00:00","level":"WARNING","message":"Slow query: 3887ms"}
{"timestamp":"2026-03-01T00:02:04.303175+00:00","level":"WARNING","message":"Slow query: 2456ms","session_id":"d56bdc0f-6d49-435b-a05e-981fda84d260","request_id":"e8112568-5912-487b-8c71-0307af991704"}
{"timestamp":"2026-03-01T00:03:02.368416+00:00","level":"INFO","message":"User rhill logged in"}
{"timestamp":"2026-03-01T00:03:55.130128+00:00","level":"CRITICAL","message":"System overload","request_id":"90874397-ec9e-400c-bef6-b8affed237ef"}
```

The progress bar and the statistics panel go to **stderr**, so piping stdout is
safe.

A larger run to a file:

```bash
logforge generate --count 1000000 --format json --output logs.jsonl \
  --seed 42 --duration 7d
```

> [!NOTE]
> With only `--duration`, the window ends at *now*, so a pinned `--seed` still
> yields different bytes on every run. LogForge warns about exactly this. Pin
> `--start-time`/`--end-time` when you need reproducibility.

`--output` refuses to overwrite an existing file; pass `--force` to replace it or
`--append` to add to it.

Compressed Apache logs:

```bash
logforge generate --count 500000 --format apache_common \
  --output access.log.gz --compression gzip --seed 42 --duration 1d
```

LogForge writes the compressed stream to exactly the path you name — it does not
append `.gz` for you. Compression to stdout is an error; pipe through `gzip`
instead.

Benchmark your own machine:

```bash
logforge benchmark --count 1000000 --format json --iterations 3
```

### Python API

```python
from logforge import LogConfig, LogGenerator

config = LogConfig(
    total_logs=1000,
    seed=42,
    time={
        "start_time": "2026-03-01T00:00:00+00:00",
        "end_time": "2026-03-01T01:00:00+00:00",
    },
    output={"format": "json", "file_path": "app.jsonl", "if_exists": "overwrite"},
)

generator = LogGenerator(config)
generator.generate()

stats = generator.get_performance_stats()
print(f"{stats['total_logs_generated']} logs in {stats['duration_seconds']:.2f}s")
print(f"{stats['logs_per_second']:,.0f} logs/second")
```

`generate()` never closes `sys.stdout`, so the generator is reusable inside a
longer-lived process.

## Supported log formats

`logforge list-formats` renders this same table, and `logforge preview -f <fmt>`
prints a handful of lines for any of them. Every sample below is real generated
output.

| Format | Description | Sample |
|---|---|---|
| `standard` | `timestamp - level - message` | `2026-03-01 09:00:00 - WARNING - Slow query: 1809ms` |
| `json` | One JSON object per line | `{"timestamp":"2026-03-01T09:00:00+00:00","level":"WARNING","message":"Slow query: 1809ms","thread_id":20}` |
| `apache_common` | Apache Common Log Format | `172.22.55.61 - eflores [01/Mar/2026:09:00:00 +0000] "GET /blog HTTP/1.1" 502 1500` |
| `apache_combined` | CLF plus referer and user agent | `… "GET /blog HTTP/1.1" 502 1500 "http://swanson.com/tagshomepage.html" "Opera/9.78…"` |
| `nginx` | Nginx `combined` access log | `… "GET /blog HTTP/1.1" 502 1500 "http://swanson.com/tagshomepage.html" "Opera/9.78…"` |
| `syslog` | RFC3164 syslog | `<188>Mar  1 09:00:00 laptop-02.maldonado.net nodejs[4526]: Slow query: 1809ms` |
| `csv` | Comma-separated, with a header row | `2026-03-01T09:00:00+00:00,WARNING,Slow query: 1809ms` |
| `logfmt` | `key=value` pairs | `timestamp=2026-03-01T09:00:00+00:00 level=WARNING message="Slow query: 1809ms" thread_id=20` |
| `gelf` | Graylog Extended Log Format | `{"version":"1.1","host":"localhost","timestamp":1772355600.0,"level":4,"short_message":"Slow query: 1809ms","_thread_id":20}` |
| `cef` | ArcSight Common Event Format | `CEF:0\|LogForge\|LogGenerator\|1.0\|0\|LogGenerator Event 0\|6\|rt=1772355600000 msg=Slow query: 1809ms` |
| `custom` | Your own `str.format` template | `2026-03-01T09:00:00+00:00 [WARNING] Slow query: 1809ms` |

Per-format field tables, `format_options`, grammars, and anomaly behaviour live
in [`docs/formats/`](docs/formats/index.md).

## Configuration

Write a starter file and edit it:

```bash
logforge init-config -o config.json          # essentials only
logforge init-config -o config.yaml --full --config-format yaml
```

The slim version is exactly this:

```json
{
  "total_logs": 1000,
  "seed": null,
  "time": {
    "duration": "1d"
  },
  "output": {
    "format": "standard",
    "file_path": null
  }
}
```

Use it, and override any field from the command line:

```bash
logforge generate --config config.json --count 5000 -f json
```

Precedence is **defaults < config file < flags you actually typed**, resolved
through click's `ParameterSource`. `--config config.json -c 5000` yields 5000
logs even when the file says otherwise.

Unknown keys are rejected rather than ignored, and values are validated on
assignment. To see what a run resolved to before generating anything:

```bash
logforge generate --config config.json --count 500 --dry-run
```

Full field reference: [`docs/configuration/reference.md`](docs/configuration/reference.md).
YAML is supported wherever JSON is.

## Anomalies and ML datasets

```bash
logforge generate -f json -c 200000 --seed 42 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-08T00:00:00+00:00 \
  --anomalies --anomaly-rate 0.03 \
  --labels-out labels.jsonl --output corpus.jsonl
```

**Anomaly labels are not written into the log line.** `annotate_anomalies`
defaults to `false`, so the generated text looks like an ordinary log and a model
cannot cheat by spotting an `anomaly` key. Labels go to the `--labels-out`
sidecar instead, keyed by 1-based line number:

```json
{"line": 4, "timestamp": "2026-03-01T00:00:09.191368+00:00", "type": "high_latency", "severity": 0.34604601156797327, "correlation_id": null}
{"line": 55, "timestamp": "2026-03-01T00:02:43.420084+00:00", "type": "memory_spike", "severity": 0.4209558686367647, "correlation_id": null}
```

That run labelled 5 942 of 200 000 lines (3.0 %, as asked). `correlation_id` is
`null` for a standalone anomaly and shared by the members of a correlated group.

Pass `--annotate` if you want the 1.0.0 behaviour of an in-line label — it is
useful for eyeballing output and useless for training.

The full walkthrough, including the join, a time-based split, and a baseline
classifier, is in the
[ML dataset cookbook](docs/anomalies/ml-cookbook.md).

## Performance

<!-- perf:begin -->
<!-- Canonical source: docs/_includes/perf.md. Regenerate the numbers with
     scripts/measure_performance.sh, then run scripts/gen_docs_samples.py to
     copy this block into README.md. Do not hand-edit the copy in README.md. -->
Every number below came from one run of the command shown, on one machine.

| | |
|---|---|
| Measured | 2026-08-20 |
| LogForge | 1.1.0 pre-release (working tree) |
| Machine | Apple M4 Max, 14 cores, 36 GiB RAM |
| OS | macOS 26.6.1 (build 25G76) |
| Python | 3.14.0 (CPython, Clang 20.1.4) |

```bash
logforge generate -c 1000000 -f standard --seed 1 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-02T00:00:00+00:00 \
  -o "$(python -c 'import os; print(os.devnull)')" \
  --workers 1 --batch-size 100000 --stats-json - --quiet --force
```

| Format | Count | `--seed` | Workers | Wall (s) | Lines/s | Peak RSS (MB) |
|---|---|---|---|---|---|---|
| `standard` | 1 000 000 | pinned | 1 | 21.2 | 47 215 | 173 |
| `standard` | 1 000 000 | none | 1 | 3.9 | 253 291 | 175 |
| `standard` | 1 000 000 | pinned | 8 (auto) | 5.7 | 176 723 | 208 |
| `standard` | 1 000 000 | none | 8 (auto) | 2.1 | 484 453 | 231 |
| `json` | 1 000 000 | pinned | 1 | 20.6 | 48 597 | 183 |
| `json` | 1 000 000 | none | 1 | 2.9 | 340 699 | 182 |
| `apache_combined` | 1 000 000 | pinned | 1 | 24.6 | 40 710 | 229 |
| `apache_combined` | 1 000 000 | none | 1 | 6.7 | 149 013 | 228 |

Two things dominate, and neither is the formatter:

**Reproducibility costs about 5x.** A pinned `--seed` re-seeds the RNG once per
record so output depends only on `(seed, index)` and not on batching or worker
count. That is what makes byte-identical runs possible, and it is why the seeded
rows are slower. Drop `--seed` when you only need volume.

**Parallel mode is a real win rather than a rounding error.** Workers default to
`min(cpu_count, 8)` and engage automatically above 100 000 logs; `--workers 1`
opts out. Seeded, 8 workers finished 3.7x faster in wall-clock time; unseeded,
1.9x.

**Peak memory grows with the record count, not with `--batch-size`.** Measured on
`standard`, unseeded, one worker: 175 MB at 1 000 000 records, 244 MB at 2 M,
450 MB at 5 M, 793 MB at 10 M — roughly 60 MB per million. Dropping
`--batch-size` from 100 000 to the default 10 000 changed the 10 M figure by 4 %
(793 MB → 758 MB), so batching is not what holds the memory: the generator
materializes one timestamp object per record up front. Budget for it before you
ask for 100 M lines in one process.

These numbers are one machine's. Run `logforge benchmark` on yours.
<!-- perf:end -->

In descending order of impact: a pinned `--seed` (~5x), worker count (2-4x),
the formatter (`apache_combined` costs about 1.7x `standard`), then compression.
`--batch-size` is not a throughput lever. See
[`docs/guides/performance.md`](docs/guides/performance.md) for the caveats and
for how to reproduce the table.

## Documentation

The full site is in [`docs/`](docs/index.md) and builds with
`mkdocs build --strict`:

```bash
pip install -e ".[docs]"
mkdocs serve
```

Highlights: [quick start](docs/getting-started/quickstart.md) ·
[determinism contract](docs/getting-started/determinism.md) ·
[format catalog](docs/formats/index.md) ·
[config reference](docs/configuration/reference.md) ·
[ML cookbook](docs/anomalies/ml-cookbook.md) ·
[CLI reference](docs/reference/cli.md)

## Development

```bash
git clone https://github.com/josesolisrosales/logforge.git
cd logforge
pip install -e ".[dev,docs]"
python -m pytest
```

Quality gates, all of which must pass locally before a PR — the same commands CI
runs:

```bash
black --check --diff src/logforge tests examples
isort --check-only --diff src/logforge tests examples
flake8 src/logforge tests examples
mypy src/logforge tests
bandit -c pyproject.toml -r src/logforge
python scripts/gen_docs_samples.py --check
mkdocs build --strict
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the rest, including the
no-escape-hatch rule and what a complete "add a format" PR contains.

## Changelog

See [CHANGELOG.md](CHANGELOG.md). 1.1.0 contains breaking changes — read that
section before upgrading a pinned pipeline.

## License

MIT. See [LICENSE](LICENSE).

## Acknowledgments

Built with [Click](https://click.palletsprojects.com/),
[Rich](https://github.com/Textualize/rich),
[Faker](https://faker.readthedocs.io/), and
[Pydantic](https://docs.pydantic.dev/).
