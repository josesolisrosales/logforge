# Message templates

`message_templates` maps a log level to a list of `str.format` templates. One is
chosen per record and rendered with generated values.

## Defaults

```yaml
message_templates:
  DEBUG:    ['Debug message: {operation} completed', 'Debugging {component}']
  INFO:     ['User {user_id} logged in', 'Processing {item_count} items']
  WARNING:  ['High memory usage: {memory_percent}%', 'Slow query: {query_time}ms']
  ERROR:    ['Failed to process {item_id}', 'Connection timeout to {host}']
  CRITICAL: ['System overload', 'Database connection failed']
```

Ten templates total. That is deliberately small — the variety in LogForge output
comes from the placeholders, not from a large corpus of sentences.

## Your own

Either in the config file, or as a JSON file:

```json
{
  "INFO": ["{user_id} hit {endpoint} in {response_time}ms", "cache miss for {cache_key}"],
  "*": ["[{component}] {operation} failed: {error_message}"]
}
```

```console
$ logforge generate -c 8 --seed 11 --start-time 2026-03-01T00:00:00+00:00 \
    --duration 1m --message-templates mt.json -q
2026-03-01 00:00:00 - DEBUG - [worker] flush failed: Connection refused
2026-03-01 00:00:07 - DEBUG - [db] flush failed: Permission denied
2026-03-01 00:00:15 - DEBUG - [api] update failed: Permission denied
2026-03-01 00:00:21 - DEBUG - [cache] sync failed: Resource not found
2026-03-01 00:00:29 - INFO - cache miss for key_3402
2026-03-01 00:00:38 - DEBUG - [api] flush failed: Resource not found
2026-03-01 00:00:44 - INFO - bcollins hit /api/orders in 818ms
2026-03-01 00:00:51 - INFO - langalexander hit /api/auth in 68ms
```

`--message-templates` **replaces** the defaults wholesale — it is not a merge. The
`INFO` records above use the two `INFO` templates; everything else falls through to
`*`.

## The `*` fallback

`'*'` is used for any level with no list of its own (or an empty one). Without it,
every level in `level_distribution.levels` must have templates, and the config is
rejected if one does not:

```console
$ logforge validate-config templates.json
Configuration error:
  <config>: message_templates is missing entries for level(s): TRACE. Add a
list for each, or add a "*" fallback list.
```

That check is new in 1.1.0, and it is the reason a custom level vocabulary now
works at all: in 1.0.0 an unknown level silently produced empty messages.

The shortest usable config with a custom vocabulary:

```yaml
level_distribution:
  TRACE: 1
  AUDIT: 1
message_templates:
  '*': ['something happened']
```

## Placeholders

Every placeholder draws from the same seeded RNG as the rest of the record, so
templates do not break determinism.

| Category | Placeholders |
|---|---|
| identity | `user_id`, `username` |
| timing | `query_time` (10-5000), `response_time` (5-2000) |
| resources | `memory_usage` (100-2000), `memory_percent` (50-95), `disk_usage` (80-99) |
| counts | `item_count` (1-1000), `batch_size` (10-500) |
| network | `host`, `port` (80/443/8080/3000/5432/3306), `ip_address` |
| endpoints | `api_endpoint` (`/api/v1/…`), `endpoint` (`/api/…`) |
| files | `filename`, `config_file` |
| identifiers | `item_id` (`item_1234`), `cache_key` (`key_1234`) |
| system | `component` (auth/db/cache/api/worker/scheduler), `operation` (fetch/insert/update/delete/sync/flush), `service_name` |
| errors | `error_message`, `error_details`, `query_error` |

Numeric ranges are the literal `randint` bounds, inclusive.

`error_message` draws from: `Connection refused`, `Timeout`,
`Invalid credentials`, `Permission denied`, `Resource not found`.

### Unknown placeholders render as themselves

```console
$ logforge generate -c 3 --seed 11 --start-time 2026-03-01T00:00:00+00:00 \
    --duration 1m --message-templates mt2.json -q
2026-03-01 00:00:00 - DEBUG - {level} {nope} ystout
2026-03-01 00:00:19 - DEBUG - {level} {nope} anthonylopez
2026-03-01 00:00:40 - DEBUG - {level} {nope} aprilharris
```

A placeholder with no provider is emitted literally rather than raising, so a typo
degrades one field instead of killing a 10-million-line run. Note in particular
that **`{level}` is not a placeholder** — the record's own fields are not available
here. Grep your output for `{` before trusting a dataset.

This differs from [`-f custom`](../formats/custom.md), whose template renders
against the *record* and marks unknown keys `<missing:key>`. Two different template
systems, deliberately: one builds the message, the other builds the line.

| | `message_templates` | `-f custom` `template` |
|---|---|---|
| renders against | generated placeholder values | the finished record |
| unknown key | `{key}` verbatim | `<missing:key>` |
| chooses per | level | never — one template for all records |
| affects | the `message` field only | the entire line |

You can use both at once: `message_templates` shapes `{message}`, and the
`custom` template decides where `{message}` goes.

## Placeholder values are re-drawn per record

Two records rendering the same template get different values, and one record
rendering `{host} … {host}` gets the **same** value twice — the map memoises within
a single render.

## Known limitations

- **No conditionals, loops, or filters.** `str.format` only. No Jinja.
- **No per-format templates.** The same `message_templates` applies to every
  format; for web formats the message is generated and then discarded by the
  formatter (see [`apache_common`](../formats/apache-common.md)).
- **Anomaly messages ignore your templates.** Anomaly handlers write their own
  messages (`Service cache unavailable: 19.2% of requests failing, down for 691s`)
  because the message *is* the anomaly's signal. Your templates apply to the
  normal records only.
- **No weights within a level.** Templates in a list are chosen uniformly. To make
  one three times as likely, list it three times.
- **The default corpus is small**, so a large dataset repeats. Add templates if
  message uniqueness matters to what you are testing.
