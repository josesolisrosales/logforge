<!-- perf:begin -->
<!-- Canonical source: docs/_includes/perf.md. Regenerate the numbers with
     scripts/measure_performance.sh, then run scripts/gen_docs_samples.py to
     copy this block into README.md. Do not hand-edit the copy in README.md. -->
Every number below came from one run of the command shown, on one machine.

| | |
|---|---|
| Measured | 2026-08-20 |
| LogForge | 1.1.0 pre-release (working tree) |
| Machine | Apple M4 Max, 14 cores, 36 GiB RAM |
| OS | macOS 26.6.1 (build 25G76) |
| Python | 3.14.0 (CPython, Clang 20.1.4) |

```bash
logforge generate -c 1000000 -f standard --seed 1 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-02T00:00:00+00:00 \
  -o "$(python -c 'import os; print(os.devnull)')" \
  --workers 1 --batch-size 100000 --stats-json - --quiet --force
```

| Format | Count | `--seed` | Workers | Wall (s) | Lines/s | Peak RSS (MB) |
|---|---|---|---|---|---|---|
| `standard` | 1 000 000 | pinned | 1 | 21.2 | 47 215 | 173 |
| `standard` | 1 000 000 | none | 1 | 3.9 | 253 291 | 175 |
| `standard` | 1 000 000 | pinned | 8 (auto) | 5.7 | 176 723 | 208 |
| `standard` | 1 000 000 | none | 8 (auto) | 2.1 | 484 453 | 231 |
| `json` | 1 000 000 | pinned | 1 | 20.6 | 48 597 | 183 |
| `json` | 1 000 000 | none | 1 | 2.9 | 340 699 | 182 |
| `apache_combined` | 1 000 000 | pinned | 1 | 24.6 | 40 710 | 229 |
| `apache_combined` | 1 000 000 | none | 1 | 6.7 | 149 013 | 228 |

Two things dominate, and neither is the formatter:

**Reproducibility costs about 5x.** A pinned `--seed` re-seeds the RNG once per
record so output depends only on `(seed, index)` and not on batching or worker
count. That is what makes byte-identical runs possible, and it is why the seeded
rows are slower. Drop `--seed` when you only need volume.

**Parallel mode is a real win rather than a rounding error.** Workers default to
`min(cpu_count, 8)` and engage automatically above 100 000 logs; `--workers 1`
opts out. Seeded, 8 workers finished 3.7x faster in wall-clock time; unseeded,
1.9x.

**Peak memory grows with the record count, not with `--batch-size`.** Measured on
`standard`, unseeded, one worker: 175 MB at 1 000 000 records, 244 MB at 2 M,
450 MB at 5 M, 793 MB at 10 M — roughly 60 MB per million. Dropping
`--batch-size` from 100 000 to the default 10 000 changed the 10 M figure by 4 %
(793 MB → 758 MB), so batching is not what holds the memory: the generator
materializes one timestamp object per record up front. Budget for it before you
ask for 100 M lines in one process.

These numbers are one machine's. Run `logforge benchmark` on yours.
<!-- perf:end -->
