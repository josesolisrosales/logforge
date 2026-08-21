# Determinism

This page is the contract. If LogForge violates any statement on it, that is a
bug worth reporting.

## The contract

**Identical bytes require two things pinned: a `--seed` and the time window.**

```bash
logforge generate -f json -c 5000 --seed 7 \
  --start-time 2026-03-01T00:00:00+00:00 \
  --end-time   2026-03-01T01:00:00+00:00
```

Given those, output is byte-identical:

| Varying this… | changes the bytes? |
|---|---|
| running the command again | no |
| `--batch-size 500` vs `--batch-size 5000` | no |
| `--workers 1` vs `--workers 4` | no |
| `TZ=UTC` vs `TZ=America/New_York` in the environment | no |
| the machine, given the same LogForge and Python version | no |
| the **LogForge version** | **yes — see below** |

Verified:

```console
$ for bs in 500 5000; do
    logforge generate -c 5000 -f json --seed 7 \
      --start-time 2026-03-01T00:00:00+00:00 \
      --end-time 2026-03-01T01:00:00+00:00 --batch-size $bs -q | shasum -a 256
  done
fcb962fa964cf7552271e5498372f4e4365ce6e461fda39623aa0a6c679f044f  -
fcb962fa964cf7552271e5498372f4e4365ce6e461fda39623aa0a6c679f044f  -

$ for w in 1 4; do ... --workers $w -o w$w.txt -q; shasum -a 256 w$w.txt; done
fcb962fa964cf7552271e5498372f4e4365ce6e461fda39623aa0a6c679f044f  w1.txt
fcb962fa964cf7552271e5498372f4e4365ce6e461fda39623aa0a6c679f044f  w4.txt

$ for tz in UTC America/New_York; do TZ=$tz logforge generate -c 200 --seed 7 \
      --start-time 2026-03-01T00:00:00+00:00 \
      --end-time 2026-03-01T01:00:00+00:00 -q | shasum -a 256; done
b8685045a6e76392f45fb3b256be0a84f43f372bc4ee53a5993ff33538b3aaa7  -
b8685045a6e76392f45fb3b256be0a84f43f372bc4ee53a5993ff33538b3aaa7  -
```

## Why batch size does not matter

Every random draw for record *i* is a pure function of `(seed, i)`, where *i* is
the record's **global** index. LogForge re-seeds its RNG and its Faker instance
from a well-mixed hash of that pair before generating each record.

1.0.0 seeded each batch with `seed + start_index`, which made record *i* depend on
where the batch boundary happened to fall — so `--batch-size 500` and
`--batch-size 5000` produced different files from the same seed, and so did any
change to the worker count. That is fixed.

The cost is real: re-seeding per record is slower than seeding once per batch.
See [Performance](../guides/performance.md).

## Why the time window must be pinned

Without `--start-time` or `--end-time`, the window ends at *now*. The seed then
controls the message content but not the timestamps, so the bytes differ on every
run. LogForge warns when you do this:

```text
warning: --seed is set but the time window is anchored to 'now'; output will
differ between runs. Pin --start-time or --end-time for byte-identical output.
```

Two anchoring styles both work:

```bash
--start-time 2026-03-01T00:00:00+00:00 --end-time 2026-03-08T00:00:00+00:00
--start-time 2026-03-01T00:00:00+00:00 --duration 7d
```

## Seeds are not comparable across LogForge versions

A given `--seed` is **not** a stable identifier across releases. Any change to
message templates, to the field-selection logic, to Faker's providers, or to the
anomaly draw order changes what seed 42 produces. 1.1.0 output differs from
1.0.0 output for every seed, deliberately.

If you need a corpus to survive an upgrade, **keep the corpus**, not the command
that made it. Check the generated file (or its checksum) into your fixtures, the
way you would with any other golden file.

Concretely, in a test suite:

```python
# Good: the artifact is the contract.
CORPUS = Path(__file__).parent / "fixtures" / "access.log"

# Fragile: this regenerates, and a LogForge upgrade will change it.
subprocess.run(["logforge", "generate", "--seed", "42", "-o", "access.log"])
```

## Anomalies are deterministic too

Anomaly selection draws from a stream derived from `(seed, index)` as well, so a
pinned seed reproduces the same anomalies at the same line numbers, and the
`--labels-out` sidecar is reproduced byte-for-byte with them. `anomaly_config.seed`
lets you vary the anomalies while holding the base corpus fixed.

## What is *not* covered

- **Wall-clock fields.** Nothing in a record reads the clock except the window
  resolution, which you pin. But the statistics panel (duration, logs/second)
  obviously varies.
- **Float formatting across Python versions.** LogForge relies on CPython's
  `repr` for floats, which has been stable since 3.1, but a different
  implementation could differ.
- **`--timezone local`.** By definition machine-dependent; that is why the
  default is `UTC`.
- **Dependency upgrades.** A new Faker release can change generated names and
  user agents. Pin your dependencies if you regenerate corpora in CI.

## Reproducibility checklist

Before you publish a dataset or a test fixture:

- [ ] `--seed` set explicitly.
- [ ] `--start-time` **and** (`--end-time` or `--duration`) set explicitly.
- [ ] `--timezone` set explicitly (or left at the `UTC` default), never `local`.
- [ ] LogForge version recorded (`logforge --version`).
- [ ] Python version and `pip freeze` recorded, or a lockfile committed.
- [ ] The checksum of the output recorded next to it.
- [ ] If anomalies are on: `--anomaly-rate` and `anomaly_config.seed` recorded,
      and the `--labels-out` sidecar stored alongside the corpus.
