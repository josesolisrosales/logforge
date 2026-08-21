"""A10 - the numbers we print are measured, not invented.

The old report divided by a hardcoded 250,000 logs/s "target" and read a counter
the generator never incremented, so ``logs_per_second`` was 0 and "% of target"
was fiction. Every assertion here is either "this number is non-zero" or "this
number is not printed unless the user asked for it".
"""

import json
import os
import time
from unittest import mock

import pytest

from logforge.core.config import LogConfig
from logforge.core.generator import LogGenerator
from logforge.utils.performance import PerformanceMonitor, ProgressReporter
from tests.conftest import PINNED_WINDOW, SEED, lines_of

COUNT = 5000


def _stats_payload(run_cli, tmp_path, *extra):
    stats = tmp_path / "stats.json"
    target = tmp_path / "out.json"
    run_cli(
        "generate",
        "-c",
        str(COUNT),
        "-f",
        "json",
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
        "--stats-json",
        str(stats),
        *extra,
    )
    return json.loads(stats.read_text(encoding="utf-8")), target


# ---------------------------------------------------------------------------
# M1 / M5 - the stats payload
# ---------------------------------------------------------------------------

REQUIRED_KEYS = {
    "total_logs_generated",
    "duration_seconds",
    "logs_per_second",
    "peak_memory_usage_mb",
    "bytes_written",
    "output_files",
    "anomalies_injected",
}


def test_m1_m5_stats_json_reports_real_numbers(tmp_path, run_cli):
    payload, target = _stats_payload(run_cli, tmp_path)
    assert REQUIRED_KEYS <= set(payload), sorted(REQUIRED_KEYS - set(payload))

    assert payload["total_logs_generated"] == COUNT
    assert payload["duration_seconds"] > 0
    assert payload["logs_per_second"] > 0
    assert payload["peak_memory_usage_mb"] > 0
    assert payload["anomalies_injected"] == 0

    # bytes_written must match the file we actually produced.
    assert payload["bytes_written"] == target.stat().st_size
    assert payload["output_files"] == [str(target)]


def test_m1_stats_json_to_stdout(tmp_path, run_cli):
    target = tmp_path / "out.json"
    result = run_cli(
        "generate",
        "-c",
        "500",
        "-f",
        "json",
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
        "--stats-json",
        "-",
    )
    payload = json.loads(result.output[result.output.index("{") :])
    assert payload["total_logs_generated"] == 500
    assert payload["logs_per_second"] > 0


def test_m1_anomalies_injected_is_counted(tmp_path, run_cli):
    payload, _ = _stats_payload(
        run_cli, tmp_path, "--anomalies", "--anomaly-rate", "0.2"
    )
    assert 0 < payload["anomalies_injected"] < COUNT


def test_m1_stats_survive_compression_and_rotation(tmp_path, run_cli):
    stats = tmp_path / "stats.json"
    target = tmp_path / "rot.json"
    run_cli(
        "generate",
        "-c",
        str(COUNT),
        "-f",
        "json",
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
        "--max-file-size",
        "200KB",
        "--stats-json",
        str(stats),
    )
    payload = json.loads(stats.read_text(encoding="utf-8"))
    assert payload["total_logs_generated"] == COUNT
    assert len(payload["output_files"]) > 1
    written = sum(os.stat(name).st_size for name in payload["output_files"])
    assert payload["bytes_written"] == written


# ---------------------------------------------------------------------------
# M2 - the counter the generator owns
# ---------------------------------------------------------------------------


def test_m2_total_logs_generated_is_owned_by_the_generator(tmp_path):
    target = tmp_path / "api.json"
    config = LogConfig(
        total_logs=1234,
        seed=SEED,
        output={"format": "json", "file_path": target},
    )
    generator = LogGenerator(config)
    generator.generate()

    stats = generator.get_performance_stats()
    assert stats["total_logs_generated"] == 1234
    assert stats["logs_per_second"] > 0
    assert len(lines_of(target)) == 1234


def test_m2_a_second_run_does_not_double_count(tmp_path):
    target = tmp_path / "api.json"
    config = LogConfig(
        total_logs=100,
        seed=SEED,
        output={"format": "json", "file_path": target, "if_exists": "overwrite"},
    )
    for _ in range(2):
        generator = LogGenerator(config)
        generator.generate()
        assert generator.get_performance_stats()["total_logs_generated"] == 100


# ---------------------------------------------------------------------------
# M3 / M4 - benchmark
# ---------------------------------------------------------------------------


def test_m3_benchmark_reports_non_zero_rates(tmp_path, run_cli):
    result = run_cli("benchmark", "-c", str(COUNT), "-i", "2")
    text = result.output
    assert "Average logs/second: 0" not in text
    assert "Range:" in text
    assert "0 - 0 logs/second" not in text

    # And the machine-readable form agrees.
    payload_path = tmp_path / "bench.json"
    run_cli(
        "benchmark",
        "-c",
        "2000",
        "-i",
        "2",
        "--output",
        str(payload_path),
        "--log-output",
        str(tmp_path / "bench.log"),
    )
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["iterations"] == 2
    assert payload["avg_logs_per_second"] > 0
    assert payload["avg_duration"] > 0
    assert 0 < payload["min_logs_per_second"] <= payload["max_logs_per_second"]
    assert len(payload["detailed_results"]) == 2
    for entry in payload["detailed_results"]:
        assert entry["total_logs_generated"] == 2000
        assert entry["logs_per_second"] > 0


def test_m4_no_percent_of_target_without_target_rate(run_cli):
    result = run_cli("benchmark", "-c", "2000", "-i", "1")
    lowered = result.output.lower()
    assert "% of target" not in lowered
    assert "250,000" not in result.output
    assert "250000" not in result.output


def test_m4_target_rate_grades_against_the_users_number(run_cli):
    result = run_cli("benchmark", "-c", "2000", "-i", "1", "--target-rate", "1000")
    assert "--target-rate" in result.output
    assert "1,000 logs/s" in result.output


def test_m4_generate_benchmark_flag_reports_a_measured_estimate(tmp_path, run_cli):
    result = run_cli(
        "generate",
        "-c",
        "2000",
        "-f",
        "json",
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(tmp_path / "b.json"),
        "--force",
        "--no-progress",
        "--benchmark",
    )
    assert "measured" in result.output
    assert "estimated time: 0.00s" not in result.output


# ---------------------------------------------------------------------------
# M6 - the estimate must be an estimate
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_m6_estimate_generation_time_is_within_an_order_of_magnitude(tmp_path):
    config = LogConfig(
        total_logs=20000,
        seed=SEED,
        output={"format": "json", "file_path": tmp_path / "est.json"},
    )
    generator = LogGenerator(config)
    estimate = generator.estimate_generation_time()
    assert estimate > 0

    started = time.perf_counter()
    LogGenerator(config).generate()
    actual = time.perf_counter() - started

    assert actual > 0
    ratio = max(estimate, actual) / min(estimate, actual)
    assert ratio < 10, f"estimate {estimate:.4f}s vs actual {actual:.4f}s"


def test_m7_monitor_reports_not_started_instead_of_fake_zeroes():
    """An unstarted monitor says so; it does not report a 0-second run."""
    monitor = PerformanceMonitor()
    assert monitor.get_stats() == {"error": "Monitoring not started"}
    assert monitor.get_real_time_stats() == {"error": "Monitoring not started"}
    assert monitor.format_stats() == "Error: Monitoring not started"


def test_m7_monitor_counters_only_ever_move_forward():
    monitor = PerformanceMonitor()
    monitor.record_logs(10)
    monitor.record_logs(0)  # no-op, not a reset
    monitor.log_progress(5)  # stale callback must not walk the count back
    assert monitor.total_logs_generated == 10
    monitor.log_progress(42)
    assert monitor.total_logs_generated == 42


def test_m7_format_stats_renders_the_measured_run():
    monitor = PerformanceMonitor()
    monitor.start_generation()
    monitor.record_logs(1000)
    live = monitor.get_real_time_stats()
    monitor.end_generation()

    assert live["logs_generated"] == 1000
    assert live["current_memory_usage_mb"] > 0

    text = monitor.format_stats()
    assert "Performance Statistics:" in text
    assert "Total logs: 1,000" in text
    assert "Logs per second:" in text
    assert "Logs per second: 0\n" not in text + "\n"


def test_m7_a_frozen_wall_clock_still_reports_a_real_rate():
    """Durations come from ``perf_counter``, so the wall clock is irrelevant.

    ``time.time()`` has ~15.6 ms granularity on Windows. A run finishing inside
    one tick measured ``end - start == 0.0`` exactly, tripped the divide-by-zero
    guard, and printed **0 logs/second** for 1000 logs -- A10's symptom, back
    again on a platform with a coarser clock. Freezing ``time.time`` here fails
    loudly if anything in the timing path ever reaches for it again.
    """
    monitor = PerformanceMonitor()

    with mock.patch.object(time, "time", return_value=1_800_000_000.0):
        monitor.start_generation()
        monitor.record_logs(1000)
        live = monitor.get_real_time_stats()
        monitor.end_generation()
        stats = monitor.get_stats()

    assert live["duration_seconds"] > 0
    assert live["current_logs_per_second"] > 0
    assert stats["duration_seconds"] > 0
    assert stats["logs_per_second"] > 0
    assert "Logs per second: 0\n" not in monitor.format_stats() + "\n"


def test_m7_progress_reporter_writes_to_stderr_only(capsys):
    """B7: progress is diagnostics; stdout may be carrying the logs."""
    reporter = ProgressReporter(total_logs=1000, report_interval=100)
    reporter.report_progress(0)  # below the interval and count 0: no ETA yet
    time.sleep(0.01)  # the reporter needs a non-zero duration to divide by
    reporter.report_progress(500)
    reporter.report_completion(1000)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Progress: 500/1,000 (50.0%)" in captured.err
    assert "ETA:" in captured.err
    assert "Generation complete: 1,000 logs" in captured.err


@pytest.mark.smoke
def test_m7_the_progress_bar_stays_on_stderr_while_logs_go_to_stdout(
    run_cli_subprocess,
):
    """B7, with the bar actually enabled: the log stream must stay pristine.

    Rich replaces ``sys.stdout`` while a bar is live so prints land above it,
    which would siphon the logs onto stderr; ``redirect_stdout=False`` is what
    prevents that, and only a real subprocess can prove it.
    """
    proc = run_cli_subprocess("generate", "-c", "200", "-f", "json")

    lines = proc.stdout.strip().splitlines()
    assert len(lines) == 200
    assert all(json.loads(line)["level"] for line in lines)

    assert "Generating logs" in proc.stderr
    assert "200/200" in proc.stderr
    assert "Performance statistics" in proc.stderr


def test_m7_progress_reporter_says_calculating_before_the_first_log(capsys):
    reporter = ProgressReporter(total_logs=1000, report_interval=0)
    # The reporter stays silent while `duration` is still exactly 0.0, so give
    # the clock something to measure instead of racing it.
    time.sleep(0.01)
    reporter.report_progress(0)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ETA: calculating..." in captured.err


def test_m6_estimate_does_not_perturb_the_output(tmp_path):
    """The estimate samples the same RNGs; it must not shift the real run (A2)."""
    plain_target = tmp_path / "plain.json"
    estimated_target = tmp_path / "estimated.json"

    def _config(path):
        return LogConfig(
            total_logs=500,
            seed=SEED,
            time={
                "start_time": "2026-01-01T00:00:00+00:00",
                "end_time": "2026-01-01T01:00:00+00:00",
            },
            output={"format": "json", "file_path": path},
        )

    LogGenerator(_config(plain_target)).generate()

    generator = LogGenerator(_config(estimated_target))
    generator.estimate_generation_time()
    generator.generate()

    assert plain_target.read_bytes() == estimated_target.read_bytes()
