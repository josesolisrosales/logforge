# LogForge

LogForge generates log files. Not "log-like text" — bytes that real parsers
accept, over a time window you control, reproducibly.

It exists for three jobs:

1. **Testing log pipelines.** Feed a known corpus into Fluent Bit, Vector,
   Logstash, Loki or GoAccess and assert on what comes out.
2. **Load and capacity work.** Produce a million Apache lines with a known size
   distribution without hitting a real service.
3. **ML dataset creation.** Inject anomalies at a known rate and get the ground
   truth in a **separate** file, so a classifier has to learn from the log text
   rather than from a label you accidentally left in it.

## The three things worth knowing first

**Determinism is a contract, not a side effect.**
Pin `--seed` *and* the time window and you get identical bytes — across runs,
across `--batch-size`, across `--workers`, and regardless of your local `TZ`.
See [Determinism](getting-started/determinism.md).

**Anomaly labels live outside the log.**
`annotate_anomalies` defaults to `false`. The generated line carries no
`anomaly` key; `--labels-out` writes the labels to a sidecar keyed by line
number. See [Out-of-band labels](anomalies/labels.md).

**Every timestamp is timezone-aware.**
Apache lines carry a real `+0000`, RFC3164 syslog has a space-padded day, GELF
`timestamp` is a numeric epoch. See [Core concepts](getting-started/concepts.md).

## 60 seconds

```bash
pip install logforge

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

Then [the quick start](getting-started/quickstart.md).

## Where to go

| If you want to… | Read |
|---|---|
| install it | [Installation](getting-started/installation.md) |
| generate your first useful file | [Quick start](getting-started/quickstart.md) |
| know what a "record" is | [Core concepts](getting-started/concepts.md) |
| get byte-identical output | [Determinism](getting-started/determinism.md) |
| pick a format | [Format overview](formats/index.md) |
| tune a format's rendering | [Format options](formats/format-options.md) |
| write a config file | [Config files](configuration/files.md) |
| know which flag wins | [CLI and config precedence](configuration/precedence.md) |
| control the time window | [Time, count and rate](configuration/time.md) |
| build a labelled dataset | [ML dataset cookbook](anomalies/ml-cookbook.md) |
| compress or rotate output | [Output guide](guides/output.md) |
| know how fast it is | [Performance](guides/performance.md) |
| wire it into a pipeline | [Using LogForge in CI](guides/ci.md) |
| complete commands in your shell | [Shell completion](guides/completion.md) |
| work out what an error means | [Troubleshooting](guides/troubleshooting.md) |
| look up a flag | [CLI reference](reference/cli.md) |
| drive it from Python | [Python API](reference/python-api.md) |

## What LogForge is not

- Not a log *shipper*. It writes files and stdout; your pipeline does the rest.
- Not a replay tool. It does not read a real corpus and imitate it.
- Not a coherent-narrative simulator. Records are independent draws; there is no
  cross-line session storyline and no entity that persists across lines.

The last point matters for ML work, so it is stated again, in context, in the
[cookbook](anomalies/ml-cookbook.md#what-logforge-does-not-give-you).
