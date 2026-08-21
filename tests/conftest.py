"""Shared fixtures and helpers.

The autouse ``_stdout_must_survive`` guard is the permanent, suite-wide form of
the A1 regression: any test (or product code path) that closes ``sys.stdout``
fails immediately instead of poisoning every later test in the session.
"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from logforge.cli import cli
from logforge.core.generator import LogGenerator

# The canonical pinned window used by every determinism / conformance test.
SEED = 20260820
START = "2026-01-01T00:00:00+00:00"
END = "2026-01-01T01:00:00+00:00"

PINNED_WINDOW = ["--start-time", START, "--end-time", END]

ALL_FORMATS = [
    "standard",
    "json",
    "apache_common",
    "apache_combined",
    "nginx",
    "syslog",
    "csv",
    "logfmt",
    "gelf",
    "cef",
    "custom",
]


@pytest.fixture(autouse=True)
def _stdout_must_survive():
    yield
    assert not sys.stdout.closed, "test closed sys.stdout"
    assert not sys.stderr.closed, "test closed sys.stderr"


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def captured_configs(monkeypatch):
    """Record every ``LogConfig`` the CLI builds, without faking the generator.

    The pre-1.1 CLI tests replaced ``logforge.cli.LogGenerator`` with a bare
    ``Mock``, so they asserted on wiring while the generate path itself was
    never executed (and broke the moment the reporting code formatted a real
    number). This spy keeps the real generator in the loop.
    """
    import logforge.cli as cli_module

    # Subclass the real class from its own module (`logforge.cli` only re-imports
    # it, so reading it off there is not an export), then patch the name the CLI
    # actually looks up.
    assert cli_module.__dict__["LogGenerator"] is LogGenerator
    seen = []

    class SpyLogGenerator(LogGenerator):
        def __init__(self, config, *args, **kwargs):
            seen.append(config)
            super().__init__(config, *args, **kwargs)

    monkeypatch.setattr(cli_module, "LogGenerator", SpyLogGenerator)
    return seen


@pytest.fixture
def run_cli(runner):
    """Invoke ``logforge`` in-process and return click's Result."""

    def _run(*args, expect_success=True):
        result = runner.invoke(cli, [str(a) for a in args])
        if expect_success and result.exit_code != 0:
            raise AssertionError(
                f"logforge {' '.join(str(a) for a in args)} exited "
                f"{result.exit_code}\n{result.output}\n{result.exception!r}"
            )
        return result

    return _run


@pytest.fixture
def run_cli_subprocess():
    """Invoke the packaged console script in a fresh interpreter."""

    def _run(*args, env=None, check=True):
        full_env = {**os.environ, **(env or {})}
        proc = subprocess.run(
            [sys.executable, "-m", "logforge.cli", *[str(a) for a in args]],
            capture_output=True,
            text=True,
            # Explicit, not locale-derived: the runner's cp1252 default mangles
            # (and for some byte values rejects) UTF-8 log output on Windows.
            encoding="utf-8",
            env=full_env,
        )
        if check and proc.returncode != 0:
            raise AssertionError(
                f"subprocess exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
            )
        return proc

    return _run


def read_bytes(path):
    """Bytes of a file, transparently decompressing by suffix."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".gz":
        import gzip

        with gzip.open(path, "rb") as handle:
            return handle.read()
    if suffix == ".bz2":
        import bz2

        with bz2.open(path, "rb") as handle:
            return handle.read()
    if suffix in {".xz", ".lzma"}:
        import lzma

        with lzma.open(path, "rb") as handle:
            return handle.read()
    return path.read_bytes()


def digest(path):
    """sha256 of the decompressed bytes of ``path``."""
    return hashlib.sha256(read_bytes(path)).hexdigest()


def lines_of(path):
    """Decompressed text lines of ``path``, trailing newline removed."""
    text = read_bytes(path).decode("utf-8")
    return text.splitlines()


def generate_lines(tmp_path, fmt, count=200, extra=(), name=None):
    """Run ``logforge generate`` into a file and return its lines.

    Used by the conformance and anomaly-effect suites; keeps the pinned window
    and seed in exactly one place.
    """
    target = tmp_path / (name or f"{fmt}.txt")
    args = [
        "generate",
        "-c",
        str(count),
        "-f",
        fmt,
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
        *[str(a) for a in extra],
    ]
    result = CliRunner().invoke(cli, args)
    if result.exit_code != 0:
        raise AssertionError(
            f"logforge {' '.join(args)} exited {result.exit_code}\n"
            f"{result.output}\n{result.exception!r}"
        )
    return lines_of(target)
