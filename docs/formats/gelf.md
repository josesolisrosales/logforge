# `gelf`

Graylog Extended Log Format 1.1 — one JSON object per line with a fixed
five-key envelope and every other record field promoted to a `_`-prefixed
"additional field".

**Consumed by:** Graylog (GELF HTTP/TCP/UDP inputs), Vector's `gelf` codec,
Fluent Bit's GELF output, and anything that speaks the Graylog wire format.

## Sample output

```bash
logforge preview -f gelf -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/gelf.txt"
```

## Fields

### The envelope

| Key | Source | Notes |
|---|---|---|
| `version` | the `version` option | `"1.1"` by default |
| `host` | the `host` option | `"localhost"` by default; see the limitation below |
| `timestamp` | record `timestamp` | **float** UNIX epoch seconds, not a string |
| `level` | record `level` | syslog severity `0`-`7`, the same mapping [`syslog`](syslog.md#level-severity) uses |
| `short_message` | record `message` | always a string |

`timestamp` being a float is the point of GELF: `1772355600.919302` keeps
microsecond resolution and drops the timezone, because epoch seconds are already
absolute. A whole-second timestamp renders as `1772355600.0`, not `1772355600` —
`orjson` preserves the float type.

### Additional fields

Every remaining record key becomes `_<key>`, with two rules:

- **`None` values are dropped**, not emitted as `_key:null`. Graylog treats a
  present-but-null additional field as a value.
- **`id` becomes `_record_id`.** The GELF spec forbids `_id`; Graylog rejects the
  message outright rather than ignoring the field.

Values are coerced to scalars, since GELF additional fields cannot nest:

| Record value | Emitted |
|---|---|
| `str` / `int` / `float` / `bool` | as-is |
| `datetime` | ISO-8601 string |
| dict / list / anything else | compact JSON **string** |

So a nested `custom_fields` entry arrives as one opaque string, and you extract
it inside Graylog rather than at index time.

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `host` | `str` | `localhost` | the envelope's `host` value |
| `version` | `str` | `1.1` | the envelope's `version` value |

```bash
logforge preview -f gelf -c 2 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-options '{"host": "web-01"}'
```

```text
{"version":"1.1","host":"web-01","timestamp":1772355600.0,"level":4,"short_message":"Slow query: 1809ms","_thread_id":20}
{"version":"1.1","host":"web-01","timestamp":1772355605.51581,"level":6,"short_message":"User whitetodd logged in","_thread_id":31,"_session_id":"2b919d06-fd53-4a12-98bf-5aacb897fcbf","_request_id":"9bbf2270-9894-43b6-8dc3-8c9279c86d31"}
```

Unlike [`syslog`](syslog.md#format_options), the `host` option is *not* shadowed
by a record field — the envelope always uses the option. A record that happens to
carry `hostname` gets it as `_hostname` **in addition**, which is a genuine
mismatch worth knowing about if you generate syslog-shaped records into GELF.

## Grammar

Newline-delimited JSON. GELF over TCP is NUL-delimited rather than
newline-delimited, so if you replay a file into a Graylog TCP input you must
translate:

```bash
logforge generate -f gelf -c 1000 --seed 7 -o gelf.jsonl --quiet
tr '\n' '\0' < gelf.jsonl | nc graylog.internal 12201
```

For an HTTP input, one line is one POST body:

```bash
while read -r line; do
  curl -s -XPOST http://graylog.internal:12201/gelf -d "$line"
done < gelf.jsonl
```

The conformance suite in `tests/conformance/` asserts that every line parses as
JSON, carries all five envelope keys, has a numeric `timestamp` and an integer
`level` in `0..7`, and that no additional-field key is `_id` or nests.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) are visible: GELF preserves the
whole record, so the numeric fields the handlers set arrive as additional fields
(`_response_time`, `_status`, `_size`, `_memory_usage`, …) and `level` moves with
the anomaly's severity.

```text
--8<-- "docs/_samples/gelf-anomalies.txt"
```

`--annotate` uses the **flattened** label — three scalar additional fields, not a
nested object, because GELF permits only scalars and a nested object would be
JSON-encoded into a string no consumer can query:

```text
{"version":"1.1","host":"localhost","timestamp":1772323201.643736,"level":2,"short_message":"Privilege escalation for user etl-runner: user -> root via sudo","_component":"auth","_anomaly_type":"privilege_escalation","_anomaly_severity":0.876417,"_anomaly_correlation_id":"corr_0001"}
```

The anomaly's `metadata` is *not* included — it has a different shape per type.
For a labelled dataset use [`--labels-out`](../anomalies/labels.md), which keeps
GELF clean and the labels typed.

## Known limitations

- **`host` is a constant per run.** It comes from the option, never from the
  record, so a single file cannot represent traffic from several hosts. If you
  need that, generate one file per host.
- **No `full_message`, no `line`/`file`.** LogForge emits `short_message` only.
- **Additional fields cannot nest**, so structured `custom_fields` become JSON
  strings. `--annotate` sidesteps this by flattening (above).
- **Newline-delimited, not NUL-delimited.** Fine for files, HTTP inputs, and
  Vector; wrong for a raw GELF TCP input without the `tr` above.
- No chunking or GZIP framing for GELF UDP — that is the transport's job, and
  LogForge only writes bytes.
