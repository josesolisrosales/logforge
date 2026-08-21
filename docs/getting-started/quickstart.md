# Quick start

Every command and every output block on this page was run against the version of
LogForge in this repository. If a command here does not work for you, that is a
bug — please [file it](https://github.com/josesolisrosales/logforge/issues).

## 1. Five lines to stdout

```bash
logforge generate -f json -c 5 --seed 42 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-01T00:05:00+00:00
```

```json
{"timestamp":"2026-03-01T00:00:03.287473+00:00","level":"DEBUG","message":"Debug message: fetch completed","component":"auth"}
{"timestamp":"2026-03-01T00:00:59.266541+00:00","level":"WARNING","message":"Slow query: 3887ms"}
{"timestamp":"2026-03-01T00:02:04.303175+00:00","level":"WARNING","message":"Slow query: 2456ms","session_id":"d56bdc0f-6d49-435b-a05e-981fda84d260","request_id":"e8112568-5912-487b-8c71-0307af991704"}
{"timestamp":"2026-03-01T00:03:02.368416+00:00","level":"INFO","message":"User rhill logged in"}
{"timestamp":"2026-03-01T00:03:55.130128+00:00","level":"CRITICAL","message":"System overload","request_id":"90874397-ec9e-400c-bef6-b8affed237ef"}
```

Run it twice: the bytes are identical, because both the seed **and** the window
are pinned. Drop `--start-time`/`--end-time` and the window is anchored to *now*,
so the timestamps move — LogForge prints a warning saying exactly that.

The progress bar and the statistics panel are written to **stderr**, never
stdout, so `logforge generate ... | jq .` and `... > out.jsonl` both work
unchanged.

## 2. A web-server access log

```bash
logforge generate -f apache_combined -c 3 --seed 7 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:05:00+00:00 --quiet
```

```text
172.26.244.173 - morganmanuel [01/Mar/2026:09:00:02 +0000] "GET /main/list HTTP/1.1" 200 1000 "https://taylor-brown.com/category/category/categorieshomepage.html" "Mozilla/5.0 (Windows NT 5.0) AppleWebKit/535.0 (KHTML, like Gecko) Chrome/60.0.819.0 Safari/535.0"
10.15.101.205 - kathleen89 [01/Mar/2026:09:01:47 +0000] "POST /posts HTTP/1.1" 200 25000 "https://www.cannon.com/listregister.php" "Opera/9.27.(Windows NT 6.1; li-BE) Presto/2.9.185 Version/11.00"
192.168.10.134 - jennifer86 [01/Mar/2026:09:03:25 +0000] "GET /search/app/search HTTP/1.1" 404 4096 "https://www.rogers.net/tag/wp-contentauthor.html" "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_2; rv:1.9.4.20) Gecko/3347-08-28 02:19:15.988747 Firefox/3.8"
```

Note the `+0000`: the offset is real, and there is no stray space before the
closing bracket. These lines pass `COMBINEDAPACHELOG` grok and GoAccess.

## 3. Write to a file

```bash
logforge generate -f nginx -c 10000 --seed 7 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-08T00:00:00+00:00 \
  -o access.log --quiet
```

```console
$ wc -l access.log
   10000 access.log
```

Run that a second time and it fails rather than silently destroying the file:

```text
Output error: Output file 'access.log' already exists. Pass --force to overwrite
it, --append to append to it, or set output.if_exists.
```

`--force` replaces the file; `--append` adds to it (and suppresses a second
header row for header-bearing formats like `csv`):

```console
$ logforge generate -f nginx -c 5 --seed 8 \
    --start-time 2026-03-08T00:00:00+00:00 \
    --end-time   2026-03-09T00:00:00+00:00 -o access.log --append --quiet
$ wc -l access.log
   10005 access.log
```

## 4. Preview a format before committing to it

`preview` is `generate` without the file plumbing — useful for eyeballing a
format or a `format_options` change.

```bash
logforge preview -f custom -c 2 --seed 7 \
  --start-time 2026-03-01T09:00:00+00:00 \
  --end-time   2026-03-01T09:05:00+00:00 \
  --template '{timestamp} {level} {message}'
```

```text
2026-03-01T09:00:03.752864+00:00 DEBUG Debug message: fetch completed
2026-03-01T09:02:41.916414+00:00 WARNING Slow query: 3394ms
```

`logforge list-formats` prints the whole catalog with one sample line each.

## 5. Control the rate instead of the window length

```bash
logforge generate -c 5 --rate 2/s --seed 7 \
  --start-time 2026-03-01T09:00:00+00:00 --quiet
```

```text
2026-03-01 09:00:00 - DEBUG - Debug message: fetch completed
2026-03-01 09:00:00 - WARNING - Slow query: 3394ms
2026-03-01 09:00:01 - WARNING - Slow query: 3247ms
2026-03-01 09:00:01 - DEBUG - Debugging auth
2026-03-01 09:00:01 - INFO - Processing 262 items
```

Any two of `count`, `duration` and `rate` determine the third. See
[Time, count and rate](../configuration/time.md).

## 6. Check what a run will do, before it does it

```bash
logforge generate -c 500 -f json --duration 2h --dry-run
```

```text
Time: 500 logs (given) over 2h (given) at 0.0694444 logs/s (derived) from
      2026-08-20T19:15:52.238810+00:00 to 2026-08-20T21:15:52.238810+00:00 [UTC, even, jitter 10%]
                        Resolved configuration (dry run)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Setting                   ┃ Value                                  ┃ Origin  ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ total_logs                │ 500                                    │ cli     │
│ time.duration             │ 2h                                     │ cli     │
│ time.timezone             │ UTC                                    │ default │
│ output.format             │ json                                   │ cli     │
│ output.if_exists          │ error                                  │ default │
│ output.annotate_anomalies │ false                                  │ default │
└───────────────────────────┴────────────────────────────────────────┴─────────┘
```

(Abridged — the real table lists every field.) The **Origin** column tells you
whether a value came from a default, a config file, or a flag you typed. Use
`--print-config` for the same information as machine-readable JSON.

## 7. A labelled anomaly corpus

```bash
logforge generate -f json -c 20 --seed 42 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-01T01:00:00+00:00 \
  --anomalies --anomaly-rate 0.3 \
  -o corpus.jsonl --labels-out labels.jsonl --quiet
```

`corpus.jsonl` starts like this — note that nothing in the text says
"anomaly":

```json
{"timestamp":"2026-03-01T00:00:09.862418+00:00","level":"ERROR","message":"Memory usage 96.65% of 512MB exceeds the 80.0% threshold","component":"auth"}
{"timestamp":"2026-03-01T00:02:57.799624+00:00","level":"ERROR","message":"Memory usage 96.57% of 512MB exceeds the 80.0% threshold"}
{"timestamp":"2026-03-01T00:06:12.909525+00:00","level":"ERROR","message":"Slow query on table events: AGGREGATE took 57328.731ms and examined 19112094 rows","session_id":"d56bdc0f-6d49-435b-a05e-981fda84d260","request_id":"e8112568-5912-487b-8c71-0307af991704","response_time":57328.731}
```

`labels.jsonl` holds the ground truth, keyed by 1-based line number:

```json
{"line": 1, "timestamp": "2026-03-01T00:00:09.862418+00:00", "type": "memory_spike", "severity": 0.8764168074351746, "correlation_id": "corr_0001"}
{"line": 2, "timestamp": "2026-03-01T00:02:57.799624+00:00", "type": "memory_spike", "severity": 0.872162848527622, "correlation_id": null}
{"line": 3, "timestamp": "2026-03-01T00:06:12.909525+00:00", "type": "slow_query", "severity": 0.9551047218041846, "correlation_id": "corr_0002"}
{"line": 4, "timestamp": "2026-03-01T00:09:07.105249+00:00", "type": "high_latency", "severity": 0.34604601156797327, "correlation_id": null}
{"line": 9, "timestamp": "2026-03-01T00:23:46.612091+00:00", "type": "cpu_spike", "severity": 0.15530307848805325, "correlation_id": null}
```

Lines 5-8 have no entry: they are normal records. This is the shape every
downstream ML step wants — go on to the
[ML dataset cookbook](../anomalies/ml-cookbook.md).

## 8. From Python

```python
from logforge import LogConfig, LogGenerator

config = LogConfig(
    total_logs=1000,
    seed=42,
    time={
        "start_time": "2026-03-01T00:00:00+00:00",
        "end_time": "2026-03-01T01:00:00+00:00",
    },
    output={"format": "json", "file_path": "app.jsonl", "if_exists": "overwrite"},
)

generator = LogGenerator(config)
generator.generate()

stats = generator.get_performance_stats()
print(f"{stats['total_logs_generated']} logs in {stats['duration_seconds']:.2f}s")
```

```text
1000 logs in 0.02s
```

More in the [Python API reference](../reference/python-api.md).

## Next

- [Core concepts](concepts.md) — records, levels, formats, and what a "field" is.
- [Determinism](determinism.md) — the exact reproducibility contract.
- [Config files](../configuration/files.md) — stop typing twelve flags.
