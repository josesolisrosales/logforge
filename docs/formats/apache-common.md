# `apache_common`

Apache's Common Log Format (CLF) — seven fields, no referer, no user agent. This
is the oldest and most widely parsed access-log format in existence.

**Consumed by:** GoAccess, AWStats, Webalizer, `COMMONAPACHELOG` grok
(Logstash/Elastic), and every log analyser written before 1998.

## Sample output

```bash
logforge preview -f apache_common -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/apache_common.txt"
```

The `+0000` matters. 1.0.0 emitted `[01/Mar/2026:09:00:00 ]` — an empty offset
and a stray space — which fails `COMMONAPACHELOG` grok outright. Timestamps are
now timezone-aware end to end, so `%z` renders a real offset.

## Fields

Layout: `host ident authuser [timestamp] "request" status size`

| Position | Field | Source | Example |
|---|---|---|---|
| 1 | `host` | record | `172.22.55.61` |
| 2 | `ident` | record, always `-` | `-` |
| 3 | `authuser` | record, `-` when anonymous | `eflores` |
| 4 | `timestamp` | record, `%d/%b/%Y:%H:%M:%S %z` | `[01/Mar/2026:09:00:00 +0000]` |
| 5 | `request` | derived from `method` + `path` + `protocol` | `"GET /blog HTTP/1.1"` |
| 6 | `status` | record | `502` |
| 7 | `size` | record | `1500` |

`path` always starts with `/`. 1.0.0 sometimes emitted a bare word (`blog`),
which is not a legal request target and which grok rejects.

`level` and `message` are **not** rendered — CLF has no column for them. They
still exist on the record, which is how anomaly injection reaches this format.

## `format_options`

None. CLF is a fixed grammar; there is nothing to tune. Passing any
`--format-option` to it is an error rather than a silent no-op:

```console
$ logforge preview -f apache_common --format-option 'delimiter=;'
Configuration error:
  output: Unknown output.format_options key 'delimiter' for format
'apache_common'. Accepted keys: none (or none).
```

## Grammar

```text
^(?P<host>\S+) (?P<ident>\S+) (?P<authuser>\S+) \[(?P<timestamp>[^\]]+)\] "(?P<request>[^"]*)" (?P<status>\d{3}) (?P<size>\d+|-)$
```

Equivalent grok: `%{COMMONAPACHELOG}`. The conformance suite in
`tests/conformance/` asserts every generated line against this pattern, so a
formatter change that breaks CLF fails the test run rather than the user's
pipeline.

Quick external check, if you have GoAccess:

```bash
logforge generate -f apache_common -c 10000 --seed 7 \
  --start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-08T00:00:00+00:00 \
  -o access.log --quiet
goaccess access.log --log-format=COMMON -o report.html
```

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) reach this format via the shared web
handler. What you actually *see* in CLF is limited to the columns it has —
mostly `status`, `size`, `host`, `authuser` and `path`:

```text
--8<-- "docs/_samples/apache_common-anomalies.txt"
```

- security types (`failed_auth`, `brute_force`, `injection_attack`,
  `suspicious_access`, `privilege_escalation`) show as `401`/`403` responses,
  hostile-looking source IPs, and admin/auth paths;
- availability types (`service_unavailable`, `timeout_cascade`,
  `resource_exhaustion`, `network_error`, `database_error`, `disk_full`) show as
  `5xx` with `size` `0`;
- `data_exfiltration` shows as an unusually large `size`;
- latency types (`high_latency`, `slow_query`, `cpu_spike`, `memory_spike`) are
  **only partly visible**. They set `response_time` on the record, and no
  CLF column can carry it; you see them only through the status code they cause.
  If latency is what you are testing, use [`json`](json.md) or
  [`logfmt`](logfmt.md), or [`csv`](csv.md) with `response_time` in `fields`.

`--annotate` has no visible effect here: CLF has nowhere to put a label. Use
`--labels-out`.

## Known limitations

- No referer, no user agent — use [`apache_combined`](apache-combined.md).
- No response time. See the anomaly note above.
- `level` and `message` are invisible, so a message-based anomaly is only
  detectable through its side effects on the HTTP fields.
- `size` is the response body size only; LogForge does not model
  `bytes_sent` including headers.
