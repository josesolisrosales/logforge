# Anomaly type catalog

Twenty types. Every one writes a real message from real metadata — there are no
placeholder types that only change the level and hope you do not look.

Fifteen are enabled by default — every type the default
[`format_mappings`](index.md#format-determines-which-types-can-fire) names, plus
the general-purpose ones. The other five exist and work; add them to
`anomaly_types` to use them. Remember that `anomaly_types` **replaces** the
default map, so list every type you want.

## The list

Default weights are from the built-in map; `—` means "not enabled by default".
The level column is `low` / `high`, switching at severity `>= 0.8`.

| Type | Weight | Levels | Syslog identity |
|---|---|---|---|
| `failed_auth` | 0.30 | WARNING / ERROR | `authpriv` `sshd` |
| `brute_force` | 0.25 | ERROR / CRITICAL | `authpriv` `sshd` |
| `suspicious_access` | 0.20 | WARNING / ERROR | `auth` `sshd` |
| `high_latency` | 0.20 | WARNING / ERROR | `local0` `nginx` |
| `memory_spike` | 0.20 | WARNING / ERROR | `kern` `kernel` |
| `unusual_volume` | 0.15 | WARNING / ERROR | `local0` `nginx` |
| `cpu_spike` | 0.15 | WARNING / ERROR | `kern` `kernel` |
| `service_unavailable` | 0.15 | ERROR / CRITICAL | `daemon` `systemd` |
| `privilege_escalation` | 0.20 | ERROR / CRITICAL | `authpriv` `sudo` |
| `resource_exhaustion` | 0.15 | ERROR / CRITICAL | `kern` `kernel` |
| `slow_query` | 0.10 | WARNING / ERROR | `local0` `postgres` |
| `database_error` | 0.10 | ERROR / CRITICAL | `local0` `postgres` |
| `user_behavior` | 0.10 | WARNING / ERROR | `auth` `auditd` |
| `network_error` | 0.10 | WARNING / ERROR | `kern` `kernel` |
| `geographic_anomaly` | 0.10 | WARNING / ERROR | `authpriv` `sshd` |
| `data_exfiltration` | — | ERROR / CRITICAL | `auth` `rsync` |
| `injection_attack` | — | ERROR / CRITICAL | `local0` `nginx` |
| `timeout_cascade` | — | ERROR / CRITICAL | `local0` `envoy` |
| `disk_full` | — | ERROR / CRITICAL | `kern` `kernel` |
| `time_anomaly` | — | WARNING / ERROR | `authpriv` `sshd` |

The syslog identity is applied only by the `syslog` handler, and only when the
type is [eligible for that format](index.md#format-determines-which-types-can-fire).

## What each one actually writes

One line per type, all from the same pinned config with
`severity_range: [0.85, 0.85]`, seed 9, `-f standard`:

```text
failed_auth            2026-03-01 00:00:00 - ERROR - Authentication failed for user ops-oncall via oauth from 185.220.150.233 (18 consecutive failures)
privilege_escalation   2026-03-01 00:00:00 - CRITICAL - Privilege escalation for user postgres: guest -> user via sudo
suspicious_access      2026-03-01 00:00:00 - ERROR - Suspicious data enumeration from 185.220.150.233 on /admin/users (risk score 0.85)
data_exfiltration      2026-03-01 00:00:00 - CRITICAL - Large outbound transfer of 4251000 records (1343316000 bytes) to 45.155.150.233 over https
brute_force            2026-03-01 00:00:00 - CRITICAL - Brute-force attempt: 95 tries against 7 account(s) from 185.220.150.233 within 5m
injection_attack       2026-03-01 00:00:00 - CRITICAL - command injection attempt on /api/v1/ping?host=127.0.0.1%3Bid from 185.220.150.233, blocked=False
high_latency           2026-03-01 00:00:00 - ERROR - Request to /api/v1/orders/reconcile took 24788.0ms, 179.6x the 138ms baseline
memory_spike           2026-03-01 00:00:00 - ERROR - Memory usage 96.15% of 8192MB exceeds the 80.0% threshold
cpu_spike              2026-03-01 00:00:00 - ERROR - CPU usage 95.5% exceeds the 70.0% threshold (load average 27.35)
slow_query             2026-03-01 00:00:00 - ERROR - Slow query on table events: FULL SCAN took 51075.0ms and examined 17010000 rows
timeout_cascade        2026-03-01 00:00:00 - CRITICAL - Timeout cascade: 430 calls to search exceeded 25650.0ms across 7 hops
resource_exhaustion    2026-03-01 00:00:00 - CRITICAL - Resource exhausted: 15892 of 16384 sockets in use (97.0%)
service_unavailable    2026-03-01 00:00:00 - CRITICAL - Service payment-api unavailable: 85.0% of requests failing, down for 3060s
database_error         2026-03-01 00:00:00 - CRITICAL - Database sessions returned 08006 during COMMIT (retry 4)
network_error          2026-03-01 00:00:00 - ERROR - Network packet loss talking to search: 85.0% loss after 8 retries
disk_full              2026-03-01 00:00:00 - CRITICAL - Disk /var/lib/postgresql at 98.5% capacity, 7500000000 of 500000000000 bytes free
unusual_volume         2026-03-01 00:00:00 - ERROR - Request volume 4683/min on /api/v1/feed is 9.5x the 493/min baseline
geographic_anomaly     2026-03-01 00:00:00 - ERROR - Access from NG (103.224.233.4) by user ops-oncall; previous access from VN, 17075km away, impossible_travel=True
time_anomaly           2026-03-01 00:00:00 - ERROR - Off-hours access by user postgres at 3:00 local (business hours 09:00-18:00) on /api/v1/payroll/records
user_behavior          2026-03-01 00:00:00 - ERROR - Behavior change for user postgres: role change on /api/v1/payroll/records (deviation 0.85)
```

The config used, with `<type>` substituted:

```yaml
total_logs: 1
seed: 9
time:
  start_time: '2026-03-01T00:00:00+00:00'
  duration: 1s
output:
  format: standard
anomaly_config:
  enabled: true
  base_rate: 1.0
  seed: 9
  correlation_probability: 0.0
  anomaly_types:
    <type>:
      weight: 1.0
      severity_range: [0.85, 0.85]
```

`base_rate: 1.0` plus one type is the way to look at a single type in isolation.
It is also how to check what a type does in *your* format before you build a
dataset around it.

## Grouped by what they are for

**Security / auth** — `failed_auth`, `brute_force`, `privilege_escalation`,
`suspicious_access`, `data_exfiltration`, `injection_attack`,
`geographic_anomaly`, `time_anomaly`.

These carry an attacker-ish IP (from ranges worth alerting on), a target user,
and a count or a risk score. On web formats they also rewrite `method`, `path`
and `status` (`401` for `failed_auth`, `403` for `privilege_escalation`, `403` or
`404` for `suspicious_access`) and zero `size`; `failed_auth` additionally drops
`authuser` to `-` and swaps in a scanner user agent, while
`suspicious_access` replaces the client `host` with the suspicious IP.

**Performance** — `high_latency`, `slow_query`, `timeout_cascade`,
`cpu_spike`, `memory_spike`, `resource_exhaustion`.

These carry a millisecond figure or a utilisation percentage plus the baseline it
is being compared to, which is what makes them usable for threshold tuning: the
message states both the observed value and the normal one. Whichever of
`response_time`, `query_time_ms` or `timeout_ms` the type produces is also copied
into the record's canonical `response_time` field, so a structured format has it
as data and not only as prose.

**Availability** — `service_unavailable`, `database_error`, `network_error`,
`disk_full`.

On web formats these map to the status code you would actually see:

| Type | HTTP status |
|---|---|
| `service_unavailable` | 500, 502, 503 or 504 (random) |
| `memory_spike`, `cpu_spike`, `resource_exhaustion` | 503 |
| `database_error` | 500 |
| `network_error` | 502 |
| `disk_full` | 507 |
| `slow_query`, `timeout_cascade` | 504 |

**Behavioural** — `unusual_volume`, `user_behavior`.

The two that are about a *change* rather than an event, and the two hardest to
detect from a single line — which is exactly why they are worth having in a
dataset.

## Choosing weights

Weights are relative and are not normalised for you; `{failed_auth: 3,
slow_query: 1}` makes `failed_auth` three times as likely. Weight `0` disables a
type without removing it (useful for an ablation), and if *every* weight is `0`,
no anomaly fires at all.

```yaml
anomaly_config:
  enabled: true
  base_rate: 0.02
  anomaly_types:
    failed_auth:  {weight: 3.0, severity_range: [0.2, 1.0]}
    brute_force:  {weight: 1.0, severity_range: [0.8, 1.0]}   # always CRITICAL
    slow_query:   {weight: 0.0}                               # off, but documented
```

For a class-balanced dataset, give every type the same weight and check the
result against the sidecar rather than trusting the config:

```console
$ python -c "import collections,json,sys; print(collections.Counter(json.loads(l)['type'] for l in open('labels.jsonl')).most_common())"
[('failed_auth', 193), ('brute_force', 160), ('unusual_volume', 4), ('suspicious_access', 4), ('high_latency', 3), ('service_unavailable', 3), ('slow_query', 2), ('database_error', 1), ('memory_spike', 1), ('cpu_spike', 1), ('user_behavior', 1)]
```

(That distribution is skewed because a [pattern](patterns.md) was active for ten
of the sixty minutes and patterns override type selection while they run.)

## Known limitations

- **No per-type rate.** `weight` decides the *mix*; `base_rate` and patterns
  decide the *amount*. You cannot say "`failed_auth` at 1 % and `slow_query` at
  5 %" directly — use two patterns with different `anomaly_types`.
- **Metadata is not in the log line for text formats.** `standard`, `csv`,
  `syslog` and the web formats render fixed fields, so an anomaly's metadata
  reaches you through the message text (and the sidecar), not as structured
  fields. `json`, `logfmt`, `gelf` and `cef` carry `response_time`; only `json`
  and `gelf` can carry the full nested metadata, and only with `--annotate`.
- **Anomaly messages ignore `message_templates`.** The message *is* the signal,
  so the type owns it.
- **No inter-type causality.** A `disk_full` is not followed by a
  `database_error`. `correlation_id` groups by time, not by cause.
