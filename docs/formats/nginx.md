# `nginx`

Nginx's built-in `combined` log format:

```nginx
log_format combined '$remote_addr - $remote_user [$time_local] '
                    '"$request" $status $body_bytes_sent '
                    '"$http_referer" "$http_user_agent"';
```

That layout is byte-for-byte the same shape as
[`apache_combined`](apache-combined.md) — which is why nginx ships it under that
name. LogForge keeps them as separate formats because the *field semantics*
differ (`$body_bytes_sent` excludes headers, `$remote_user` is nginx's auth
variable), and because a future nginx-specific layout with `$request_time` and
`$upstream_*` belongs here rather than in the Apache page.

**Consumed by:** GoAccess (`--log-format=COMBINED`), `COMBINEDAPACHELOG` grok,
`ngxtop`, and nginx-specific analysers.

## Sample output

```bash
logforge preview -f nginx -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/nginx.txt"
```

## Fields

| nginx variable | LogForge record field | Example |
|---|---|---|
| `$remote_addr` | `host` | `172.22.55.61` |
| `$remote_user` | `authuser` | `eflores`, or `-` |
| `$time_local` | `timestamp` | `[01/Mar/2026:09:00:00 +0000]` |
| `$request` | derived from `method` + `path` + `protocol` | `"GET /blog HTTP/1.1"` |
| `$status` | `status` | `502` |
| `$body_bytes_sent` | `size` | `1500` |
| `$http_referer` | `referer` | `"http://swanson.com/tagshomepage.html"` |
| `$http_user_agent` | `user_agent` | `"Opera/9.78.…"` |

The formatter reads the canonical names (`host`, `authuser`, `size`, `referer`,
`user_agent`) — not the `$`-flavoured aliases. In 1.0.0 it read
`remote_addr` / `body_bytes_sent` / `http_referer` / `http_user_agent`, which
nothing ever wrote, so every nginx line came out with placeholder values. That
alias set is gone; see [Core
concepts](../getting-started/concepts.md#web-records).

`ident` is not part of the nginx layout, so unlike CLF there is no second `-`
column derived from it — the literal `-` between `$remote_addr` and
`$remote_user` is nginx's own.

## `format_options`

None. See [`apache_common`](apache-common.md#format_options) for what passing one
does.

## Grammar

```text
^(?P<remote_addr>\S+) - (?P<remote_user>\S+) \[(?P<time_local>[^\]]+)\] "(?P<request>[^"]*)" (?P<status>\d{3}) (?P<body_bytes_sent>\d+) "(?P<http_referer>[^"]*)" "(?P<http_user_agent>[^"]*)"$
```

Equivalent grok: `%{COMBINEDAPACHELOG}`. Asserted by the conformance suite in
`tests/conformance/`.

## Anomaly behaviour

Identical to [`apache_combined`](apache-combined.md#anomaly-behaviour) — the two
share one web anomaly handler. All 20 types reach the record; what is *visible* is
bounded by the eight columns.

```text
--8<-- "docs/_samples/nginx-anomalies.txt"
```

## Known limitations

- Output is currently indistinguishable from `apache_combined`. If you are
  testing nginx-specific parsing, that is fine (the format is the same); if you
  are testing `$request_time` or `$upstream_response_time` handling, LogForge
  cannot help yet.
- No `$request_time`. The record *has* `response_time` and `nginx`'s layout has
  no column for it, so the value is generated and then discarded. If you need
  request timings in the output, use [`json`](json.md), [`logfmt`](logfmt.md), or
  [`csv`](csv.md) with `response_time` in `fields`.
- No `$upstream_*`, no `$ssl_protocol`, no `$request_id`.
- Not the nginx **error** log format, which is a different grammar entirely.
