# `format_options`

Per-format formatter knobs. Every option is declared, typed, defaulted and
validated at config time — there are no undocumented options and no silently
ignored ones.

## The complete list

| Format | Option | Type | Default |
|---|---|---|---|
| [`standard`](standard.md) | `timestamp_format` | `str` | `%Y-%m-%d %H:%M:%S` |
| [`json`](json.md) | `pretty` | `bool` | `false` |
| [`apache_common`](apache-common.md) | — | | |
| [`apache_combined`](apache-combined.md) | — | | |
| [`nginx`](nginx.md) | — | | |
| [`syslog`](syslog.md) | `facility` | `int` (0-23) | `16` |
| | `hostname` | `str` | `localhost` |
| [`csv`](csv.md) | `fields` | `list[str]` | `["timestamp", "level", "message"]` |
| | `delimiter` | `str` (1 char) | `,` |
| [`logfmt`](logfmt.md) | — | | |
| [`gelf`](gelf.md) | `host` | `str` | `localhost` |
| | `version` | `str` | `1.1` |
| [`cef`](cef.md) | `device_vendor` | `str` | `LogForge` |
| | `device_product` | `str` | `LogGenerator` |
| | `device_version` | `str` | `1.0` |
| | `signature_id` | `str` | `0` |
| [`custom`](custom.md) | `template` | `str` | **required** |

Four formats take no options at all. That is not an omission: CLF, combined,
nginx's `combined` and logfmt are fixed grammars, and a "tunable" version of them
would no longer be the format.

## Three ways to set them

### `--format-option key=value` (repeatable)

The value is parsed as JSON, falling back to the literal string if it is not
valid JSON. So `pretty=true` is a boolean, `facility=3` is an int,
`timestamp_format=%H:%M:%S` is a string, and `fields=["level","message"]` is a
list:

```console
$ logforge preview -f csv -c 1 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --format-option 'delimiter=|' --format-option 'fields=["level","message"]'
level|message
WARNING|Slow query: 1809ms
```

Quote the whole `key=value` in your shell. `|`, `;`, `[`, `]`, `"` and `*` all
mean something to a shell and nothing to LogForge.

### `--format-options '<json object>'`

One JSON object, for when you are setting several at once:

```console
$ logforge preview -f cef -c 1 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --format-options '{"device_vendor":"ACME","device_product":"WAF","device_version":"2.3","signature_id":"100"}'
CEF:0|ACME|WAF|2.3|100|WAF Event 100|6|rt=1772355600000 msg=Slow query: 1809ms
```

### A config file

```yaml
output:
  format: csv
  format_options:
    fields: [timestamp, level, response_time, message]
    delimiter: ','
```

See [Configuration files](../configuration/files.md).

## Precedence and merging

Options merge **per key**, in the order defaults → config file → CLI. A CLI
option does not wipe the config file's other options:

```yaml
# fo.yaml
total_logs: 2
seed: 20260820
time:
  start_time: '2026-03-01T09:00:00+00:00'
  end_time: '2026-03-01T09:00:12+00:00'
output:
  format: csv
  format_options:
    fields: [level, message]
```

```console
$ logforge generate --config fo.yaml --format-option 'delimiter=;' --quiet
level;message
WARNING;Slow query: 1809ms
INFO;User whitetodd logged in
```

`fields` survived from the file, `delimiter` came from the flag. `--format-option`
and `--format-options` merge into each other the same way, with `--format-option`
applied second; `--template` is applied last and beats both. Full rules in
[Precedence](../configuration/precedence.md).

## Validation

Four separate checks, all before generation starts.

**Unknown key for this format** — the accepted keys are listed for you:

```console
$ logforge preview -f cef --format-option 'foo=1'
Configuration error:
  output: Unknown output.format_options key 'foo' for format 'cef'. Accepted
keys: device_product, device_vendor, device_version, signature_id (or none).
```

```console
$ logforge preview -f apache_common --format-option 'delimiter=;'
Configuration error:
  output: Unknown output.format_options key 'delimiter' for format
'apache_common'. Accepted keys: none (or none).
```

In 1.0.0 both of those were accepted and ignored. Typos, wrong-format options and
options for a format you *used* to be generating are now errors.

**Wrong type:**

```console
$ logforge preview -f csv --format-option 'delimiter=5'
Configuration error:
  output: output.format_options.delimiter for format 'csv' must be str, got int.
```

**Per-option semantics** — each option carries its own validator:

```console
$ logforge preview -f syslog --format-option 'facility=99'
Configuration error:
  output: syslog facility must be in 0..23, got 99.

$ logforge preview -f csv --format-option 'delimiter=;;'
Configuration error:
  output: csv delimiter must be a single character, got ';;'.

$ logforge preview -f csv --format-option 'fields=[]'
Configuration error:
  output: csv fields must be a non-empty list of field names.
```

**Required options:**

```console
$ logforge preview -f custom
Configuration error:
  output: Format 'custom' requires output.format_options.template. Example:
{"template": "{timestamp} [{level}] {message}"}
```

Malformed flag syntax is caught earlier still, by the CLI parser, and exits with
click's usage error rather than a configuration error:

```console
$ logforge preview -f csv --format-option 'delimiter'
Error: Invalid value for '--format-option': Expected 'key=value', got 'delimiter'. Example: --format-option pretty=true

$ logforge preview -f csv --format-options '{oops}'
Error: Invalid value for '--format-options': Invalid JSON: Expecting property name enclosed in double quotes (column 2).
```

## Options that do less than they look like they do

- [`syslog`](syslog.md#format_options)'s `facility` and `hostname` pin the whole
  run when set, and are ignored entirely when not — there is no way to pin a
  subset of lines.
- [`gelf`](gelf.md#format_options)'s `host` always wins, so one run is one host,
  even though the record's own `hostname` still rides along as `_hostname`.
- [`csv`](csv.md#format_options)'s `fields` cannot conjure fields the record does
  not have; unknown names become empty columns.

## Discovering options at the terminal

`logforge list-formats` prints every format with a real sample line, and
`logforge preview -f <format>` renders a handful with whatever options you pass —
which is the fastest way to check an option does what you expect before committing
it to a config file:

```bash
logforge list-formats
logforge preview -f json --format-option 'pretty=true' -c 2
```

The generated [CLI reference](../reference/cli.md) carries the flag help text
verbatim from the source.
