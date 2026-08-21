# `json`

One JSON object per line (JSON Lines / NDJSON). Serialised with `orjson`, so the
output is compact with no spaces after separators. This is the highest-fidelity
format LogForge has: every field in the record survives.

**Consumed by:** Elasticsearch / OpenSearch, Loki, Vector, Fluent Bit, ClickHouse,
DuckDB's `read_json_auto`, and `jq`.

## Sample output

```bash
logforge preview -f json -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```json
--8<-- "docs/_samples/json.txt"
```

Note that the key set varies line to line. That is deliberate: the contextual
extras (`component`, `thread_id`, `session_id`, `request_id`) are drawn per
record, the way a real application's structured logger produces different fields
in different code paths.

## Fields

| Field | Source | Example |
|---|---|---|
| `timestamp` | record | `"2026-03-01T09:00:00+00:00"` — ISO-8601, always with an offset |
| `level` | record | `"WARNING"` |
| `message` | record | `"Slow query: 1809ms"` |
| `component`, `thread_id`, `session_id`, `request_id` | contextual extras, present on some records | `"auth"`, `20`, a UUID string |
| anything in `custom_fields` | your config | |
| `anomaly` | only with `--annotate` | a nested object |

Field **order** is insertion order: `timestamp`, `level`, `message`, then extras,
then `custom_fields`. JSON objects are unordered by spec, so do not depend on it.

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `pretty` | `bool` | `false` | indent each record over multiple lines |

```bash
logforge preview -f json -c 1 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-option 'pretty=true'
```

```json
{
  "timestamp": "2026-03-01T09:00:00+00:00",
  "level": "WARNING",
  "message": "Slow query: 1809ms",
  "thread_id": 20
}
```

!!! warning
    `pretty=true` breaks JSON Lines: a record spans several lines, so
    line-oriented consumers (and the [label sidecar's](../anomalies/labels.md)
    line numbering) no longer line up one-to-one with records. Use it for reading,
    never for a dataset.

## Grammar

There is no regex. Each line is a complete JSON object:

```python
import json
with open("logs.jsonl") as fh:
    records = [json.loads(line) for line in fh]
```

The conformance tests in `tests/conformance/` assert that every emitted line
parses as JSON, that `timestamp` parses with `datetime.fromisoformat` and is
offset-aware, and that `level` is one of the five known levels.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) are visible, both in the rewritten
`message`/`level` and in the numeric fields the handler sets (`response_time` for
latency anomalies, `status` for web ones, and so on):

```json
--8<-- "docs/_samples/json-anomalies.txt"
```

`json` is one of the two formats where `--annotate` produces a nested object
rather than flattened scalars:

```json
{"timestamp":"2026-03-01T00:00:00.547912+00:00","level":"ERROR","message":"Memory usage 96.65% of 512MB exceeds the 80.0% threshold","component":"auth","anomaly":{"type":"memory_spike","severity":0.8764168074351746,"correlation_id":"corr_0001","memory_usage":96.65,"normal_memory":30.69,"memory_threshold":80.0,"heap_mb":512}}
```

That object is a training-set landmine — a classifier learns "the `anomaly` key
exists" in one pass. It is off by default for exactly that reason. See the
[Out-of-band labels](../anomalies/labels.md#why-not-just-put-the-label-in-the-line).

## Known limitations

- No envelope, no schema, no `@timestamp` alias. If your ingest pipeline expects
  ECS or a specific timestamp key, rename in the pipeline or use
  [`custom`](custom.md).
- `orjson` serialises anything it does not recognise via `str()`. Every value
  LogForge generates is a JSON-native scalar, so this only matters if you put
  exotic objects in `custom_fields`.
- `pretty=true` and JSON Lines are mutually exclusive (above).
