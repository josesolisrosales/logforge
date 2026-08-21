# Format overview

Eleven formats. Pick one with `-f`/`--format`, or `output.format` in a config
file.

`logforge list-formats` renders this same table in your terminal, from the same
data — so it cannot drift from this page.

| Format | Description | Sample line | Typical consumer |
|---|---|---|---|
| [`standard`](standard.md) | `timestamp - level - message` | `2026-03-01 09:00:00 - WARNING - Slow query: 1809ms` | human eyeballs, `grep`, naive regex parsers |
| [`json`](json.md) | one JSON object per line | `{"timestamp":"2026-03-01T09:00:00+00:00","level":"WARNING",…}` | Elasticsearch, Loki, Vector, `jq` |
| [`apache_common`](apache-common.md) | Apache Common Log Format | `172.22.55.61 - eflores [01/Mar/2026:09:00:00 +0000] "GET /blog HTTP/1.1" 502 1500` | GoAccess, AWStats, `COMMONAPACHELOG` grok |
| [`apache_combined`](apache-combined.md) | CLF + referer + user agent | `… 502 1500 "http://swanson.com/…" "Opera/9.78…"` | GoAccess, `COMBINEDAPACHELOG` grok |
| [`nginx`](nginx.md) | nginx `combined` access log | `… 502 1500 "http://swanson.com/…" "Opera/9.78…"` | GoAccess, nginx log parsers |
| [`syslog`](syslog.md) | RFC3164 (BSD) syslog | `<188>Mar  1 09:00:00 laptop-02.maldonado.net nodejs[4526]: Slow query: 1809ms` | rsyslog, syslog-ng, `SYSLOGLINE` grok |
| [`csv`](csv.md) | delimited columns with a header row | `2026-03-01T09:00:00+00:00,WARNING,Slow query: 1809ms` | pandas, spreadsheets, DuckDB |
| [`logfmt`](logfmt.md) | `key=value` pairs | `timestamp=2026-03-01T09:00:00+00:00 level=WARNING message="Slow query: 1809ms"` | Heroku/Grafana-style tooling, Loki |
| [`gelf`](gelf.md) | Graylog Extended Log Format | `{"version":"1.1","host":"localhost","timestamp":1772355600.0,"level":4,…}` | Graylog |
| [`cef`](cef.md) | ArcSight Common Event Format | `CEF:0\|LogForge\|LogGenerator\|1.0\|0\|LogGenerator Event 0\|6\|rt=…` | ArcSight, most SIEMs |
| [`custom`](custom.md) | your own `str.format` template | whatever you asked for | anything |

## Choosing

- **Testing a log pipeline end to end?** Use the format your pipeline actually
  receives. `apache_combined` and `nginx` are the highest-fidelity ones because
  they have a strict grammar third-party parsers enforce.
- **Building an ML dataset?** `json` or `logfmt`. Both keep the structured fields
  addressable, which makes feature extraction trivial. See the
  [cookbook](../anomalies/ml-cookbook.md).
- **Loading into pandas or DuckDB?** `csv`, with an explicit
  [`fields`](csv.md#format_options) list.
- **Feeding a SIEM?** `cef` or `gelf`.
- **Just need volume?** `standard`. It is the cheapest to render.

## Which fields exist where

Formats differ in which record fields they can express. See [Core
concepts](../getting-started/concepts.md#1-the-record) for the field vocabulary.

| | base fields | web fields | syslog fields | contextual extras |
|---|---|---|---|---|
| `standard` | ✅ | – | – | – |
| `json` | ✅ | – | – | ✅ |
| `apache_common` | timestamp only | ✅ | – | – |
| `apache_combined` | timestamp only | ✅ | – | – |
| `nginx` | timestamp only | ✅ | – | – |
| `syslog` | ✅ | – | ✅ | – |
| `csv` | ✅ | – | – | only if listed in `fields` |
| `logfmt` | ✅ | – | – | ✅ |
| `gelf` | ✅ | – | – | ✅ (as `_`-prefixed) |
| `cef` | ✅ | – | – | – |
| `custom` | ✅ | whatever your template names | | |

"Base fields" is `timestamp`, `level`, `message`. Web fields are only *generated*
for `apache_common`, `apache_combined` and `nginx`; asking `csv` for `status` will
give you an empty column, because a `csv` record never had one.

## Headers

Only `csv` emits a header line. It counts as line 1 for
[label sidecar](../anomalies/labels.md) line numbering, and it is suppressed when
appending to a non-empty file.

## Options

Every format's tunables are listed on its own page and summarised in
[Format options](format-options.md). Options are validated per format: an option
name that format does not have is an error.

```bash
logforge generate -f csv --format-option 'delimiter=;' -c 3 --quiet
logforge generate -f gelf --format-options '{"host": "web-01"}' -c 3 --quiet
```

## Adding a format

A complete "add a format" contribution is six things, not one. See
[Contributing](../contributing.md).
