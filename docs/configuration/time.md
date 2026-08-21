# Time and volume

Every run has exactly one resolved window: a start, an end, a count, and a rule
for placing timestamps inside it. This page is how that gets decided.

## The two triangles

**Volume:** `total_logs`, `time.duration`, `time.rate`. Any two determine the
third.

**Window:** `time.start_time`, `time.end_time`, `time.duration`. Any two determine
the third.

`duration` is a leg of both, which is why they interlock. Set at most two legs per
triangle; LogForge derives the rest and tells you which is which.

Every `--dry-run` and `validate-config` starts with the resolution summary:

```console
$ logforge generate --rate 500 --duration 1h --dry-run
Time: 1,800,000 logs (derived) over 1h (given) at 500.00 logs/s (given) from
      2026-08-20T20:45:13.495184+00:00 to 2026-08-20T21:45:13.495184+00:00 [UTC, even, jitter 10%]
```

`(given)` = you set it. `(derived)` = computed from the other two.
`(default)` = nobody set it and it could not be derived.

### The cases

| You give | You get |
|---|---|
| nothing | 1000 logs over 1d ending now |
| `-c 1000` | 1000 logs over 1d (`default`) ending now |
| `--rate 500 --duration 1h` | 1 800 000 logs (`derived`) |
| `-c 1000000 --rate 500/s` | duration `33m20s` (`derived`) |
| `--rate 30/m --duration 2h` | 3600 logs (`derived`) at 0.5/s |
| `-c 100 --start-time T --end-time T+1m` | duration `1m`, rate `1.67/s`, both `derived` |
| `-c 100 --end-time T --duration 1w` | window `[T-1w, T]` |

All seven verified as shown. Two more rules worth stating explicitly:

- The default window is **`[now - duration, now]`** — it ends now, it does not
  start now. In 1.0.0 it started at `now`, so every default run was timestamped in
  the future.
- The default `duration` is `1d` and the default `total_logs` is `1000`.

### Conflicts are errors

```console
$ logforge validate-config volume.json
Configuration error:
  <config>: Inconsistent volume: total_logs=1000 over time.duration=1h implies
time.rate=0.277778/s, but time.rate=5/s was given. Specify at most two of
total_logs, time.duration, time.rate.
```

```console
$ logforge validate-config window.json
Configuration error:
  <config>: Inconsistent time window: time.start_time..time.end_time spans 1h,
but time.duration is 2h. Specify at most two of time.start_time,
time.end_time, time.duration.
```

The window check tolerates a 1-second discrepancy, because a window built from
`start`/`end` timestamps with sub-second components and a duration written as
`1h` should not fail on rounding. The volume check is a relative tolerance of
`1e-6`.

In 1.0.0 both conflicts were silently resolved in favour of whichever leg the code
read first, which meant `--rate` was frequently ignored.

## Durations

```text
30s   15m   2h   7d   1w   1d12h   1h30m   0.5h   PT30M   P1DT2H
```

Compact form (`w`/`d`/`h`/`m`/`s`, case-insensitive, fractional values allowed,
components concatenated) or ISO-8601. Anything else is rejected up front:

```console
$ logforge generate --duration 5x
Error: Invalid value for '--duration': Invalid duration '5x'. Use a compact form like '30s', '15m', '2h', '7d', '1w', '1d12h', or ISO-8601 like 'PT30M'.
```

Durations are rendered back in the same compact form, losslessly:
`timedelta(seconds=90)` prints as `1m30s`, `timedelta(days=1)` as `1d`. A
round-tripped config always re-parses.

## Rates

`--rate` accepts a bare number (logs per second) or `<n>/<unit>`:

| Written | Means |
|---|---|
| `500` | 500/s |
| `500/s` | 500/s |
| `30/m` | 0.5/s |
| `1000/h` | 0.2778/s |
| `86400/d` | 1/s |

Rate is a *volume* knob, not a throughput throttle: it decides how many
timestamps land in the window, not how fast LogForge writes. Generation runs as
fast as it can. There is no `--sleep`-style pacing mode.

## Timestamps inside the window

`time.distribution` decides placement. Six logs over one minute, seed `5`:

| `even` | `uniform` | `normal` | `exponential` |
|---|---|---|---|
| `00:00:00` | `00:00:03` | `00:00:16` | `00:00:19` |
| `00:00:10` | `00:00:17` | `00:00:21` | `00:00:27` |
| `00:00:20` | `00:00:23` | `00:00:27` | `00:00:40` |
| `00:00:29` | `00:00:30` | `00:00:31` | `00:00:45` |
| `00:00:39` | `00:00:48` | `00:00:34` | `00:00:45` |
| `00:00:49` | `00:00:48` | `00:00:41` | `00:00:50` |

- **`even`** (default) — equal spacing plus `jitter`, so a rate is visible in the
  output but the timestamps are not robotically periodic.
- **`uniform`** — independent uniform draws, then sorted. Clumps and gaps, like
  real traffic without a trend.
- **`normal`** — clustered around `center` with spread `sigma`. This is the "one
  busy period in the middle of the window" shape.
- **`exponential`** — Poisson arrivals: exponential inter-arrival gaps. The right
  choice for modelling independent request arrivals, and the one that produces
  duplicate-second timestamps naturally.

Timestamps are always **sorted ascending** and always inside the window, whatever
the distribution.

### `jitter`

`0.0`-`1.0`, default `0.1`, and **only** valid with `distribution: even` — the
other three already randomise spacing:

```console
$ logforge validate-config jitter.json
Configuration error:
  time: time.jitter only applies to time.distribution='even';
distribution='normal' already randomizes spacing. Remove time.jitter or set
distribution='even'.
```

`jitter: 0` gives exactly periodic timestamps, which is what you want when you are
testing a rate-detection heuristic and nothing else.

### `distribution_params`

Only `normal` takes parameters, and only two:

| Key | Default | Range | Meaning |
|---|---|---|---|
| `center` | `0.5` | `> 0` and `< 1` | peak position as a fraction of the window |
| `sigma` | `1/6` | `> 0` and `<= 0.5` | standard deviation as a fraction of the window |

```yaml
time:
  distribution: normal
  distribution_params:
    center: 0.8      # peak at 80% through the window
    sigma: 0.05      # a tight spike
```

Both bounds and the allowlist are enforced:

```console
Configuration error:
  time: Unknown time.distribution_params key 'center' for distribution 'even'.
Accepted: none (or none).

Configuration error:
  time: time.distribution_params.sigma for distribution 'normal' must be > 0
and <= 0.5, got 0.9.
```

1.0.0 accepted `distribution_params` for every distribution and ignored them
everywhere but `normal`.

## Timezones

`time.timezone` accepts four forms:

| Form | Example | Notes |
|---|---|---|
| `UTC` | `UTC` | the default, case-insensitive |
| `local` | `local` | the system zone, resolved at config time |
| IANA name | `America/New_York` | via `zoneinfo`; DST-aware |
| fixed offset | `+05:30`, `-0800` | no DST |

```console
$ logforge generate -c 10 --timezone America/New_York --start-time 2026-03-01T00:00:00 --dry-run
Time: 10 logs (given) over 1d (default) at 0.000115741 logs/s (derived) from
      2026-03-01T00:00:00-05:00 to 2026-03-02T00:00:00-05:00 [America/New_York, even, jitter 10%]
```

A naive `start_time`/`end_time` is interpreted **in `time.timezone`**; an aware one
is converted to it. Either way every timestamp LogForge produces is timezone-aware
— which is what makes CLF's `%z` render `+0000` instead of 1.0.0's empty offset.

Unknown zones fail immediately:

```console
$ logforge generate --timezone Mars/Olympus
Error: Invalid value for '--timezone': Unknown timezone 'Mars/Olympus'. Use 'UTC', 'local', an IANA name like 'America/New_York', or a fixed offset like '+05:30'.
```

!!! warning "`local` and reproducibility"
    `local` is resolved from the machine's zone, so the same config produces
    different offsets on a laptop and in CI. The *instants* are the same and the
    byte output is not. Pin a zone for anything you diff.

## Reproducibility

A window anchored to `now` is not reproducible, and `--seed` cannot fix that:

```text
warning: --seed is set but the time window is anchored to 'now'; output will differ
between runs. Pin --start-time or --end-time for byte-identical output.
```

Pin `--start-time` or `--end-time` (either is enough — the other is derived) and
the run is byte-identical. Full rules in
[Determinism](../getting-started/determinism.md).

## Which knob do I want?

| Goal | Flags |
|---|---|
| a fixed-size file | `-c 1000000` |
| a fixed-length window | `--duration 24h` |
| "what does 500 rps for an hour look like" | `--rate 500 --duration 1h` |
| a reproducible file | `-c N --start-time 2026-03-01T00:00:00+00:00` |
| replay a specific incident window | `--start-time … --end-time …` |
| one traffic spike | `--distribution normal --distribution-params` via config |
| Poisson arrivals for a queue test | `--distribution exponential` |
| exactly periodic timestamps | `--distribution even --jitter 0` |
