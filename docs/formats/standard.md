# `standard`

The plainest thing that is still a log line: a timestamp, a level, and a message,
separated by ` - `. It is the default format and the cheapest to render, which
makes it the right choice when you need volume rather than fidelity.

**Consumed by:** human eyeballs, `grep`, `awk`, and the kind of ad-hoc regex
parser you write in five minutes. No standard third-party parser targets it,
because it is not a standard.

## Sample output

Generated with:

```bash
logforge preview -f standard -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/standard.txt"
```

## Fields

| Field | Source | Example |
|---|---|---|
| `timestamp` | record, rendered with `timestamp_format` | `2026-03-01 09:00:00` |
| `level` | record | `WARNING` |
| `message` | record | `Slow query: 1809ms` |

Everything else in the record — `custom_fields`, `component`, `session_id` — is
**dropped**. `standard` has three columns and no way to express a fourth. Use
[`json`](json.md), [`logfmt`](logfmt.md) or [`custom`](custom.md) if you need the
extra fields.

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `timestamp_format` | `str` | `%Y-%m-%d %H:%M:%S` | `strftime` pattern for the timestamp column |

The default deliberately omits sub-second precision and the UTC offset. Add them
if your parser wants them:

```bash
logforge preview -f standard -c 2 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-option 'timestamp_format=%Y-%m-%dT%H:%M:%S.%f%z'
```

```text
2026-03-01T09:00:00.000000+0000 - WARNING - Slow query: 1809ms
2026-03-01T09:00:05.515810+0000 - INFO - User whitetodd logged in
```

## Grammar

```text
^(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) - (?P<level>[A-Z]+) - (?P<message>.*)$
```

That regex holds for the default `timestamp_format` only; change the option and
the timestamp group changes with it. The conformance tests in `tests/conformance/`
assert the shipped output against this pattern.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) are visible in `standard`, because
they all rewrite `level` and `message`:

```text
--8<-- "docs/_samples/standard-anomalies.txt"
```

`--annotate` has **no visible effect** on `standard`: the flattened
`anomaly_type` / `anomaly_severity` / `anomaly_correlation_id` fields land in the
record, and `standard` drops every field outside its three columns. Use
`--labels-out` — see [Out-of-band labels](../anomalies/labels.md).

## Known limitations

- Three columns, full stop. Structured fields are silently dropped.
- ` - ` is also a legal substring of a message, so a naive split on ` - ` can
  over-split. Anchor your regex, or use a format with real delimiters.
- No header line, no schema, no way for a consumer to discover the columns.
