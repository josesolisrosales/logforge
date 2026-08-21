# `logfmt`

Space-separated `key=value` pairs, the convention Heroku popularised and Go's
`log/slog` text handler follows. Halfway between `standard` and `json`: human
readable, machine parseable, no punctuation tax.

**Consumed by:** Grafana Loki's `logfmt` parser, Vector's `parse_logfmt`,
`lnav`, Promtail pipelines, and Go tooling generally.

## Sample output

```bash
logforge preview -f logfmt -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/logfmt.txt"
```

## Fields

Every key in the record, in insertion order: `timestamp`, `level`, `message`,
then contextual extras, then `custom_fields`. Like [`json`](json.md), nothing is
dropped.

Values are rendered as flat scalars and quoted when they need it — never as a
Python `repr`:

| Record value | Emitted |
|---|---|
| `Slow query: 1809ms` (contains a space) | `message="Slow query: 1809ms"` |
| `WARNING` | `level=WARNING` |
| `20` | `thread_id=20` |
| `True` | `key=true` |
| `None` | `key=""` |
| a `datetime` | ISO-8601 with offset, unquoted |
| a dict or list | compact JSON, quoted |

A value is quoted if it is empty or contains a space, a `"`, an `=`, a tab, or a
newline. Inside quotes, `\`, `"`, `\r`, `\n` and `\t` are backslash-escaped.

## `format_options`

None.

## Grammar

```text
(?P<key>[^\s=]+)=(?P<value>"(?:[^"\\]|\\.)*"|[^\s]*)
```

Applied repeatedly across the line. In Loki:

```logql
{job="logforge"} | logfmt | level="ERROR"
```

The conformance suite in `tests/conformance/` asserts that every line
round-trips: parsing it back yields the record's key set, and every value
containing a space came out quoted.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) are visible. Because `logfmt`
preserves the whole record, the numeric fields anomaly handlers set
(`response_time`, `status`, `size`) show up as their own keys:

```text
--8<-- "docs/_samples/logfmt-anomalies.txt"
```

With `--annotate`, `logfmt` gets the **flattened** label — three scalar keys, not
a nested object, because logfmt has no nesting:

```text
timestamp=2026-03-01T00:00:01.643736+00:00 level=CRITICAL message="Privilege escalation for user etl-runner: user -> root via sudo" component=auth anomaly_type=privilege_escalation anomaly_severity=0.876417 anomaly_correlation_id=corr_0001
```

Note `anomaly_correlation_id=""` on records whose anomaly has no correlation
group — an empty quoted value rather than a bare `=`, so the pair still parses.

## Known limitations

- Keys are emitted verbatim. A `custom_fields` key containing a space or an `=`
  produces a line that logfmt parsers will mis-split. LogForge does not validate
  or rewrite your key names.
- No nesting. Structured `custom_fields` are flattened to compact JSON inside a
  quoted string, which parses as one opaque value.
- Not a registered standard — implementations disagree on edge cases, especially
  around bare keys and repeated keys. LogForge never emits either.
