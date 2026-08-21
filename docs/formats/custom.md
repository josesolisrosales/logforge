# `custom`

A `str.format` template rendered against the record. The escape hatch for a
layout LogForge does not ship.

**Consumed by:** whatever you are testing. This is the format to reach for when
you need to reproduce one specific application's log line.

## Sample output

```bash
logforge preview -f custom -c 12 --seed 20260820 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:00:12+00:00 \
  --template '{timestamp} [{level}] {message}'
```

```text
--8<-- "docs/_samples/custom.txt"
```

## Fields

Any record key is a template placeholder. The record's shape depends on the log
type and on which contextual extras a given line drew — see [Core
concepts](../getting-started/concepts.md). The three always present are
`timestamp`, `level` and `message`.

`datetime` values are converted to their ISO-8601 string **before** formatting;
everything else is passed through as its Python value.

A placeholder the record does not carry renders as `<missing:key>` instead of
raising, so one unlucky record cannot kill a 10-million-line run:

```console
$ logforge preview -f custom -c 2 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --template '{timestamp} {nope} {level}'
2026-03-01T09:00:00+00:00 <missing:nope> WARNING
2026-03-01T09:00:05.515810+00:00 <missing:nope> INFO
```

That marker is the signal to fix your template — grep the output for
`<missing:` before you trust a dataset. It also fires for keys that exist on
*some* records only (`session_id`, `component`, `trace_id`, …), which makes
`custom` a poor fit for optional fields.

## `format_options`

| Option | Type | Default | Effect |
|---|---|---|---|
| `template` | `str` | **required** | the `str.format` template |

`--template` is a shorthand for `--format-option 'template=…'`, and it wins if
you pass both:

```console
$ logforge preview -f custom -c 1 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --template 'A {message}' --format-options '{"template":"B {message}"}'
A Slow query: 1809ms
```

There is no default template. Omitting it is a config error, not a fallback:

```console
$ logforge preview -f custom
Configuration error:
  output: Format 'custom' requires output.format_options.template. Example:
{"template": "{timestamp} [{level}] {message}"}
```

And `--template` only applies to `-f custom`:

```console
$ logforge preview -f json --template 'X {message}'
Configuration error:
  output: Unknown output.format_options key 'template' for format 'json'.
Accepted keys: pretty (or none).
```

## The template language

Full `str.format` field syntax, with the record as the mapping.

### Alignment and padding

```console
$ logforge preview -f custom -c 2 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --template '{level:<8}| {message}'
WARNING | Slow query: 1809ms
INFO    | User whitetodd logged in
```

### Literal braces

Double them. This is how you fake a JSON-ish line with keys `json` does not emit:

```console
$ logforge preview -f custom -c 1 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --template '{{"t":"{timestamp}"}}'
{"t":"2026-03-01T09:00:00+00:00"}
```

Prefer [`json`](json.md) for real JSON — hand-built JSON has no escaping, so a
message containing a `"` produces an invalid line.

### Errors surface before the first line, not at line 900 000

A template that cannot render fails the run with exit status 1 and an empty
output file — verified with `-c 500000`, which produced a zero-byte file rather
than half a dataset:

```console
$ logforge preview -f custom --template '{timestamp'
Configuration error: expected '}' before end of string

$ logforge preview -f custom --template '   '
Configuration error:
  output: custom format template must be a non-empty string, for example
"{timestamp} [{level}] {message}".
```

## Recipes

Every one of these was run against `--seed 20260820` over the same 12-second
window used above.

| Goal | Template |
|---|---|
| Python `logging` default | `'{timestamp} {level} {message}'` |
| Bracketed level, no date | `'[{level}] {message}'` |
| Key-value, but your own key names | `'ts={timestamp} lvl={level} msg="{message}"'` |
| Tab-separated for `cut`/`awk` | `$'{timestamp}\t{level}\t{message}'` |

The `\t` in the last one is interpreted by **your shell**, not by LogForge — use
`$'…'` in bash/zsh, or a [config file](../configuration/files.md) with a real tab
character, or you will get a literal backslash-t.

For anything beyond the three guaranteed fields, pair the template with
`--custom-fields`, which puts a key on **every** record and so avoids
`<missing:…>`:

```console
$ logforge generate -f custom -c 3 --seed 20260820 \
    --start-time 2026-03-01T09:00:00+00:00 --end-time 2026-03-01T09:00:12+00:00 \
    --template '{timestamp} {level:<5} {service} - {message}' \
    --custom-fields '{"service":"checkout"}' --quiet
2026-03-01T09:00:00+00:00 WARNING checkout - Slow query: 1809ms
2026-03-01T09:00:03.677206+00:00 INFO  checkout - User whitetodd logged in
2026-03-01T09:00:07.911283+00:00 INFO  checkout - User rebecca85 logged in
```

A log4j-shaped `'{timestamp} [{thread_id}] {level:<5} {component} - {message}'`
is tempting and *mostly* works, but `thread_id` and `component` are contextual
extras drawn per record, so you get lines like:

```text
2026-03-01T09:00:00+00:00 [20] WARNING <missing:component> - Slow query: 1809ms
2026-03-01T09:00:07.911283+00:00 [<missing:thread_id>] INFO  <missing:component> - User rebecca85 logged in
```

Use `--custom-fields` for the fields you need on every line.

## Grammar

Whatever you wrote. LogForge cannot validate your output against a spec it does
not know, so `custom` is the one format the conformance suite in
`tests/conformance/` checks only for "the template's literal text survives and no
`<missing:` marker appears".

## Anomaly behaviour

All 20 [anomaly types](../anomalies/types.md) reach the record; what is *visible*
is exactly what your template selects. `level` and `message` are rewritten by
every type, so the default `{timestamp} [{level}] {message}` shows all of them:

```text
--8<-- "docs/_samples/custom-anomalies.txt"
```

To see the anomaly-set numeric fields, name them — but remember they are only set
on the anomalous records, so the others render `<missing:response_time>`. If you
want a clean labelled dataset, use [`--labels-out`](../anomalies/labels.md) and
leave the template alone.

With `--annotate`, `{anomaly_type}`, `{anomaly_severity}` and
`{anomaly_correlation_id}` become available on annotated records, and
`<missing:…>` on everything else.

## Known limitations

- **No optional placeholders.** There is no `{key?}` or default-value syntax, so
  a template naming a contextual extra is guaranteed to emit `<missing:…>` on most
  lines. Use [`json`](json.md) or [`logfmt`](logfmt.md), which simply omit absent
  keys.
- **No `datetime` format specs.** `timestamp` is already a string by the time your
  template sees it, so `{timestamp:%Y-%m-%d}` fails:

    ```console
    $ logforge preview -f custom --template '{timestamp:%Y-%m-%d}'
    Configuration error: Invalid format specifier '%Y-%m-%d' for object of type 'str'
    ```

    Use [`standard`](standard.md)'s `timestamp_format` option if you need a
    strftime pattern.
- **Attribute and index access work, which is a footgun.**
  `{message.upper}` renders `<built-in method upper of str object at 0x…>` and
  `{message[0]}` renders `S`. Both are `str.format` behaviour, not features, and
  the first embeds a memory address that changes every run — instant
  non-determinism in an otherwise reproducible file.
- **No escaping.** You are responsible for quoting. Hand-rolled JSON, CSV or
  logfmt from `custom` will break on the first message containing your delimiter.
- **No header row** and no per-line conditionals.
