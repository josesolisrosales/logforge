"""The shipped examples have to run. That was A1's whole point.

Before A1, ``LogGenerator`` closed ``sys.stdout``, and both shipped examples hung
the moment a second run tried to write to a closed handle -- so the files a new
user is pointed at first were the files most certain to fail. Nothing in the
suite noticed, because nothing in the suite ran them.

These are end-to-end subprocess runs of the real ``examples/`` scripts against
the real CLI. They are slow and they write into the gitignored
``examples/output/`` directory, exactly like a user's run would.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
OUTPUT = EXAMPLES / "output"


def _run(*argv, env=None):
    """Run an example to completion, failing loudly with its own output."""
    proc = subprocess.run(
        [str(a) for a in argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=EXAMPLES.parent,
        env={**os.environ, **(env or {})},
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"{argv[-1]} exited {proc.returncode}\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
        )
    return proc


def _nonempty(*names):
    for name in names:
        path = OUTPUT / name
        assert path.is_file(), f"{name} was never written"
        assert path.stat().st_size > 0, f"{name} is empty"


@pytest.mark.smoke
@pytest.mark.slow
def test_basic_usage_example_runs_to_completion():
    proc = _run(sys.executable, EXAMPLES / "basic_usage.py")

    assert "All examples completed!" in proc.stdout
    # The first section writes to stdout with no file_path (A1): if the handle
    # were closed, every later section would have died instead.
    assert "=== Stdout Example ===" in proc.stdout
    assert "=== Syslog Example ===" in proc.stdout
    # A10: the measured rate is measured.
    assert "Rate: 0 logs/second" not in proc.stdout

    _nonempty(
        "app.json",
        "access.log",
        "custom_levels.json",
        "high_performance.json.gz",
        "logs.csv",
        "system.log",
    )


@pytest.mark.smoke
@pytest.mark.slow
def test_advanced_features_example_runs_to_completion():
    proc = _run(sys.executable, EXAMPLES / "advanced_features.py")

    assert "All advanced examples completed!" in proc.stdout
    # A5: the example asserts its own default, and we assert its answer.
    assert "'anomaly' key present in output: False" in proc.stdout

    _nonempty("advanced.json.gz", "custom_format.log", "time_series.json")
    # A12 rotation: the example clears stale parts first, so these are this run's.
    _nonempty("rotated.log", "rotated.log.1", "rotated.log.2", "rotated.log.3")
    assert "keep=3" in proc.stdout


@pytest.mark.smoke
@pytest.mark.slow
@pytest.mark.requires_bash
@pytest.mark.skipif(
    os.name != "posix" or shutil.which("bash") is None,
    reason="needs a POSIX shell; Git-bash on Windows hands native Python "
    "MSYS-style paths it cannot open",
)
def test_cli_examples_shell_script_runs_to_completion(tmp_path):
    """All 25 CLI examples, under ``set -euo pipefail``.

    ``LOGFORGE`` is pointed at a wrapper around ``python -m logforge.cli`` so the
    run uses this interpreter's package rather than whatever ``logforge`` happens
    to be first on ``PATH``.
    """
    wrapper = tmp_path / "logforge"
    wrapper.write_text(
        f'#!/usr/bin/env bash\nexec "{sys.executable}" -m logforge.cli "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)

    proc = _run(
        "bash",
        EXAMPLES / "cli_examples.sh",
        env={"LOGFORGE": str(wrapper)},
    )

    # Example 11 diffs two same-seed runs itself; this is A2 asserted end to end.
    assert "identical output for the same seed and window" in proc.stdout
    assert "25. Summarize what was generated" in proc.stdout

    _nonempty(
        "basic.log",
        "json_logs.json",
        "access.log",
        "anomalous.json",
        "anomalous.labels.jsonl",
        "resolved_config.json",
    )
    assert (OUTPUT / "rotated.log.1").is_file(), "rotation example did not rotate"
