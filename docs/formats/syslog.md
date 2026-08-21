# `syslog`

RFC 3164 (BSD) syslog: a numeric priority in angle brackets, a `Mmm dd hh:mm:ss`
timestamp, a hostname, a `tag[pid]`, then the message.

**Consumed by:** rsyslog, syslog-ng, `SYSLOGLINE` grok, `logger`-compatible
tooling, and most network appliances' log collectors.

## Sample output

```bash
logforge preview -f syslog -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/syslog.txt"
```

Two details that 1.0.0 got wrong and this version gets right:

- **The day is space-padded.** `Mar  1` has two spaces; RFC 3164 mandates
  `%2d`, not `%d`. Built by hand rather than with `strftime %e`, which is not
  portable to Windows.
- **The hostname and facility come from the record** unless you pin them.
  1.0.0 emitted `localhost` and `<134>` on every single line regardless of what
  the record said.

## Fields

Layout: `<PRI>Mmm dd hh:mm:ss hostname tag[pid]: message`

| Part | Source | Example |
|---|---|---|
| `PRI` | `facility * 8 + severity(level)` | `188` = facility 23 × 8 + 4 (`WARNING`) |
| timestamp | `timestamp`, `%b %2d %H:%M:%S` | `Mar  1 09:00:00` |
| `hostname` | the `hostname` option if set, else record `hostname` | `laptop-02.maldonado.net` |
| `tag` | record `process`, falling back to `logforge` | `nodejs` |
| `pid` | record `pid`, falling back to `1` | `4526` |
| `message` | record `message` | `Slow query: 1809ms` |

The tag is stripped of `[`/`]` and truncated to 32 characters, and the hostname
is stripped of whitespace, because either would otherwise break the grammar.

### Level → severity

| `level` | severity | | `level` | severity |
|---|---|---|---|---|
| `EMERGENCY` | 0 | | `WARNING` | 4 |
| `ALERT` | 1 | | `NOTICE` | 5 |
| `CRITICAL` | 2 | | `INFO` | 6 |
| `ERROR` | 3 | | `DEBUG` | 7 |

An unrecognised level maps to 6 (`INFO`).

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `facility` | `int` (0-23) | `16` | **pins** the facility for every line when set |
| `hostname` | `str` | `localhost` | **pins** the hostname for every line when set |

Precedence is: the option if you set it, else the record's own value, else the
default. Setting one collapses a multi-host corpus onto a single host, which is
exactly what you want when the corpus is meant to be one machine:

```console
$ logforge preview -f syslog -c 2 --seed 7 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:05:00+00:00 \
    --format-options '{"facility": 3, "hostname": "web-01"}'
<31>Mar  1 09:00:03 web-01 redis[6077]: Debug message: fetch completed
<28>Mar  1 09:02:41 web-01 postgres[2431]: Slow query: 3394ms
```

Leave them unset and the per-record values generated for you come through, which
is the fix for 1.0.0's constant `localhost`/`<134>`:

```console
$ logforge preview -f syslog -c 2 --seed 7 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:05:00+00:00
<55>Mar  1 09:00:03 db-04.freeman.com redis[6077]: Debug message: fetch completed
<180>Mar  1 09:02:41 laptop-05.wilson.com postgres[2431]: Slow query: 3394ms
```

`process` and `pid` have no equivalent option; they always come from the record.

Out-of-range `facility` values fall back to the option's value rather than
producing a malformed `PRI`, and the option itself is validated at config time:

```console
$ logforge preview -f syslog --format-option 'facility=99'
Configuration error:
  output: syslog facility must be in 0..23, got 99.
```

## Grammar

```text
^<(?P<pri>\d{1,3})>(?P<timestamp>[A-Z][a-z]{2} [ \d]\d \d{2}:\d{2}:\d{2}) (?P<hostname>\S+) (?P<tag>[^\[\s]+)\[(?P<pid>\d+)\]: (?P<message>.*)$
```

Note `[ \d]\d` for the day — that is the space-padding requirement. Equivalent
grok: `%{SYSLOGLINE}`. Asserted by the conformance suite in `tests/conformance/`.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) are visible, and `syslog` is the
most expressive of the fixed-layout formats because the anomaly handler rewrites
`process` and `facility` as well as `level` and `message` — an auth failure
arrives from `sshd` on the `auth` facility, a service outage from `systemd`:

```text
--8<-- "docs/_samples/syslog-anomalies.txt"
```

Compare the priorities: `<27>` (daemon.err) for the service outage, `<84>`
(authpriv.warning) for the auth failure, against `<150>`/`<174>` for the normal
lines.

`--annotate` has no visible effect — RFC 3164 has no structured-data section. Use
`--labels-out`.

## Known limitations

- **RFC 3164 only.** No RFC 5424 (`<PRI>1 ISO8601 host app procid msgid
  [structured@data] msg`). RFC 5424 is the format you actually want for anything
  modern, and LogForge does not emit it.
- The RFC 3164 timestamp has **no year and no timezone**. A collector infers both,
  usually as "the current year, my local time". This makes syslog a poor choice
  for a dataset spanning a year boundary, and it means the `--timezone` you set is
  not recoverable from the output.
- No message-length truncation. RFC 3164 caps a packet at 1024 bytes; LogForge
  writes whatever the message is. Long anomaly messages can exceed it.
- `facility` and `hostname` are all-or-nothing: one pinned value for the whole
  run, or the generated per-record values. There is no way to pin a subset.
