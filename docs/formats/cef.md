# `cef`

ArcSight Common Event Format: a seven-field pipe-delimited header followed by a
space-separated `key=value` extension.

```text
CEF:0|Device Vendor|Device Product|Device Version|Signature ID|Name|Severity|Extension
```

**Consumed by:** ArcSight, Microsoft Sentinel's CEF connector, QRadar,
Splunk's CEF add-on, and most SIEM ingest paths that predate OCSF.

## Sample output

```bash
logforge preview -f cef -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00
```

```text
--8<-- "docs/_samples/cef.txt"
```

Note how little is in the extension by default: `rt` and `msg`. That is not a
bug, it is the CEF dictionary being strict — see [Fields](#fields).

## Fields

### Header

| Position | Field | Source |
|---|---|---|
| 1 | `CEF:0` | fixed; CEF version 0 |
| 2 | Device Vendor | the `device_vendor` option (`LogForge`) |
| 3 | Device Product | the `device_product` option (`LogGenerator`) |
| 4 | Device Version | the `device_version` option (`1.0`) |
| 5 | Signature ID | the `signature_id` option (`0`) |
| 6 | Name | derived: `f"{device_product} Event {signature_id}"`, truncated to 128 chars |
| 7 | Severity | record `level`, mapped below |

The Name is deliberately *not* the message. CEF's Name is meant to be a stable,
low-cardinality event label; a per-record message there breaks SIEM correlation
rules and can contain a `|`. The message goes in the `msg` extension.

### Level → severity

| `level` | CEF severity | | `level` | CEF severity |
|---|---|---|---|---|
| `TRACE`, `DEBUG` | 1 | | `ERROR`, `ERR` | 8 |
| `INFO`, `INFORMATIONAL` | 3 | | `CRITICAL`, `CRIT`, `FATAL` | 10 |
| `NOTICE` | 4 | | `EMERGENCY`, `ALERT` | 10 |
| `WARN`, `WARNING` | 6 | | anything else | 3 |

CEF severity runs 0-10, so this is a genuine remap, not a copy of the
[syslog](syslog.md#level-severity) 0-7 scale.

### Extension

`rt` is always present and is the record timestamp as **epoch milliseconds**
(`1772355600000`), which is what CEF specifies. `msg` is always last.

Between them, record fields are emitted **only if they map to a CEF dictionary
key**. Anything else is dropped rather than invented as a non-dictionary key,
because a SIEM will reject or quarantine unknown extension keys.

| Record field | CEF key |
|---|---|
| `host` | `src` |
| `authuser` | `suser` |
| `method` | `requestMethod` |
| `path` | `request` |
| `protocol` | `app` |
| `referer` | `requestContext` |
| `user_agent` | `requestClientApplication` |
| `size` | `out` |
| `hostname` | `dvchost` |
| `process` | `dproc` |
| `pid` | `dpid` |

Three more go to CEF's numbered custom slots, each with its `…Label` companion:

| Record field | CEF keys |
|---|---|
| `status` | `cn1` + `cn1Label=httpStatus` |
| `response_time` | `cn2` + `cn2Label=responseTimeMs` |
| `anomaly_type` | `cs1` + `cs1Label=anomalyType` |
| `anomaly_severity` | `cs2` + `cs2Label=anomalySeverity` |
| `anomaly_correlation_id` | `cs3` + `cs3Label=anomalyCorrelationId` |

`timestamp`, `level` and `message` are consumed by the header/`rt`/`msg`;
`request`, `ident` and `facility` are skipped deliberately (the request line is
already decomposed into `requestMethod`/`request`/`app`, and CEF has no ident or
facility concept).

### Escaping

| Where | Escaped |
|---|---|
| header fields | `\` → `\\`, `|` → `\|` |
| extension values | `\` → `\\`, `=` → `\=`, `\r\n`/`\r`/`\n` → `\n` |

This is the CEF rule exactly: a `|` inside a header field would end the field, an
`=` inside an extension value would start a new pair, and a raw newline would end
the event. Extension values are **not** quoted — CEF has no quoting, only
escaping, which is why the escaping has to be right.

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `device_vendor` | `str` | `LogForge` | header field 2 |
| `device_product` | `str` | `LogGenerator` | header field 3, and half the Name |
| `device_version` | `str` | `1.0` | header field 4 |
| `signature_id` | `str` | `0` | header field 5, and the other half of the Name |

```bash
logforge preview -f cef -c 3 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
  --format-options '{"device_vendor":"ACME","device_product":"WAF","device_version":"2.3","signature_id":"100"}'
```

```text
CEF:0|ACME|WAF|2.3|100|WAF Event 100|6|rt=1772355600000 msg=Slow query: 1809ms
CEF:0|ACME|WAF|2.3|100|WAF Event 100|3|rt=1772355603677 msg=User whitetodd logged in
CEF:0|ACME|WAF|2.3|100|WAF Event 100|3|rt=1772355607911 msg=User rebecca85 logged in
```

Unknown keys are rejected at config time:

```console
$ logforge preview -f cef --format-option 'foo=1'
Configuration error:
  output: Unknown output.format_options key 'foo' for format 'cef'. Accepted
keys: device_product, device_vendor, device_version, signature_id (or none).
```

## Grammar

```text
^CEF:0\|(?P<vendor>(?:\\.|[^|\\])*)\|(?P<product>(?:\\.|[^|\\])*)\|(?P<version>(?:\\.|[^|\\])*)\|(?P<signature>(?:\\.|[^|\\])*)\|(?P<name>(?:\\.|[^|\\])*)\|(?P<severity>\d{1,2})\|(?P<extension>.*)$
```

The extension then splits on ` key=` boundaries — not on spaces, since values
contain spaces:

```python
import re

EXT = re.compile(r"(?:^| )(?P<key>[A-Za-z][A-Za-z0-9_]*)=(?P<value>(?:\\.|[^\\])*?)(?= [A-Za-z][A-Za-z0-9_]*=|$)")

def parse_extension(text: str) -> dict[str, str]:
    return {
        m["key"]: m["value"].replace("\\=", "=").replace("\\n", "\n").replace("\\\\", "\\")
        for m in EXT.finditer(text)
    }
```

Equivalent Logstash: the `cef` codec. The conformance suite in
`tests/conformance/` asserts the header shape, that severity is in `0..10`, and
that no unescaped `|` reaches a header field or unescaped `=` reaches an
extension value.

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) rewrite `level` and `message`, so
all 20 shift the header severity and the `msg` extension:

```text
--8<-- "docs/_samples/cef-anomalies.txt"
```

`--annotate` is unusually useful here, because CEF *has* dedicated slots for it
(`cs1`/`cs2`/`cs3` above) and they are real dictionary keys a SIEM will index:

```console
$ logforge generate -f cef -c 2 --seed 42 --anomalies --anomaly-rate 1.0 --annotate \
    --start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-01T00:01:00+00:00 --quiet
CEF:0|LogForge|LogGenerator|1.0|0|LogGenerator Event 0|10|rt=1772323201643 cs1=privilege_escalation cs1Label=anomalyType cs2=0.876417 cs2Label=anomalySeverity cs3=corr_0001 cs3Label=anomalyCorrelationId msg=Privilege escalation for user etl-runner: user -> root via sudo
CEF:0|LogForge|LogGenerator|1.0|0|LogGenerator Event 0|10|rt=1772323229633 cs1=privilege_escalation cs1Label=anomalyType cs2=0.872163 cs2Label=anomalySeverity cs3= cs3Label=anomalyCorrelationId msg=Privilege escalation for user admin: viewer -> editor via setuid binary
```

Note `cs3=` — an empty value for a record whose anomaly has no correlation group.
That is legal CEF and parses to an empty string. Even so, for a training dataset
prefer [`--labels-out`](../anomalies/labels.md): the sidecar keeps the full
severity float and every anomaly-specific numeric field, where `cs2` is rounded
to six decimals and the extras are dropped.

## Known limitations

- **The extension is nearly empty for non-web records.** A `standard`-shaped
  record's `thread_id`, `session_id`, `request_id`, `component` and `trace_id`
  have no CEF dictionary key, so they are dropped: you get `rt` and `msg`. This is
  correct-by-design and still surprising. Use `--anomalies --annotate`, or the
  [Python API](../reference/python-api.md) with records that carry mapped fields,
  to see a fuller extension.
- **Web fields are only generated for the web formats**
  ([`apache_common`](apache-common.md), [`apache_combined`](apache-combined.md),
  [`nginx`](nginx.md)), so `src`, `suser`, `requestMethod`, `request`, `out` and
  `cn1` stay absent from CLI-generated CEF even though the mapping exists.
- **Name is derived, not configurable.** There is no `name` option; change
  `device_product`/`signature_id` instead.
- **No `deviceEventClassId` semantics.** `signature_id` is a free string LogForge
  never varies per record, so every event in a run shares one signature.
- **No CEF syslog prefix.** Real collectors usually see
  `<PRI>Mmm dd hh:mm:ss host CEF:0|…`; LogForge emits the bare CEF event. Prepend
  a [`syslog`](syslog.md) header yourself if your ingest requires one.
- `cs4`-`cs6` / `cn3` are unused, so there is no room for extra custom fields
  without changing the mapping.
