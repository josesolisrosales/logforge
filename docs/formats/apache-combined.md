# `apache_combined`

Apache's Combined Log Format: [CLF](apache-common.md) plus two quoted fields, the
referer and the user agent. This is what `LogFormat combined` produces in a
default Apache install, and it is the most useful format for testing web-log
tooling.

**Consumed by:** GoAccess, AWStats, `COMBINEDAPACHELOG` grok, Matomo's log
importer, and most commercial log analysers.

## Sample output

```bash
logforge preview -f apache_combined -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/apache_combined.txt"
```

## Fields

Layout: `host ident authuser [timestamp] "request" status size "referer" "user_agent"`

| Position | Field | Source | Example |
|---|---|---|---|
| 1 | `host` | record | `172.22.55.61` |
| 2 | `ident` | record, always `-` | `-` |
| 3 | `authuser` | record | `eflores` |
| 4 | `timestamp` | record, `%d/%b/%Y:%H:%M:%S %z` | `[01/Mar/2026:09:00:00 +0000]` |
| 5 | `request` | derived from `method` + `path` + `protocol` | `"GET /blog HTTP/1.1"` |
| 6 | `status` | record | `502` |
| 7 | `size` | record | `1500` |
| 8 | `referer` | record | `"http://swanson.com/tagshomepage.html"` |
| 9 | `user_agent` | record | `"Opera/9.78.(Windows NT 5.1; fur-IT) Presto/2.9.176 Version/11.00"` |

User agents come from Faker's provider, so they are real historical UA strings
rather than plausible-looking inventions. Some are very old; that is what the
provider ships.

## `format_options`

None — the grammar is fixed. See
[`apache_common`](apache-common.md#format_options) for what an unknown option
does.

## Grammar

```text
^(?P<host>\S+) (?P<ident>\S+) (?P<authuser>\S+) \[(?P<timestamp>[^\]]+)\] "(?P<request>[^"]*)" (?P<status>\d{3}) (?P<size>\d+|-) "(?P<referer>[^"]*)" "(?P<user_agent>[^"]*)"$
```

Equivalent grok: `%{COMBINEDAPACHELOG}`. Asserted by the conformance suite in
`tests/conformance/`.

External check:

```bash
logforge generate -f apache_combined -c 10000 --seed 7 \
  --start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-08T00:00:00+00:00 \
  -o access.log --quiet
goaccess access.log --log-format=COMBINED -o report.html
```

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) reach this format. Compared with
CLF, `apache_combined` additionally exposes:

- **`geographic_anomaly`** — a request from an implausible country, visible
  through the source IP and, indirectly, the user agent locale;
- **suspicious user agents** — `injection_attack`, `brute_force` and
  `suspicious_access` substitute scanner-style UA strings (`sqlmap`, `nikto`,
  curl-with-no-version), which is the single most useful signal for a
  UA-based detector.

```text
--8<-- "docs/_samples/apache_combined-anomalies.txt"
```

Latency anomalies remain invisible for the same reason as in CLF: no
response-time column.

`--annotate` has no visible effect. Use `--labels-out`.

## Known limitations

- No response time and no upstream timing. `nginx`'s default `combined` layout
  has the same gap; add a `response_time` column with [`csv`](csv.md) or use
  [`json`](json.md) if you need it.
- `referer` is populated on almost every line. Real traffic has far more direct
  hits (`"-"`), so referer-based ratios computed from LogForge output will not
  match production.
- Quoted fields are not escaped for embedded `"`. LogForge never generates a
  referer or user agent containing a double quote, so the output is always
  parseable, but a `custom_fields` value cannot reach these columns to break it.
