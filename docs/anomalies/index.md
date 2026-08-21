# How injection works

Anomaly injection turns a fraction of otherwise-normal records into records that
look like something went wrong: a failed login burst, a 25-second request, a
disk at 98.5 %. The point is not the log line — it is that **you know which
lines they are**, so you can score a detector against ground truth.

Off by default. Two flags turn it on:

```console
$ logforge generate -c 12 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --anomalies --anomaly-rate 0.35 -q
--8<-- "docs/_samples/standard-anomalies.txt"
```

Four of those twelve lines are anomalies. Nothing in the output says so — that
is deliberate, and it is what [`--labels-out`](labels.md) is for.

## The pipeline

For every record, in order:

1. **Roll.** `random() < rate`, where `rate` is
   `max(anomaly_config.base_rate, every active pattern's rate)` at this
   record's timestamp. See [Temporal patterns](patterns.md).
2. **Pick a type.** From the types that are *both* configured in
   `anomaly_types` *and* relevant to the output format, weighted by
   `weight`. If a [pattern](patterns.md) is active at this timestamp, only that
   pattern's types are candidates.
3. **Draw a severity.** `uniform(*severity_range)` — default `0.1`-`1.0`.
4. **Build metadata.** Type-specific numbers derived from the severity: the IP,
   the failure count, the millisecond figure. Every type contributes real keys.
5. **Rewrite the record.** Level, message, and format-appropriate side effects
   (HTTP status for web formats, facility and process for syslog).
6. **Emit the label** to the sidecar, if you asked for one.

Steps 1-4 draw from an RNG that is re-seeded per record from
`(seed, record_index)`, so anomalies are as reproducible as everything else and
do not shift when you change `--batch-size` or `--workers`. See
[Determinism](../getting-started/determinism.md).

## Severity drives everything

`severity` is a single number in `0.0`-`1.0` and it is not decoration — the
metadata is computed from it. Pin everything except severity:

```yaml
total_logs: 1
seed: 9
time:
  start_time: '2026-03-01T00:00:00+00:00'
  duration: 1s
anomaly_config:
  enabled: true
  base_rate: 1.0
  seed: 9
  correlation_probability: 0.0
  anomaly_types:
    failed_auth:
      weight: 1.0
      severity_range: [0.1, 0.1]     # then 0.5, then 0.85
```

```text
0.10  2026-03-01 00:00:00 - WARNING - Authentication failed for user ops-oncall via oauth from 185.220.150.233 (3 consecutive failures)
0.50  2026-03-01 00:00:00 - WARNING - Authentication failed for user ops-oncall via oauth from 185.220.150.233 (11 consecutive failures)
0.85  2026-03-01 00:00:00 - ERROR - Authentication failed for user ops-oncall via oauth from 185.220.150.233 (18 consecutive failures)
```

The **failure count** scales with severity (3 → 11 → 18) and the **level**
switches. The user, auth method and IP are drawn from the same RNG position, so
they do not move — severity changes the magnitude of the anomaly, not the
identities involved.

Every type has a low and a high level, and the switch happens at **severity
`>= 0.8`**:

| Severity | Level used |
|---|---|
| `< 0.8` | the type's low level (`WARNING` for `failed_auth`) |
| `>= 0.8` | the type's high level (`ERROR` for `failed_auth`) |

Per-type levels are in the [type catalog](types.md). If you want a dataset where
severity is a *learnable* signal rather than a label you also happen to have,
widen `severity_range`; if you want a hard binary problem, pin it.

## Format determines which types can fire

Some anomalies cannot be expressed in some formats — there is no way for an
Apache Common line to say "memory at 96 %", because the format has no field for
it. `format_mappings` encodes that, and it **intersects** with `anomaly_types`:

| Format | Default `format_mappings` entry | Eligible |
|---|---|---|
| `apache_common` | `failed_auth`, `brute_force`, `suspicious_access`, `service_unavailable`, `unusual_volume` | all 5 |
| `apache_combined` | the five above plus `geographic_anomaly` | all 6 |
| `syslog` | `privilege_escalation`, `failed_auth`, `service_unavailable`, `resource_exhaustion`, `network_error` | all 5 |
| `json` | `high_latency`, `memory_spike`, `cpu_spike`, `slow_query`, `database_error`, `user_behavior` | all 6 |
| `nginx`, `standard`, `csv`, `logfmt`, `gelf`, `cef`, `custom` | *(none)* | all 15 configured types |

Measured, not inferred: 2000 records at `base_rate: 0.5`, seed 5, counting
distinct `type` values in the sidecar, gives 15 / 6 / 5 / 5 / 6 / 15 / 15 for
`standard` / `json` / `syslog` / `apache_common` / `apache_combined` / `nginx` /
`csv`.

Two consequences to know about:

- **A type in `format_mappings` that is not in `anomaly_types` never fires.** The
  two shipped defaults are kept consistent, so this only bites once you write
  your own `anomaly_types` — which **replaces** the built-in map rather than
  adding to it. Narrowing it to one type narrows every format's candidate set:

    ```yaml
    anomaly_config:
      enabled: true
      anomaly_types:
        memory_spike: {weight: 1.0}    # syslog now has nothing eligible at all
    ```

    List every type you want, not just the new one, and check it against the
    mapping for the format you are generating.

- **The same seed and rate give different types at the same record index in
  different formats**, because the candidate sets differ. Same flags, `-f json`
  then `-f csv`, second labelled record:

    ```text
    json  {"line": 2, ..., "type": "memory_spike",         "severity": 0.13057712831648613, "correlation_id": null}
    csv   3,           ...,       privilege_escalation,            0.13057712831648613,      null
    ```

    The severity draw is identical — the *type* selection is not. (The line
    number differs too: the CSV log has a header row.)

To take the mapping out of the picture entirely, set it empty
(`format_mappings: {}`) — then every configured type is eligible for every
format. The messages stay coherent; only the format-specific side effects drop
away.

## What changes in the record

| Format family | What injection does |
|---|---|
| `standard`, `json`, `csv`, `logfmt`, `gelf`, `cef`, `custom` | rewrites `level` and `message`; copies any millisecond figure into `response_time` |
| `apache_common`, `apache_combined`, `nginx` | the above **plus** HTTP status, path, size, `authuser`, user agent and response time |
| `syslog` | the above **plus** `facility` and `process` (e.g. `authpriv`/`sshd` for `failed_auth`) |

The input record is never mutated in place — injection returns a copy — and only
[canonical field names](../getting-started/concepts.md) are written, so a
`response_time` from an anomaly is the same field a normal record uses.

## Correlation groups

Related anomalies can share a `correlation_id`, which is what lets you test
"did the detector group these into one incident?":

- With probability `correlation_probability` (default `0.3`), an anomaly joins a
  group instead of standing alone.
- It reuses an existing group if that group's most recent event is within
  `correlation_window` (default `5m`); otherwise it opens a new one,
  `corr_0001`, `corr_0002`, …
- The id appears in the [label sidecar](labels.md), and in the in-line
  annotation if you enabled it.

```text
{"line": 12, "timestamp": "2026-03-01T00:05:31.561705+00:00", "type": "slow_query", "severity": 0.42865481536629335, "correlation_id": "corr_0001"}
```

!!! warning "Correlation is a grouping key, not a story"
    Members of a group are not causally related and do not share an entity — no
    common user, host or request id. The group says "these arrived within
    `correlation_window` of each other and were tagged the same". Treat it as a
    synthetic incident id, not as a causal chain. See [what LogForge does not
    give you](ml-cookbook.md#what-logforge-does-not-give-you).

## Rate is a probability, not a quota

`--anomaly-rate 0.35` means each record independently has a 0.35 chance. It does
**not** mean exactly 35 % of the file. Over 3600 records the sampling error is a
couple of percent; over 20 it can be anything. If your test needs an exact
count, count the sidecar — that is the ground truth:

```console
$ wc -l < labels.jsonl
373
```

(3600 records, the burst config from [Temporal patterns](patterns.md).)

## Turning it on

=== "CLI"

    ```bash
    logforge generate -f json -c 100000 --anomalies --anomaly-rate 0.02 \
      -o app.jsonl --labels-out labels.jsonl
    ```

=== "Config file"

    ```yaml
    anomaly_config:
      enabled: true
      base_rate: 0.02
      correlation_probability: 0.3
      correlation_window: 5m
      anomaly_types:
        high_latency: {weight: 2.0, severity_range: [0.6, 1.0]}
        slow_query:   {weight: 1.0}
    output:
      file_path: app.jsonl
      labels_path: labels.jsonl
    ```

=== "Separate anomaly file"

    ```bash
    logforge generate -f json -c 100000 --anomaly-config anomalies.json \
      -o app.jsonl --labels-out labels.jsonl
    ```

    `--anomaly-config` **replaces** `anomaly_config` wholesale; it does not merge
    with the file's. It also implies nothing about `enabled` — put
    `"enabled": true` in the JSON.

`--anomalies` sets `anomaly_config.enabled`; `--anomaly-rate` sets
`anomaly_config.base_rate`. Everything else needs a config file. Full field list
in the [reference](../configuration/reference.md#anomaly_config).

## Next

- [Anomaly type catalog](types.md) — all 20 types, their messages and levels
- [Temporal patterns](patterns.md) — bursts, ramps, spikes, periodic waves
- [Out-of-band labels](labels.md) — the sidecar contract
- [ML dataset cookbook](ml-cookbook.md) — end to end, with a train/test split
