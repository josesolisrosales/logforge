"""A2 - output is a pure function of ``(seed, global_index)``.

The contract: with a pinned window and a seed, the bytes do not depend on how
the work was chunked. ``--batch-size 7`` and ``--batch-size 4999`` are in the
matrix on purpose - neither divides 5000, which is exactly what catches a
``seed + start_idx`` derivation.
"""

import os
import platform
import subprocess
import sys
import time

import pytest

from logforge.core.config import LogConfig
from logforge.core.generator import LogGenerator
from tests.conftest import END, SEED, START, digest, lines_of

COUNT = 5000
FMT = "apache_common"


def _cli_args(target, **kwargs):
    args = [
        "generate",
        "-c",
        str(kwargs.pop("count", COUNT)),
        "-f",
        kwargs.pop("fmt", FMT),
        "--seed",
        str(kwargs.pop("seed", SEED)),
        "--start-time",
        START,
        "--end-time",
        END,
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
    ]
    for flag, value in kwargs.items():
        args += [f"--{flag.replace('_', '-')}", str(value)]
    return args


def _run(run_cli, target, **kwargs):
    run_cli(*_cli_args(target, **kwargs))
    return digest(target)


def test_d1_run_to_run_is_byte_identical(tmp_path, run_cli):
    first = _run(run_cli, tmp_path / "a.txt")
    second = _run(run_cli, tmp_path / "b.txt")
    assert first == second


@pytest.mark.slow
def test_d1_run_to_run_across_separate_processes(tmp_path):
    digests = []
    for index in range(2):
        target = tmp_path / f"proc{index}.txt"
        proc = subprocess.run(
            [sys.executable, "-m", "logforge.cli", *_cli_args(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONHASHSEED": str(index)},
        )
        assert proc.returncode == 0, proc.stderr
        digests.append(digest(target))
    assert digests[0] == digests[1]


@pytest.mark.parametrize("batch_size", [1, 7, 500, 4999, 5000, 100000])
def test_d2_batch_size_independence(tmp_path, run_cli, batch_size):
    baseline = _run(run_cli, tmp_path / "baseline.txt", batch_size=500)
    variant = _run(run_cli, tmp_path / f"bs{batch_size}.txt", batch_size=batch_size)
    assert variant == baseline


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_d3_worker_independence(tmp_path, run_cli, workers):
    baseline = _run(run_cli, tmp_path / "baseline.txt", batch_size=500)
    variant = _run(run_cli, tmp_path / f"w{workers}.txt", workers=workers)
    assert variant == baseline


@pytest.mark.slow
@pytest.mark.parametrize("workers", [2, 3])
def test_d3_the_parallel_path_itself_is_byte_identical(tmp_path, workers):
    """``generate_parallel`` is below ``PARALLEL_THRESHOLD`` in every CLI test.

    Calling it directly is the only way to prove the worker payload pins the
    resolved window (C3) instead of letting each process re-resolve ``now``,
    and that ``(seed, global_index)`` survives the process boundary (A2).
    """

    def _config(path, batch_size):
        return LogConfig(
            total_logs=600,
            seed=SEED,
            time={"start_time": START, "end_time": END},
            output={"format": FMT, "file_path": path},
            performance={"batch_size": batch_size, "workers": workers},
        )

    sequential = tmp_path / "sequential.txt"
    LogGenerator(_config(sequential, 600)).generate_sequential()

    for batch_size in (100, 250):
        target = tmp_path / f"parallel-{batch_size}.txt"
        LogGenerator(_config(target, batch_size)).generate_parallel()
        assert digest(target) == digest(sequential), batch_size
        assert len(lines_of(target)) == 600


def test_d4_seed_sensitivity(tmp_path, run_cli):
    a = tmp_path / "seed-a.txt"
    b = tmp_path / "seed-b.txt"
    assert _run(run_cli, a, seed=SEED) != _run(run_cli, b, seed=SEED + 1)

    left, right = lines_of(a), lines_of(b)
    assert len(left) == len(right)
    differing = sum(1 for x, y in zip(left, right) if x != y)
    assert differing >= 0.95 * len(left)


@pytest.mark.parametrize("fmt", ["standard", "json", "syslog", "logfmt", "cef"])
def test_d2_batch_size_independence_per_format(tmp_path, run_cli, fmt):
    baseline = _run(run_cli, tmp_path / "base.txt", fmt=fmt, count=500, batch_size=500)
    variant = _run(run_cli, tmp_path / "var.txt", fmt=fmt, count=500, batch_size=7)
    assert variant == baseline


def test_d6_anomaly_and_sidecar_determinism(tmp_path, run_cli):
    digests = []
    for index, batch_size in enumerate([7, 500, 5000]):
        out = tmp_path / f"anom{index}.txt"
        labels = tmp_path / f"labels{index}.jsonl"
        run_cli(
            *_cli_args(out, count=2000, batch_size=batch_size),
            "--anomalies",
            "--anomaly-rate",
            "0.2",
            "--labels-out",
            str(labels),
        )
        digests.append((digest(out), digest(labels)))
    assert len(set(digests)) == 1


@pytest.mark.skipif(platform.system() == "Windows", reason="time.tzset is POSIX-only")
@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata", "America/Los_Angeles"])
def test_d7_local_timezone_independence(tmp_path, run_cli, zone):
    """A9/CR-2: a pinned window must not depend on the machine's local zone."""
    previous = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "UTC"
        time.tzset()
        baseline = _run(run_cli, tmp_path / "utc.txt", count=500)

        os.environ["TZ"] = zone
        time.tzset()
        variant = _run(run_cli, tmp_path / "zone.txt", count=500)
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()

    assert variant == baseline


def test_d8_unpinned_window_is_not_silent(tmp_path, run_cli):
    """Finding #3: a seed without a pinned window must say so out loud."""
    result = run_cli(
        "generate",
        "-c",
        "10",
        "--seed",
        str(SEED),
        "-o",
        str(tmp_path / "unpinned.txt"),
        "--force",
        "--no-progress",
        "-q",
    )
    assert "determinism" in result.output.lower() or "differ" in result.output.lower()
    assert "--start-time" in result.output
