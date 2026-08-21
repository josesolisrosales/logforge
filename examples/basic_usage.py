#!/usr/bin/env python3
"""Basic usage examples for LogForge.

Every example here runs against the 1.1 Python API:

* ``time`` uses ``duration``/``rate``/``distribution`` - there is no ``interval``,
  and ``jitter`` only applies to ``distribution="even"``.
* per-format formatter options live in ``output.format_options`` (A8), not in a
  hand-constructed formatter.
* ``output.if_exists`` defaults to ``"error"``, so a re-runnable example has to
  say ``"overwrite"`` explicitly.
* levels come from ``level_distribution.levels``; weights are normalized for you.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from logforge import LogConfig, LogGenerator

OUTPUT_DIR = Path(__file__).parent / "output"

# Pinned window: the examples are reproducible run to run.
WINDOW_END = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def out(name: str) -> Path:
    """Path inside the example output directory."""
    return OUTPUT_DIR / name


def stdout_example() -> None:
    """Generate straight to stdout.

    This is the A1 canary: the generator must never close ``sys.stdout``. If it
    does, the ``print`` calls after ``generate()`` blow up with
    ``ValueError: I/O operation on closed file``.
    """
    print("=== Stdout Example ===")

    config = LogConfig(
        total_logs=5,
        seed=20260301,
        output={"format": "standard"},  # file_path=None -> stdout
        time={"end_time": WINDOW_END, "duration": timedelta(minutes=5)},
    )

    LogGenerator(config).generate()

    print("stdout survived generation (A1)")
    print()


def json_example() -> None:
    """Generate JSON logs with custom fields."""
    print("=== JSON Example ===")

    config = LogConfig(
        total_logs=5_000,
        output={
            "format": "json",
            "file_path": out("app.json"),
            "if_exists": "overwrite",
            "format_options": {"pretty": False},
        },
        custom_fields={
            "app_name": "example-app",
            "version": "1.0.0",
            "environment": "development",
        },
    )

    generator = LogGenerator(config)
    generator.generate()

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} JSON logs")
    print(f"Output file: {config.output.file_path}")
    print()


def apache_logs_example() -> None:
    """Generate Apache access logs over a one-hour window."""
    print("=== Apache Logs Example ===")

    config = LogConfig(
        total_logs=10_000,
        output={
            "format": "apache_combined",
            "file_path": out("access.log"),
            "if_exists": "overwrite",
        },
        # B1: give two of {total_logs, duration, rate} and the third is derived.
        time={
            "end_time": WINDOW_END,
            "duration": timedelta(hours=1),
            "distribution": "even",
            "jitter": 0.2,
        },
    )

    generator = LogGenerator(config)
    generator.generate()

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} Apache logs")
    print(f"Derived rate: {config.resolve_time().rate:.2f} logs/s")
    print(f"Output file: {config.output.file_path}")
    print()


def custom_distribution_example() -> None:
    """Generate logs with a custom level distribution."""
    print("=== Custom Distribution Example ===")

    config = LogConfig(
        total_logs=2_000,
        # Weights, not probabilities: they are normalized (and warned about if
        # they do not already sum to 1).
        level_distribution={
            "levels": {
                "DEBUG": 0.10,
                "INFO": 0.70,
                "WARNING": 0.15,
                "ERROR": 0.04,
                "CRITICAL": 0.01,
            }
        },
        output={
            "format": "json",
            "file_path": out("custom_levels.json"),
            "if_exists": "overwrite",
        },
    )

    for warning in config.config_warnings():
        print(f"  warning: {warning}")

    generator = LogGenerator(config)
    generator.generate()

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} logs with custom levels")
    print(f"Output file: {config.output.file_path}")
    print()


def high_performance_example() -> None:
    """Generate a large number of logs, with an estimate and progress."""
    print("=== High Performance Example ===")

    config = LogConfig(
        total_logs=100_000,
        output={
            "format": "json",
            "file_path": out("high_performance.json.gz"),
            "compression": "gzip",
            "if_exists": "overwrite",
        },
        performance={"batch_size": 10_000, "workers": 4},
    )

    generator = LogGenerator(config)

    # A10: measured on this machine with this config, not a hardcoded constant.
    print(f"Estimated generation time: {generator.estimate_generation_time():.2f}s")

    def progress_callback(fraction: float, logs_generated: int) -> None:
        if logs_generated % 25_000 == 0:
            print(f"  progress: {logs_generated:,} logs ({fraction:.0%})")

    generator.generate(progress_callback)

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} logs")
    print(f"Duration: {stats['duration_seconds']:.2f}s")
    print(f"Rate: {stats['logs_per_second']:,.0f} logs/second")
    print(f"Peak memory: {stats['peak_memory_usage_mb']:.1f} MB")
    print(f"Output file: {config.output.file_path}")
    print()


def csv_example() -> None:
    """Generate CSV logs, choosing the columns explicitly.

    This is the A8 canary for ``csv``: ``fields`` picks the columns *and* the
    header row, instead of the old hardcoded three.
    """
    print("=== CSV Example ===")

    config = LogConfig(
        total_logs=5_000,
        output={
            "format": "csv",
            "file_path": out("logs.csv"),
            "if_exists": "overwrite",
            "format_options": {
                "fields": ["timestamp", "level", "component", "message"],
                "delimiter": ",",
            },
        },
        custom_fields={"component": "api-gateway"},
    )

    generator = LogGenerator(config)
    generator.generate()

    header = out("logs.csv").read_text(encoding="utf-8").splitlines()[0]
    print(
        f"Generated {generator.get_performance_stats()['total_logs_generated']:,} rows"
    )
    print(f"Header: {header}")
    print()


def syslog_example() -> None:
    """Generate syslog lines with pinned facility and hostname (A8)."""
    print("=== Syslog Example ===")

    config = LogConfig(
        total_logs=3_000,
        output={
            "format": "syslog",
            "file_path": out("system.log"),
            "if_exists": "overwrite",
            "format_options": {"facility": 16, "hostname": "example-host"},
        },
        time={"end_time": WINDOW_END, "rate": 2.0},
    )

    generator = LogGenerator(config)
    generator.generate()

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} syslog entries")
    print(f"Output file: {config.output.file_path}")
    print()


def main() -> None:
    """Run all examples."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("LogForge Basic Usage Examples")
    print("=" * 40)
    print()

    stdout_example()
    json_example()
    apache_logs_example()
    custom_distribution_example()
    high_performance_example()
    csv_example()
    syslog_example()

    print("All examples completed!")
    print(f"Check '{OUTPUT_DIR}' for generated log files.")


if __name__ == "__main__":
    main()
