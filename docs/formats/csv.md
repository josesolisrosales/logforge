# `csv`

Delimited columns with a header row, quoted per RFC 4180 (`csv.QUOTE_MINIMAL`).
The one format where **you** choose the columns.

**Consumed by:** pandas (`read_csv`), DuckDB (`read_csv_auto`), spreadsheets,
`csvkit`, and anything that wants a rectangular table rather than a log.

## Sample output

```bash
logforge preview -f csv -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/csv.txt"
```

The first line is the header. It **counts as line 1** for
[label sidecar](../anomalies/labels.md) numbering, and it is suppressed when you
`--append` to a non-empty file.

## Fields

Whatever you list in `fields`, in that order. The default is
`["timestamp", "level", "message"]`.

A field name that the record does not carry produces an **empty cell**, not an
error — `csv` cannot know in advance which contextual extras a given record drew.

| Value type in the record | Rendered as |
|---|---|
| `str` | as-is, quoted only if it contains the delimiter, a quote, or a newline |
| `int` / `float` | `str()` |
| `bool` | `true` / `false` |
| `datetime` | ISO-8601 with offset |
| `None` | empty |
| dict / list | compact JSON |

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `fields` | `list[str]` | `["timestamp", "level", "message"]` | columns to emit, in order; also the header row |
| `delimiter` | `str` | `,` | single-character column separator |

```bash
logforge preview -f csv -c 3 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-options '{"delimiter": ";"}'
```

```text
timestamp;level;message
2026-03-01T09:00:00+00:00;WARNING;Slow query: 1809ms
2026-03-01T09:00:03.677206+00:00;INFO;User whitetodd logged in
2026-03-01T09:00:07.911283+00:00;INFO;User rebecca85 logged in
```

```bash
logforge preview -f csv -c 3 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-option 'fields=["level","message"]'
```

```text
level,message
WARNING,Slow query: 1809ms
INFO,User whitetodd logged in
INFO,User rebecca85 logged in
```

Both options are validated at config time:

```console
$ logforge preview -f csv --format-option 'delimiter=;;'
Configuration error:
  output: csv delimiter must be a single character, got ';;'.

$ logforge preview -f csv --format-option 'fields=[]'
Configuration error:
  output: csv fields must be a non-empty list of field names.
```

!!! note "`fields` is a *record* field list, not a wish list"
    `csv` records carry `timestamp`, `level`, `message`, your `custom_fields`, and
    the contextual extras. They do **not** carry web fields — those are generated
    only for `apache_common`, `apache_combined` and `nginx`. So:

    ```console
    $ logforge preview -f csv -c 3 --seed 7 \
        --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:05:00+00:00 \
        --format-option 'fields=["timestamp","level","host","status","size","path"]'
    timestamp,level,host,status,size,path
    2026-03-01T09:00:02.501909+00:00,DEBUG,,,,
    2026-03-01T09:01:47.944276+00:00,WARNING,,,,
    2026-03-01T09:03:25.513714+00:00,WARNING,,,,
    ```

    Empty columns, silently. There is no CSV variant of a web access log.

## Grammar

RFC 4180 with the configured delimiter. Read it with the stdlib:

```python
import csv

with open("logs.csv", newline="") as fh:
    for row in csv.DictReader(fh):
        ...
```

Or with pandas:

```python
import pandas as pd

df = pd.read_csv("logs.csv", parse_dates=["timestamp"])
```

The conformance suite in `tests/conformance/` asserts that every row round-trips
through `csv.reader` with the same column count as the header.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) rewrite `level` and `message`, so
all 20 are visible with the default column set:

```text
--8<-- "docs/_samples/csv-anomalies.txt"
```

Note the quoting on line 4 of that sample: the message contains a comma, so the
writer quotes the cell. Your parser must be a real CSV parser, not `line.split(",")`.

Anomaly-set numeric fields **do** reach `csv` if you ask for them, which is the
one case where a non-default `fields` list is clearly worth it:

```console
$ logforge generate -f csv -c 4 --seed 3 \
    --start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-01T01:00:00+00:00 \
    --anomalies --anomaly-rate 1.0 \
    --format-option 'fields=["timestamp","level","response_time","message"]' --quiet
timestamp,level,response_time,message
2026-03-01T00:00:00+00:00,WARNING,,Authentication failed for user svc-deploy via certificate from 192.168.1.163 (9 consecutive failures)
2026-03-01T00:14:12.625891+00:00,WARNING,13376.8,"Request to /api/v1/reports/generate took 13376.8ms, 202.7x the 66ms baseline"
2026-03-01T00:30:54.229404+00:00,ERROR,,"Service file-storage unavailable: 58.48% of requests failing, down for 2105s"
2026-03-01T00:45:14.789166+00:00,ERROR,,Privilege escalation for user admin: user -> root via setuid binary
```

`response_time` is populated only for the latency-type anomalies that set it.

`--annotate` appends `anomaly_type`, `anomaly_severity` and
`anomaly_correlation_id` to the default columns for you, since a flag that only
added invisible record keys would do nothing here:

```console
$ logforge generate -f csv -c 4 --seed 3 \
    --start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-01T01:00:00+00:00 \
    --anomalies --anomaly-rate 1.0 --annotate -o out.csv --quiet
$ cat out.csv
timestamp,level,message,anomaly_type,anomaly_severity,anomaly_correlation_id
2026-03-01T00:00:00+00:00,WARNING,Authentication failed for user svc-deploy via certificate from 192.168.1.163 (9 consecutive failures),failed_auth,0.441258,corr_0001
2026-03-01T00:14:12.625891+00:00,WARNING,"Request to /api/v1/reports/generate took 13376.8ms, 202.7x the 66ms baseline",high_latency,0.458993,
2026-03-01T00:30:54.229404+00:00,ERROR,"Service file-storage unavailable: 58.48% of requests failing, down for 2105s",service_unavailable,0.584846,corr_0002
2026-03-01T00:45:14.789166+00:00,ERROR,Privilege escalation for user admin: user -> root via setuid binary,privilege_escalation,0.599574,corr_0003
```

Spelling out `fields` yourself turns that off — if you named the columns, you own
them, so add the three names explicitly if you want them. For a dataset, prefer
`--labels-out` and `--labels-format csv`, which gives you a second CSV you can
join on line number.

## Known limitations

- A field name a record does not have becomes an empty cell rather than an error
  (above). Typos are silent.
- **Rotation loses the header.** It is written once, at the start of the first
  segment. Later segments have none, and if
  [rotation](../guides/output.md#rotation) drops that first segment there is no
  header anywhere. Do not combine `csv` with `--max-file-size` unless your reader
  can take an explicit column list.
- No `quoting` or `lineterminator` option; `QUOTE_MINIMAL` and `\n` are fixed.
- The delimiter must be exactly one character, so multi-character separators are
  rejected.
