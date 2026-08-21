<!--
Keep this short. The verification section is the part reviewers read first.
-->

## What this changes

<!-- One or two sentences. Link the issue: Fixes #42 -->

## Why

<!-- What was wrong, or what became possible. -->

## How you verified it

<!--
Paste the commands you ran and their output. "Tests pass" is not verification;
`python -m pytest -q` with its summary line is.
-->

```console

```

## Checklist

- [ ] `python -m pytest` passes
- [ ] `black --check`, `isort --check-only`, `flake8`, `mypy` and `bandit` pass
      (see [CONTRIBUTING.md](../CONTRIBUTING.md))
- [ ] Tests cover the new behaviour, including a determinism check if this
      touches timestamps, seeding, or worker counts
- [ ] `CHANGELOG.md` updated under `## [Unreleased]`
- [ ] Documentation updated in this PR, and **every example is one I actually ran**
- [ ] Generated content regenerated if affected
      (`python scripts/gen_docs_samples.py`, `mkdocs build --strict`)

## Breaking changes

<!--
Delete this section if there are none. Otherwise: what breaks, and what does the
error message tell the user to write instead? Every removed config key in 1.1.0
names its replacement; new removals must do the same.
-->
