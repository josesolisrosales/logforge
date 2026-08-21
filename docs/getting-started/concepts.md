# Core concepts

Five ideas cover almost everything LogForge does.

## 1. The record

Internally LogForge never manipulates text. It builds a **record** — a plain
dict — and hands it to a formatter. Every field name in that dict is canonical:
there is exactly one name per concept, so a formatter and an anomaly handler can
never disagree about what a field is called.

Every record, in every format, has these three:

| Field | Type | Notes |
|---|---|---|
| `timestamp` | `datetime` | **always timezone-aware** |
| `level` | `str` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `message` | `str` | rendered from a [message template](../configuration/message-templates.md) |

### Web records

The three web formats — `apache_common`, `apache_combined`, `nginx` — get these
additional fields:

| Field | Type | Example |
|---|---|---|
| `host` | `str` | `192.168.191.6` — the client IP |
| `ident` | `str` | always `-` |
| `authuser` | `str` | `martin24`, or `-` when anonymous |
| `method` | `str` | `POST` |
| `path` | `str` | `/search/tag` — **always starts with `/`** |
| `protocol` | `str` | `HTTP/1.1` |
| `request` | `str` | `POST /search/tag HTTP/1.1` — derived from the three above |
| `status` | `int` | `401` |
| `size` | `int` | `1024` — response bytes |
| `referer` | `str` | `http://www.lopez.com/tagmain.php` |
| `user_agent` | `str` | `Mozilla/5.0 (Windows; U; Windows CE) …` |
| `response_time` | `float` | `4716.84` — milliseconds |

There are no aliases. `remote_addr`, `ip`, `remote_user`, `user`, `status_code`,
`body_bytes_sent`, `response_size`, `http_referer` and `http_user_agent` do not
exist — that alias sprawl is what let 1.0.0's Nginx formatter read keys nothing
ever wrote.

### Syslog records

`syslog` records get `hostname`, `process`, `pid` and `facility`, generated per
record:

```text
{'hostname': 'lt-30.peterson.com', 'process': 'apache2', 'pid': 3569, 'facility': 3}
```

### Everything else

Every record also picks up your `custom_fields` verbatim, plus a small random
selection of contextual fields (`component`, `thread_id`, `session_id`,
`request_id`, …). Formats with a fixed column set (`standard`, `csv`,
`apache_*`, `nginx`, `syslog`, `cef`) ignore them; the open-ended formats
(`json`, `logfmt`, `gelf`) emit them.

That is why two lines of the same JSON run can have different keys:

```json
{"timestamp":"2026-03-01T09:00:00+00:00","level":"WARNING","message":"Slow query: 1809ms","thread_id":20}
{"timestamp":"2026-03-01T09:00:00.919302+00:00","level":"INFO","message":"User whitetodd logged in","thread_id":31,"session_id":"2b919d06-fd53-4a12-98bf-5aacb897fcbf","request_id":"9bbf2270-9894-43b6-8dc3-8c9279c86d31"}
```

## 2. The formatter

A formatter turns one record into one line. There are eleven, one per
[format](../formats/index.md). Formatters only *read* the record; they never add
fields. Their behaviour is tuned with
[`output.format_options`](../formats/format-options.md), which is validated
per-format — an unknown option is an error, not a silent no-op.

## 3. Timestamps are timezone-aware, always

`time.timezone` defaults to `UTC` and accepts `UTC`, `local`, any IANA name
(`America/New_York`), or a fixed offset (`+05:30`).

Consequences you will see in the output:

- Apache and Nginx render a real offset: `[01/Mar/2026:09:00:00 +0000]`.
- RFC3164 syslog uses a space-padded day: `Mar  1 09:00:00` (two spaces).
- GELF `timestamp` is a Unix float; CEF `rt` is epoch **milliseconds**.
- A naive `--start-time` is *localized* into `time.timezone`, not converted; an
  aware one is *converted*.

## 4. The time window

Three quantities — `total_logs`, `time.duration`, `time.rate` — are related by
`count = duration × rate`. Give any two and LogForge derives the third; give one
and it fills in defaults. Separately, `time.start_time` and `time.end_time`
anchor the window in absolute terms.

`--dry-run` prints exactly what was derived and what was given:

```text
Time: 500 logs (given) over 2h (given) at 0.0694444 logs/s (derived) from
      2026-08-20T19:15:52.238810+00:00 to 2026-08-20T21:15:52.238810+00:00 [UTC, even, jitter 10%]
```

Timestamps inside the window are placed by `time.distribution` (`even`,
`uniform`, `normal`, `exponential`), with `time.jitter` smearing the `even` case
so it does not look mechanical. Full rules: [Time, count and
rate](../configuration/time.md).

## 5. Anomalies, and where their labels go

An **anomaly** is a record that LogForge deliberately made abnormal — a 502
instead of a 200, a 57-second query, an auth failure from a hostile IP. Anomalies
have a `type` (one of [20](../anomalies/types.md)), a `severity` in `[0, 1]`, and
optionally a `correlation_id` tying a burst of them together.

The label describing the anomaly is **not written into the log line** by default:

```text
output.annotate_anomalies = false   # the default
```

Instead, `--labels-out FILE` writes a sidecar keyed by 1-based line number. This
is the difference between a dataset you can train on and one where the model
learns "the `anomaly` key is present" and scores 0.99. See [Out-of-band
labels](../anomalies/labels.md).

## The pipeline, in one line

```text
config → resolved time window → record (dict) → anomaly injection → formatter → line → output file
                                                        ↓
                                                  label sidecar
```

Each arrow is a place you can influence:

| Stage | Controlled by |
|---|---|
| config | [config file + CLI flags](../configuration/precedence.md) |
| time window | [`time.*`](../configuration/time.md) |
| record | `custom_fields`, [`message_templates`](../configuration/message-templates.md), `level_distribution` |
| anomaly injection | [`anomaly_config.*`](../anomalies/index.md) |
| formatter | [`output.format`, `output.format_options`](../formats/format-options.md) |
| output | [`output.*`](../guides/output.md) |
| labels | [`output.labels_path`, `output.labels_format`](../anomalies/labels.md) |
