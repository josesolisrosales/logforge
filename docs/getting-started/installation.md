# Installation

## Requirements

LogForge requires **Python 3.12 or newer**. That floor is a hard requirement, not
a preference: the codebase uses PEP 701 nested-same-quote f-strings and builtin
generic annotations inside Pydantic fields, both of which are syntax errors or
runtime errors on 3.11.

Tested on 3.12, 3.13 and 3.14.

## From PyPI

```bash
pip install logforge
```

That pulls in the runtime dependencies: `click`, `pydantic`, `rich`, `faker`,
`orjson`, `numpy`, `psutil`, and `pyyaml`.

Verify it:

```bash
logforge --version
```

## Extras

| Extra | Installs | For |
|---|---|---|
| `dev` | pytest, coverage, black, isort, flake8, mypy, bandit, pre-commit | contributing |
| `docs` | mkdocs, mkdocs-material, mkdocs-click | building this site |
| `performance` | psutil, memory-profiler | memory profiling of your own runs |

```bash
pip install "logforge[docs]"
```

## From source

```bash
git clone https://github.com/josesolisrosales/logforge.git
cd logforge
pip install -e ".[dev,docs]"
python -m pytest
```

See [Contributing](../contributing.md) for the quality gates.

## Isolated install

LogForge is a command-line tool, so [pipx](https://pipx.pypa.io/) is a good fit
when you do not want it in a project environment:

```bash
pipx install logforge
```

## Shell completion

LogForge ships completion scripts for bash, zsh and fish. See
[Shell completion](../guides/completion.md).

## Type information

The source is fully annotated and checked with `mypy`, but the distribution does
not yet carry a `py.typed` marker, so type checkers treat `logforge` as untyped
when you import it. Add `logforge` to your checker's ignore list until that
marker ships.
