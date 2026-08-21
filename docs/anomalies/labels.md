# Out-of-band labels

The log file contains no labels. The labels go in a **separate file**, keyed by
line number. This is the supported way to get ground truth out of LogForge, and
it is the only way that does not corrupt the dataset it is labelling.

```bash
logforge generate -f json -c 100000 --seed 7 \
  --start-time 2026-03-01T00:00:00+00:00 --duration 1h \
  --anomalies --anomaly-rate 0.02 \
  -o app.jsonl --labels-out labels.jsonl
```

```text
{"line": 6, "timestamp": "2026-03-01T00:02:27.912660+00:00", "type": "high_latency", "severity": 0.9030624213922388, "correlation_id": null}
{"line": 9, "timestamp": "2026-03-01T00:04:00.261344+00:00", "type": "user_behavior", "severity": 0.3701580762851877, "correlation_id": null}
{"line": 12, "timestamp": "2026-03-01T00:05:31.561705+00:00", "type": "slow_query", "severity": 0.42865481536629335, "correlation_id": "corr_0001"}
```

## Why not just put the label in the line?

Because a model will find it. This is not hypothetical — it is the single most
common way a synthetic-log benchmark ends up meaningless:

```json
{"timestamp":"…","level":"ERROR","message":"Request to /api/v1/orders/reconcile took 25441.853ms, …","anomaly":{"type":"high_latency","severity":0.8687535677336687,"correlation_id":null,"response_time":25441.853,"normal_response_time":248,"anomaly_multiplier":102.588,"endpoint":"/api/v1/orders/reconcile"}}
```

Any tokeniser, any bag-of-words baseline, any `grep -c anomaly` gets 100 %
accuracy on that dataset and learns nothing. In LogForge 1.0.0 that key was
written **by default**. It is now opt-in (`--annotate` /
`output.annotate_anomalies`, default `false`), and the sidecar is what you should
use instead.

`--annotate` remains useful for exactly one thing: eyeballing what the injector
did while you tune a config. Use it interactively; do not train on it.

## The record

Five fields, always in this order:

| Field | Type | Notes |
|---|---|---|
| `line` | int | **1-based**, counting physical lines written, header rows included |
| `timestamp` | string | ISO-8601, timezone-aware, identical to the record's own timestamp |
| `type` | string | one of the [20 anomaly types](types.md) |
| `severity` | float | `0.0`-`1.0`, full precision, the value the metadata was derived from |
| `correlation_id` | string or null | `corr_0001`-style group id, or null when the anomaly stands alone |

Nothing else. The sidecar deliberately does **not** carry the anomaly's metadata
(the failure count, the endpoint, the millisecond figure): those belong to the
log line, and a sidecar that duplicated them would be a second copy of the
dataset to keep in sync. If you need them, use `--annotate` on a throwaway run,
or reconstruct them from the message.

## `line` counts written lines, including headers

`line` is a *physical line number in the output file you just wrote*, so it is
directly usable with `sed -n "${line}p"`, `awk "NR==$line"`, or
`enumerate(fh, start=1)`.

For `csv`, that includes the header row. The same run, same seed, once as `json`
and once as `csv`:

```text
json   {"line": 6,  …, "type": "high_latency", …}
csv    7,…,high_latency,…
```

Every CSV label is one greater. Do not "fix" it by subtracting 1 — the number is
correct for the file it describes.

## `jsonl` vs `csv`

=== "jsonl (default)"

    ```text
    {"line": 6, "timestamp": "2026-03-01T00:02:27.912660+00:00", "type": "high_latency", "severity": 0.9030624213922388, "correlation_id": null}
    ```

    One JSON object per line, no header, `correlation_id` is `null` when absent.
    Types survive: `line` is a number, `severity` is a float.

=== "csv"

    ```text
    line,timestamp,type,severity,correlation_id
    7,2026-03-01T00:02:27.912660+00:00,high_latency,0.9030624213922388,
    10,2026-03-01T00:04:00.261344+00:00,user_behavior,0.3701580762851877,
    13,2026-03-01T00:05:31.561705+00:00,suspicious_access,0.42865481536629335,corr_0001
    ```

    Header row, everything stringly typed, and a missing `correlation_id` is an
    **empty field** rather than a null. Convenient for `pandas.read_csv` and for
    spreadsheets.

`--labels-format jsonl|csv` (or `output.labels_format`) chooses. It is
independent of the log's own format: a CSV log with a JSONL sidecar is fine and
often what you want.

## Rules the config enforces

```console
$ logforge generate -c 5 --anomalies --labels-out labels.jsonl -q
Configuration error:
  output: output.labels_path requires output.file_path; label line numbers are
only meaningful against a written log file.
```

There is no sidecar for stdout: line numbers of a stream nobody kept are not
ground truth. Write the log to a file.

```console
$ logforge generate -c 5 --anomalies -o same.log --labels-out same.log -q --force
Configuration error:
  output: output.labels_path must differ from output.file_path.
```

And a warning, not an error, when you ask for labels with anomalies off:

```console
$ logforge generate -c 5 -o n.log --labels-out n.jsonl -q --force
╭─────────────────────────── Configuration warnings ───────────────────────────╮
│ warning: output.labels_path is set but anomaly_config.enabled is false; the   │
│ label file will be empty.                                                    │
╰──────────────────────────────────────────────────────────────────────────────╯
```

The run proceeds and writes an empty sidecar (a header row only, for `csv`).

## Existing files

The sidecar obeys the same `output.if_exists` as the log — `error` (the default),
`overwrite` (`--force`) or `append` (`--append`):

```console
$ logforge generate -c 5 --anomalies -o n.log --labels-out n.jsonl -q
Output error: Output file '/tmp/n.log' already exists. Pass --force to overwrite
it, --append to append to it, or set output.if_exists.
```

On `append`, the CSV sidecar does not write a second header row.

!!! danger "`--append` line numbers are relative to the appended chunk"
    Appending does **not** offset `line` by what is already in the log. Two
    identical runs, the second with `--append`, produce a sidecar like this:

    ```text
    line,timestamp,type,severity,correlation_id
    7,2026-03-01T00:02:27.912660+00:00,high_latency,0.9030624213922388,
    10,…,user_behavior,…
    13,…,suspicious_access,…
    6,2026-03-01T00:02:27.912660+00:00,high_latency,0.9030624213922388,
    9,…,user_behavior,…
    12,…,suspicious_access,…
    ```

    The second block's `6/9/12` are positions within the appended chunk (which
    has no CSV header of its own), not in the 41-line combined file. If you
    append, either offset the numbers yourself by the pre-existing line count, or
    join on `timestamp` instead — and note that appending two runs with the same
    seed gives duplicate timestamps, so pick different windows.

## Rotation

With `--max-file-size`, `line` keeps counting across segments — it is the
position in the **logical** stream, not in `app.log.3`:

```console
$ logforge generate -f json -c 2000 --seed 3 --start-time 2026-03-01T00:00:00+00:00 \
    --duration 1h --anomalies --anomaly-rate 0.05 \
    -o rot.jsonl --labels-out rot.labels.jsonl --max-file-size 40KB --rotation-count 5 -q --force
$ wc -l rot.jsonl*
      18 rot.jsonl
     289 rot.jsonl.1
     284 rot.jsonl.2
     281 rot.jsonl.3
     276 rot.jsonl.4
     291 rot.jsonl.5
    1439 total
```

91 labels, with `line` running from 55 to 1964 — against 1439 retained lines,
because `--rotation-count 5` discarded the earliest segments. To use labels with
rotation you must keep every segment (`--rotation-count` high enough that nothing
is dropped) and reconstruct the stream in order. Simplest: do not rotate a file
you intend to label.

## Joining the two files

The whole point. 40 lines of stdlib Python, no dependencies:

```python
import json

labels = {}
with open("burst.labels.jsonl") as fh:
    for raw in fh:
        rec = json.loads(raw)
        labels[rec["line"]] = rec

with open("burst.logfmt") as fh, open("dataset.jsonl", "w") as out:
    for lineno, text in enumerate(fh, start=1):
        label = labels.get(lineno)
        out.write(json.dumps({
            "line": lineno,
            "text": text.rstrip("\n"),
            "label": 1 if label else 0,
            "type": label["type"] if label else None,
            "severity": label["severity"] if label else None,
            "correlation_id": label["correlation_id"] if label else None,
        }) + "\n")
```

```console
$ python join.py
rows=3600 positives=373 rate=0.1036
```

```text
{"line": 1, "text": "timestamp=2026-03-01T00:00:00.080634+00:00 level=INFO message=\"Processing 405 items\"", "label": 0, "type": null, "severity": null, "correlation_id": null}
{"line": 7, "text": "timestamp=2026-03-01T00:00:05.910242+00:00 level=WARNING message=\"Authentication failed for user jenkins via certificate from 172.16.0.194 (16 consecutive failures)\" request_id=402ebaad-ad35-4109-a53a-1a0e5dee04b1", "label": 1, "type": "failed_auth", "severity": 0.7923649845956661, "correlation_id": null}
```

Sanity check that always holds if you got the join right — every label must land
on a line that exists:

```python
rows = sum(1 for _ in open("burst.logfmt"))
unmatched = sorted(set(labels) - set(range(1, rows + 1)))
print("rows", rows, "labels", len(labels), "unmatched", unmatched)
# rows 3600 labels 373 unmatched []
```

A non-empty `unmatched` means you are joining a sidecar against the wrong log —
the commonest cause being a second `generate` run that overwrote one file and not
the other.

Shell equivalents, for spot checks:

```bash
# show the line a label points at
sed -n "$(head -1 labels.jsonl | python -c 'import json,sys; print(json.load(sys.stdin)["line"])')p" app.jsonl

# how many labels of each type
grep -o '"type": "[a-z_]*"' labels.jsonl | sort | uniq -c | sort -rn
```

```text
 188 "type": "failed_auth"
 158 "type": "brute_force"
   6 "type": "high_latency"
   4 "type": "suspicious_access"
   4 "type": "resource_exhaustion"
   3 "type": "cpu_spike"
   2 "type": "unusual_volume"
   2 "type": "slow_query"
   2 "type": "geographic_anomaly"
   1 "type": "user_behavior"
   1 "type": "service_unavailable"
   1 "type": "privilege_escalation"
   1 "type": "memory_spike"
```

## From Python

```python
from logforge.core.labels import LABEL_FIELDS, LabelWriter

LABEL_FIELDS
# ('line', 'timestamp', 'type', 'severity', 'correlation_id')
```

`LabelWriter` is the writer the generator uses; `LABEL_FIELDS` is the canonical
field order, so a consumer can assert against it rather than hard-coding names.
See the [Python API](../reference/python-api.md).

## Known limitations

- **No labels for stdout.** By design; see above.
- **`--append` does not offset line numbers.** See the warning above.
- **Rotation drops the lines that labels point at**, unless you keep every
  segment.
- **One label per line.** A record gets at most one anomaly, so there is no
  multi-label case — and no "two anomalies collided on one line" to worry about.
- **The sidecar carries no metadata**, only the five fields.
- **No `preview` support.** `preview` writes to stdout, so it rejects the flag
  outright (`Error: No such option '--labels-out'.`). Write a small file instead.
