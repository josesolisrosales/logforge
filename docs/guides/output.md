# Output, compression and rotation

Where the bytes go, and what happens when something is already there.

## stdout or a file

No `-o` means stdout. That is the default because piping is the common case:

```bash
logforge generate -f json -c 1000 | jq -c 'select(.level == "ERROR")'
logforge generate -f apache_combined -c 100000 | goaccess --log-format=COMBINED -
```

`-o PATH` (or `output.file_path`) writes a file instead. Progress and statistics
go to **stderr**, so they never contaminate a pipe; `-q/--quiet` silences them,
`--no-progress` keeps the summary but drops the bar.

## Existing files are not overwritten

The default is `error`:

```console
$ logforge generate -c 5 -o app.log
Output error: Output file 'app.log' already exists. Pass --force to overwrite
it, --append to append to it, or set output.if_exists.
```

| Flag | `output.if_exists` | Behaviour |
|---|---|---|
| *(none)* | `error` | refuse, exit non-zero, write nothing |
| `--force` | `overwrite` | truncate and write |
| `--append` | `append` | append; no CSV header row is written |

`--force` and `--append` are mutually exclusive. In 1.0.0 there was no check at
all and output silently truncated whatever was there, which is a bad default for
a tool people point at a directory of fixtures.

Appending is header-aware: a `csv` run in append mode omits the header, on the
assumption the existing file has one. It does **not** offset anomaly label line
numbers — see [the warning in Out-of-band labels](../anomalies/labels.md#existing-files).

## Compression

`--compression gzip|bz2|lzma` compresses as it writes, at the exact path you gave:

```console
$ logforge generate -c 100 -o c.log --compression gzip -q --force
$ python -c "import gzip; print(gzip.open('c.log','rt').readline().strip())"
2026-08-19 22:04:43 - INFO - Processing 915 items
```

Note that LogForge does **not** append `.gz` for you — `-o c.log --compression
gzip` produces a gzip stream in a file called `c.log`. Name the file yourself:

```bash
logforge generate -c 1000000 -o app.log.gz --compression gzip
```

The reverse mistake is caught with a warning:

```console
$ logforge generate -c 5 -o w.log.gz -q --force
╭─────────────────────────── Configuration warnings ───────────────────────────╮
│ warning: output.file_path ends in '.gz' but output.compression is not set;    │
│ the file will be written uncompressed.                                       │
╰──────────────────────────────────────────────────────────────────────────────╯
```

Compression to stdout is rejected rather than silently ignored:

```console
$ logforge generate -c 5 --compression gzip -q
Configuration error:
  output: output.compression='gzip' requires output.file_path; compressed output
to stdout is not supported. Write to a file, or pipe: logforge generate ... |
gzip > out.log.gz
```

Pipe if that is what you want — `| gzip` is faster than `lzma` and does not tie
up the generator.

Measured on 50 000 `standard` lines (2 656 496 bytes uncompressed), same seed and
window, on this machine:

| Codec | Bytes | Ratio | Wall |
|---|---|---|---|
| *(none)* | 2 656 496 | 1.00 | 1.41 s |
| `gzip` | 269 930 | 0.102 | 1.42 s |
| `bz2` | 166 664 | 0.063 | 1.76 s |
| `lzma` | 181 776 | 0.068 | 3.34 s |

`gzip` is free (within noise of no compression) and 10x smaller. `bz2` beat
`lzma` on both size *and* time for this corpus — highly repetitive short lines
are bzip2's best case — so do not assume `lzma` is the strongest option. Measure
on your own format before choosing.

## Rotation

`--max-file-size` turns on rotation; `--rotation-count` says how many segments to
keep:

```console
$ logforge generate -f json -c 2000 --seed 3 --start-time 2026-03-01T00:00:00+00:00 \
    --duration 1h -o rot.jsonl --max-file-size 40KB --rotation-count 5 -q --force
$ ls
rot.jsonl  rot.jsonl.1  rot.jsonl.2  rot.jsonl.3  rot.jsonl.4  rot.jsonl.5
```

Logrotate semantics: the base file is the newest, `.1` is the most recently
rotated segment, `.5` the oldest kept. Verified by their first timestamps —
`rot.jsonl` starts at `00:59:27`, `.1` at `00:50:47`, `.5` at `00:16:49`.

Sizes accept a suffix: `1000`, `64KB`, `100MB`, `2GB`, `5M`, `10mb` — all
case-insensitive. **The units are decimal**: `--max-file-size 64KB` resolves to
`64,000`, not 65 536, as `--dry-run` will show you. An unknown unit is an error
(`output.max_file_size: could not interpret byte unit: X`).

The size is a threshold checked between writes, so a segment can exceed it by up
to one line; the segments above came out at 40 029-40 143 bytes for a 40 KB
limit.

!!! danger "Rotation discards data, including data your labels point at"
    `--rotation-count 5` with 2000 records kept 1439 lines. The
    [label sidecar](../anomalies/labels.md#rotation) still numbers lines in the
    full logical stream (55 to 1964 here), so labels for the discarded lines
    dangle. Do not rotate a file you intend to label, or raise
    `--rotation-count` until nothing is dropped.

Rotation is for testing *log rotation consumers* — a shipper that has to follow
renames, a tailer that must not double-read. If you just want a big file, do not
rotate it.

## Buffering

`output.buffer_size` (default 65536 bytes) is the write buffer. Larger trades
memory for fewer syscalls; the default is already past the point of diminishing
returns for local disks. There is no CLI flag — it lives in the config file,
deliberately, because tuning it is rare.

```yaml title="buffered.yaml"
output:
  file_path: app.log
  buffer_size: 262144
```

## Statistics

The end-of-run summary goes to stderr. `--stats-json PATH` writes it as JSON, and
`-` means stdout:

```console
$ logforge generate -c 1000 --seed 1 --start-time 2026-03-01T00:00:00+00:00 \
    --duration 1m -o s.log --force --stats-json - -q
{
  "total_logs_generated": 1000,
  "duration_seconds": 0.021161794662475586,
  "logs_per_second": 47254.97132685136,
  "peak_memory_usage_mb": 61.671875,
  "peak_cpu_usage_percent": 0.0,
  "bytes_written": 53176,
  "output_files": [
    "/tmp/lfat/s.log"
  ],
  "anomalies_injected": 0
}
```

`output_files` lists every file written, rotation segments included, which is the
reliable way for a script to find out what to clean up. `bytes_written` counts
compressed bytes when compression is on.

Careful with `--stats-json -` and a stdout log: both go to the same stream and
you will get JSON glued to your logs. Use a path, or write the log to a file.

## Reading it back

`analyze` samples the first N lines of any file, without reading the whole thing:

```console
$ logforge analyze burst.logfmt -n 10
                             Sample of burst.logfmt
┏━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Metric              ┃ Value                                                  ┃
┡━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ Lines read          │ 10                                                     │
│ Blank lines         │ 0                                                      │
│ Average line length │ 122.4                                                  │
│ Shortest / longest  │ 80 / 213                                               │
│ First line          │ timestamp=2026-03-01T00:00:00.080634+00:00 level=INFO  │
│                     │ message="Processing 405 items"                         │
└─────────────────────┴────────────────────────────────────────────────────────┘
```

It reports what it read and nothing more — `Lines read: 10` means ten lines, not
an extrapolation to the whole file. Use `-n` to sample more.

## Choosing

| Goal | Flags |
|---|---|
| pipe into a consumer | *(no `-o`)* plus `-q` |
| a file, refuse to clobber | `-o app.log` |
| a file, always fresh | `-o app.log --force` |
| add to an existing corpus | `-o app.log --append` |
| a compressed archive | `-o app.log.gz --compression gzip` |
| exercise a rotation-following shipper | `--max-file-size 10MB --rotation-count 10` |
| machine-readable run metadata | `--stats-json run.json` |
| a labelled dataset | `-o app.jsonl --labels-out labels.jsonl` |
