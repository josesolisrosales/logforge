# Temporal patterns

A flat `base_rate` scatters anomalies uniformly across the window. That is fine
for a smoke test and useless for anything time-aware: an alerting rule with a
five-minute window, a rate-of-change detector, an anomaly detector that is
supposed to notice a ramp. Patterns give the rate a **shape over time**.

## The shape of a run

One pattern, `burst`, over a one-hour window:

```yaml
total_logs: 3600
seed: 31
time:
  start_time: '2026-03-01T00:00:00+00:00'
  duration: 1h
output:
  format: logfmt
  file_path: burst.logfmt
  labels_path: burst.labels.jsonl
anomaly_config:
  enabled: true
  base_rate: 0.01
  seed: 31
  patterns:
    - pattern_type: burst
      anomaly_types: [failed_auth, brute_force]
      base_rate: 0.01
      peak_rate: 0.6
      start_offset: 20m
      duration: 10m
```

Labels per minute, straight out of the sidecar (minutes with zero labels
omitted):

```text
min  n
00     1 #
06     4 ####
08     1 #
12     1 #
15     1 #
16     1 #
17     1 #
19     3 ###
20    35 ###################################
21    37 #####################################
22    29 #############################
23    31 ###############################
24    33 #################################
25    34 ##################################
26    38 ######################################
27    33 #################################
28    30 ##############################
29    40 ########################################
32     1 #
35     1 #
36     2 ##
37     2 ##
40     3 ###
43     1 #
...
```

373 labels total: 340 inside the ten-minute burst, 33 scattered by `base_rate`
across the other fifty minutes. And the types confirm the pattern owned the
burst — `failed_auth` 188, `brute_force` 158, everything else in single digits.

## How a pattern combines with `base_rate`

For each record, the effective rate is:

```text
max(anomaly_config.base_rate, pattern_1_rate, pattern_2_rate, …)
```

`max`, not sum. Three consequences:

- A pattern whose rate is below `anomaly_config.base_rate` does nothing.
- Overlapping patterns do not stack; the loudest one wins at each instant.
- **A pattern outside its own active window contributes `0.0`**, not its
  `base_rate`. `patterns[].base_rate` is the floor *inside* the pattern; the
  floor outside it is `anomaly_config.base_rate`.

While at least one pattern has a rate above zero, **type selection is restricted
to that pattern's `anomaly_types`** (intersected with the eligible set for the
format). That is why the burst above is almost pure `failed_auth`/`brute_force`
and why the leftovers, drawn under plain `base_rate`, are a broad mix.

## The six shapes

All six, same window (1h), same seed (31), 3600 records, one type
(`failed_auth`), `anomaly_config.base_rate: 0.0` so only the pattern contributes.
Labels per ten-minute bucket:

| pattern | 0-10m | 10-20m | 20-30m | 30-40m | 40-50m | 50-60m | total |
|---|---|---|---|---|---|---|---|
| `constant` | 56 | 71 | 68 | 67 | 57 | 71 | 390 |
| `burst` | 0 | 0 | 340 | 0 | 0 | 0 | 340 |
| `gradual_increase` | 21 | 78 | 121 | 152 | 175 | 213 | 760 |
| `gradual_decrease` | 218 | 191 | 159 | 106 | 64 | 36 | 774 |
| `periodic` | 169 | 141 | 107 | 171 | 138 | 101 | 827 |
| `spike` | 6 | 7 | 154 | 177 | 8 | 6 | 358 |

The rate curves, exactly:

| `pattern_type` | Rate at progress `p` (0→1 through the pattern) |
|---|---|
| `constant` | `base_rate` |
| `burst` | `peak_rate` (or `base_rate * 10`) for the whole duration |
| `gradual_increase` | `base_rate + (peak - base_rate) * p` |
| `gradual_decrease` | `peak - (peak - base_rate) * p` |
| `spike` | triangular around `p = 0.5`, half-width `0.1`; `base_rate` outside it |
| `periodic` | `base_rate + (peak - base_rate) * (sin(2πp_cycle) + 1) / 2` |

Where `peak` is `peak_rate` if you set it, else a per-shape multiple of
`base_rate`: `×10` for `burst`, `×5` for the two gradients, `×20` for `spike`,
`×3` for `periodic`. Setting `peak_rate` explicitly is strongly preferable to
relying on those multipliers, not least because `base_rate * 20` clamps against
the 1.0 ceiling silently.

### `constant`

A second floor with its own type list. Use it to keep one type present
everywhere while another pattern spikes.

### `burst`

A rectangle: full `peak_rate` for `duration`, nothing outside. The one to use for
"an incident started at T+20m and lasted 10 minutes".

### `gradual_increase` / `gradual_decrease`

A linear ramp across `duration` (the whole window if `duration` is unset). For
testing a detector that is supposed to notice a trend rather than a step.

### `spike`

A triangle centred halfway through the pattern, rising from `base_rate` to
`peak_rate` and back over the middle 20 % of the duration. Sharper than `burst`,
with sides — a plausible "one bad deploy" shape.

### `periodic`

A sine wave with wavelength `period`. `period` is required; without it the
pattern degrades to `constant` at `base_rate`. Good for daily/weekly seasonality
in a long window:

```yaml
patterns:
  - pattern_type: periodic
    anomaly_types: [high_latency]
    base_rate: 0.01
    peak_rate: 0.15
    period: 24h        # in a 7d window: seven cycles
```

## Windows: `start_offset` and `duration`

```yaml
patterns:
  - pattern_type: burst
    anomaly_types: [service_unavailable]
    base_rate: 0.02
    peak_rate: 0.5
    start_offset: 20m     # 20 minutes after the window STARTS
    duration: 10m
```

- `start_offset` is an **offset from `time.start_time`**, not an absolute time.
  It was called `start_time` in 1.0.0, which read like an absolute timestamp and
  was silently treated as an offset; renaming it was a breaking change on
  purpose.
- `duration` unset means "the whole window", which for `burst` means a permanent
  elevated rate and for the gradients means a ramp across the entire run.
- The active test is inclusive at both ends: `start <= t <= start + duration`.
- Nothing stops you offsetting a pattern past the end of the window. It then
  never activates, and you get no warning. Check with the sidecar.

## Combining patterns

```yaml
anomaly_config:
  enabled: true
  base_rate: 0.005          # background noise everywhere
  patterns:
    - pattern_type: periodic
      anomaly_types: [high_latency, slow_query]
      base_rate: 0.01
      peak_rate: 0.08
      period: 6h
    - pattern_type: burst
      anomaly_types: [service_unavailable, database_error]
      base_rate: 0.01
      peak_rate: 0.7
      start_offset: 18h
      duration: 25m
```

That is the standard "normal seasonality plus one incident" dataset: the
detector should tolerate the wave and alert on the burst. Because the burst's
rate (0.7) dominates the wave's (≤ 0.08) while it runs, the incident window is
almost entirely the burst's two types.

## Verifying a pattern

Do not trust the config — count the sidecar. This bucketing script is the one
used for the tables above:

```python
import collections, json

per_min = collections.Counter()
with open("burst.labels.jsonl") as fh:
    for line in fh:
        rec = json.loads(line)
        per_min[rec["timestamp"][11:16]] += 1        # 'HH:MM'

for minute, n in sorted(per_min.items()):
    print(minute, n, "#" * n)
```

For a quick eyeball with no Python:

```console
$ grep -o 'T[0-9][0-9]:[0-9][0-9]' burst.labels.jsonl | sort | uniq -c
...
   1 T00:35
   2 T00:36
   2 T00:37
   3 T00:40
   1 T00:43
```

(Do not `cut` at a fixed column — `line` is variable width, so the offsets move.)

## Known limitations

- **No absolute-time patterns.** Everything is relative to the window start, so
  moving `--start-time` moves the incident with it. That is usually what you
  want; if it is not, compute the offset yourself.
- **No per-pattern severity.** Severity comes from the type's `severity_range`,
  so a `burst` cannot also mean "and more severe". Give the pattern its own type
  with a tighter `severity_range` instead.
- **Rates are clamped by probability, not by count.** A `peak_rate` of `0.9`
  means 90 % of the records in that window are anomalies; it does not mean 90 %
  of the *file*, and the total number of anomalies still depends on how many
  records land inside the pattern's window. Combine with
  `time.distribution: normal` and the two interact.
- **Patterns do not create records**, they only re-label existing ones. To make
  an incident window *denser in traffic* as well as in anomalies, shape the
  timestamps too — see [Time and volume](../configuration/time.md).
