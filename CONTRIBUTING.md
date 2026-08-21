# Contributing to LogForge

Thanks for wanting to help. This file is the short version of what CI will check,
so you can find out locally instead of in a pull request.

## Setup

LogForge requires **Python 3.12 or newer**.

```bash
git clone https://github.com/josesolisrosales/logforge
cd logforge
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Add `".[dev,docs]"` if you plan to touch the documentation site.

Check the install worked:

```bash
logforge --version
python -m pytest -q
```

## The checks CI runs

Run these before pushing. They are the exact commands from
`.github/workflows/code-quality.yml`, so if they pass locally they pass there:

```bash
black --check --diff src/logforge tests examples
isort --check-only --diff src/logforge tests examples
flake8 src/logforge tests examples
mypy src/logforge tests
bandit -c pyproject.toml -r src/logforge
```

`black` and `isort` will fix their own findings if you drop `--check`:

```bash
black src/logforge tests examples && isort src/logforge tests examples
```

Do not add per-line ignores to get past `flake8` or `mypy` without a comment
explaining why the tool is wrong. `mypy` runs in `strict` mode over `src/` and
`tests/`; if a change needs an `Any`, say so in a comment.

## Tests

```bash
python -m pytest                       # everything, with coverage
python -m pytest -m "not slow"         # the fast subset, while iterating
python -m pytest tests/test_config.py -k timezone
python -m coverage report --fail-under=85
```

CI enforces **85 % coverage** and runs the suite on Python 3.12, 3.13 and 3.14 on
Linux, plus 3.12 on macOS and Windows, plus one Linux job with
`TZ=Asia/Kolkata` — a half-hour offset, which is the cheapest way to catch a
naive-datetime bug.

Some markers you will meet:

| Marker | Meaning |
|---|---|
| `slow` | takes more than 5 seconds; still runs in CI |
| `golden` | compares output against a committed golden file |
| `conformance` | asserts output matches a canonical format grammar |
| `smoke` | runs a shipped example or the console script end to end |
| `requires_bash` | needs a POSIX shell; skipped on Windows |

If you change a formatter's output, a golden test will fail. That is the point —
inspect the diff and decide whether the change is intended before you regenerate
anything. A golden file updated without a `CHANGELOG.md` entry is a silent
breaking change; the `golden` marker in `pyproject.toml` names the regeneration
flag.

Anything touching timestamps, seeding or worker counts needs a determinism test:
the same config must produce byte-identical output across `--workers 1` and
`--workers 8`.

## Documentation

The site is MkDocs Material and builds in strict mode:

```bash
pip install -e ".[docs]"
mkdocs serve                 # http://127.0.0.1:8000, live reload
mkdocs build --strict        # what CI runs; warnings are errors
```

Two rules for `docs/`:

1. **Every example must be one you actually ran.** Sample output, timings, byte
   counts and error messages are pasted from real runs, not written from memory.
   If you cannot run it, do not claim it.
2. **Do not hand-edit generated blocks.** `docs/_samples/` and the performance
   block in `README.md` come from scripts:

    ```bash
    python scripts/gen_docs_samples.py            # regenerate samples + README block
    python scripts/gen_docs_samples.py --check     # CI mode: fail if stale
    scripts/measure_performance.sh                 # re-measure throughput
    ```

    Throughput numbers live in `docs/_includes/perf.md`, which is the single
    source for both the guide and the README. If you re-measure, replace the
    provenance rows (machine, OS, Python) too — a number without its hardware is
    not a measurement.

The CLI reference is generated from the Click command tree by `mkdocs-click`; do
not write it by hand.

## Commits and pull requests

- Imperative mood, present tense: `Fix rotation dropping labelled lines`, not
  `Fixed...` or `Fixes...`.
- One logical change per commit. Formatting-only churn goes in its own commit.
- Reference issues in the body (`Fixes #42`), not the subject line.
- Fill in the pull request template. The "how did you verify this" section is the
  part reviewers actually read.

New user-visible behaviour needs three things: a test, a `CHANGELOG.md` entry
under `## [Unreleased]`, and a documentation update in the same pull request.
Breaking changes need one more — the error message must name the replacement, the
way the removed 1.0.0 config keys do:

```console
$ logforge validate-config broken.yaml
Configuration error:
  performance: performance.memory_limit has been removed; it never had an
effect and a portable per-worker memory cap does not exist. Use
performance.batch_size to bound memory.
```

## Reporting bugs

Use the [bug report template](https://github.com/josesolisrosales/logforge/issues/new/choose)
and include:

- `logforge --version` and your Python version
- the full command or config file (`logforge generate --dry-run ...` output is
  ideal — it shows every resolved value and where it came from)
- what you expected and what you got, pasted rather than described

A reproducer with `--seed` and `--start-time` pinned turns a bug report into a
test case.

## Project conventions worth knowing

- **Config is a Pydantic v2 model with `extra="forbid"` and
  `validate_assignment=True`.** New fields go in the model with a description, not
  into a loose dict.
- **No global RNG.** `random.seed()` and `np.random.seed()` are banned; instance
  RNGs only, so parallel generation stays deterministic.
- **`bandit` skips B311** (`random` is deliberate here — synthesis, not
  security). Do not extend that skip list to cover new code.
- **Errors name the parameter and the fix.** "Invalid value" on its own is not an
  acceptable message.
- **Warnings go to stderr, output goes to stdout.** Nothing may contaminate a
  pipe.

## License

By contributing you agree that your contribution is licensed under the project's
[MIT license](https://github.com/josesolisrosales/logforge/blob/main/LICENSE).
