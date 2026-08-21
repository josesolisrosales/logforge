#!/usr/bin/env python3
"""Advanced feature examples for LogForge.

Covers the 1.1 surface that the basic examples do not: config-file round-trips,
``output.format_options`` for a ``custom`` template (A8), benchmarking against
``os.devnull`` (B12), out-of-band anomaly labels (A5/CR-5), compressed output
with rotation (A12), and ``validate_config()`` advisories (C8).
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from logforge import LogConfig, LogGenerator
from logforge.core.formats import FormatterFactory
from logforge.utils.performance import BenchmarkRunner

OUTPUT_DIR = Path(__file__).parent / "output"

# Pinned window so every example is reproducible run to run.
WINDOW_END = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def out(name: str) -> Path:
    """Path inside the example output directory."""
    return OUTPUT_DIR / name


def configuration_file_example() -> None:
    """Save a rich configuration, load it back, and generate from it."""
    print("=== Configuration File Example ===")

    config = LogConfig(
        total_logs=50_000,
        seed=20260301,
        level_distribution={
            "levels": {
                "DEBUG": 0.20,
                "INFO": 0.60,
                "WARNING": 0.15,
                "ERROR": 0.04,
                "CRITICAL": 0.01,
            }
        },
        time={
            "end_time": WINDOW_END,
            "duration": timedelta(hours=2),
            # Bursty traffic: exponential inter-arrival gaps.
            "distribution": "exponential",
        },
        output={
            "format": "json",
            "file_path": out("advanced.json.gz"),
            "compression": "gzip",
            "buffer_size": 32_768,
            "if_exists": "overwrite",
        },
        performance={"batch_size": 5_000, "workers": 2},
        custom_fields={
            "service": "user-service",
            "version": "2.1.0",
            "datacenter": "us-east-1",
            "pod_id": "user-service-abc123",
        },
        # A7: message vocabulary is config-owned. '*' is the fallback list used
        # for any level without one of its own.
        message_templates={
            "*": ["Service health check passed"],
            "INFO": [
                "User {user_id} performed action {operation}",
                "Request processed successfully for endpoint {endpoint}",
                "Cache hit for key {cache_key}",
                "Database query completed in {query_time}ms",
            ],
            "WARNING": [
                "Slow response time detected: {response_time}ms for {endpoint}",
                "Memory usage high: {memory_percent}% of available",
                "Rate limit approached for user {user_id}",
                "Deprecated API endpoint {endpoint} used",
            ],
            "ERROR": [
                "Database connection failed: {error_message}",
                "Authentication failed for user {user_id}",
                "External service {service_name} returned an error",
                "File processing failed for {filename}: {error_details}",
            ],
            "CRITICAL": [
                "Service completely unavailable",
                "Database connection pool exhausted",
                "Out of memory condition detected",
                "Security breach attempt detected from {ip_address}",
            ],
        },
    )

    # The config file and the log file are different files.
    config_path = out("advanced_config.json")
    config.to_file(config_path)
    print(f"Configuration saved to: {config_path}")

    loaded_config = LogConfig.from_file(config_path)
    print(f"Total logs to generate: {loaded_config.total_logs:,}")
    print(f"Output format: {loaded_config.output.format}")
    print(f"Custom fields: {sorted(loaded_config.custom_fields)}")

    generator = LogGenerator(loaded_config)
    generator.generate()

    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} logs")
    print()


def custom_formatter_example() -> None:
    """Render a ``custom`` template through ``output.format_options`` (A8).

    The template is part of the configuration, so ``--print-config`` shows it
    and a config file can carry it. Nothing monkey-patches ``generator.formatter``.
    """
    print("=== Custom Formatter Example ===")

    template = "[{timestamp}] {level:8} | {component:12} | {message} | rt={rt}ms"

    config = LogConfig(
        total_logs=1_000,
        output={
            "format": "custom",
            "file_path": out("custom_format.log"),
            "if_exists": "overwrite",
            "format_options": {"template": template},
        },
        custom_fields={"component": "api-gateway", "rt": 42},
    )

    generator = LogGenerator(config)
    generator.generate()

    first = out("custom_format.log").read_text(encoding="utf-8").splitlines()[0]
    print(f"Template: {template}")
    print(f"First line: {first}")

    # ``template`` is a required option: omitting it is a configuration error.
    spec = FormatterFactory.get_option_spec("custom")["template"]
    print(f"Option 'template' required={spec.required}")
    print()


def performance_benchmark_example() -> None:
    """Benchmark generation without touching the filesystem (B12)."""
    print("=== Performance Benchmark Example ===")

    benchmark_config = LogConfig(
        total_logs=50_000,
        output={
            "format": "json",
            # os.devnull, never a hardcoded '/dev/null'.
            "file_path": os.devnull,
            "if_exists": "overwrite",
        },
        performance={"batch_size": 10_000, "workers": 1},
    )

    print(f"Generating {benchmark_config.total_logs:,} logs per iteration...")
    results = BenchmarkRunner.run_generation_benchmark(benchmark_config, iterations=3)
    print(BenchmarkRunner.format_benchmark_results(results))
    print()


def multiple_formats_example() -> None:
    """Generate the same records in several formats."""
    print("=== Multiple Formats Example ===")

    formats = [
        ("json", "multi_format.json"),
        ("apache_common", "multi_format_apache.log"),
        ("logfmt", "multi_format.logfmt"),
        ("csv", "multi_format.csv"),
        ("syslog", "multi_format_syslog.log"),
        ("gelf", "multi_format.gelf.json"),
        ("cef", "multi_format.cef"),
    ]

    for fmt, filename in formats:
        config = LogConfig(
            total_logs=5_000,
            seed=20260301,
            custom_fields={"app": "multi-format-demo", "version": "1.0"},
            output={
                "format": fmt,
                "file_path": out(filename),
                "if_exists": "overwrite",
            },
        )

        generator = LogGenerator(config)
        generator.generate()

        stats = generator.get_performance_stats()
        print(
            f"  {fmt:>14}: {stats['total_logs_generated']:,} logs "
            f"in {stats['duration_seconds']:.2f}s"
        )

    print("All formats generated successfully!")
    print()


def time_series_example() -> None:
    """Generate a week of logs clustered around the middle of the window."""
    print("=== Time Series Example ===")

    config = LogConfig(
        total_logs=50_000,
        time={
            "start_time": WINDOW_END - timedelta(days=7),
            "end_time": WINDOW_END,
            "distribution": "normal",
            "distribution_params": {"center": 0.5, "sigma": 0.15},
        },
        output={
            "format": "json",
            "file_path": out("time_series.json"),
            "if_exists": "overwrite",
        },
        level_distribution={
            "levels": {
                "DEBUG": 0.30,
                "INFO": 0.50,
                "WARNING": 0.15,
                "ERROR": 0.04,
                "CRITICAL": 0.01,
            }
        },
        custom_fields={"source": "time-series-demo"},
    )

    generator = LogGenerator(config)
    generator.generate()

    resolved = config.resolve_time()
    stats = generator.get_performance_stats()
    print(f"Generated {stats['total_logs_generated']:,} logs over 7 days")
    print(f"Window: {resolved.start.isoformat()} -> {resolved.end.isoformat()}")
    print(f"Output file: {config.output.file_path}")
    print()


def anomaly_labels_example() -> None:
    """Inject anomalies and write labels out of band (A5, CR-5).

    ``annotate_anomalies`` stays ``False``, so the log lines carry no ``anomaly``
    key to leak the answer; the ground truth goes to a JSONL sidecar keyed by
    line number.
    """
    print("=== Anomaly Labels Example ===")

    log_path = out("anomalies.json")
    labels_path = out("anomalies.labels.jsonl")

    config = LogConfig(
        total_logs=5_000,
        seed=20260301,
        time={"end_time": WINDOW_END, "duration": timedelta(hours=6)},
        output={
            "format": "json",
            "file_path": log_path,
            "labels_path": labels_path,
            "labels_format": "jsonl",
            "if_exists": "overwrite",
        },
        anomaly_config={"enabled": True, "base_rate": 0.05},
    )

    generator = LogGenerator(config)
    generator.generate()

    lines = log_path.read_text(encoding="utf-8").splitlines()
    labels = [json.loads(line) for line in labels_path.read_text().splitlines()]

    print(f"Log lines: {len(lines):,}   labels: {len(labels):,}")
    print(f"Injected (generator counter): {generator.anomalies_injected:,}")
    print(f"'anomaly' key present in output: {'anomaly' in lines[0]}")

    if labels:
        label = labels[0]
        record = json.loads(lines[label["line"] - 1])
        print(f"First label: {label}")
        print(f"  -> line {label['line']} level={record['level']}")
    print()


def rotation_example() -> None:
    """Cap file size and keep a fixed number of rotations (A12)."""
    print("=== Rotation Example ===")

    base = out("rotated.log")
    for stale in [base] + [base.with_name(f"{base.name}.{i}") for i in (1, 2, 3)]:
        stale.unlink(missing_ok=True)

    config = LogConfig(
        total_logs=20_000,
        output={
            "format": "standard",
            "file_path": base,
            "max_file_size": "256KB",
            "rotation_count": 3,
            "if_exists": "overwrite",
        },
    )

    LogGenerator(config).generate()

    present = sorted(p.name for p in OUTPUT_DIR.glob(f"{base.name}*"))
    print(f"max_file_size={int(config.output.max_file_size):,} bytes, keep=3")
    print(f"Files: {present}")
    print()


def validation_example() -> None:
    """Show configuration advisories and a measured time estimate (C8, A10)."""
    print("=== Configuration Validation Example ===")

    config = LogConfig(
        total_logs=10_000_000,
        # Probability-looking weights that do not sum to 1 are normalized, and
        # you get told about it (OQ-6).
        level_distribution={"levels": {"INFO": 0.6, "WARNING": 0.3}},
        performance={"batch_size": 100, "workers": 16},
        output={
            "format": "json",
            "file_path": out("validation_test.json"),
            "if_exists": "overwrite",
        },
    )

    generator = LogGenerator(config)
    warnings = generator.validate_config()

    if warnings:
        print("Warnings found:")
        for warning in warnings:
            print(f"  - {warning}")
    else:
        print("No warnings found")

    print(f"Estimated generation time: {generator.estimate_generation_time():.2f}s")
    print("(estimate only - not generating 10M logs here)")
    print()


def main() -> None:
    """Run all advanced examples."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("LogForge Advanced Features Examples")
    print("=" * 50)
    print()

    configuration_file_example()
    custom_formatter_example()
    performance_benchmark_example()
    multiple_formats_example()
    time_series_example()
    anomaly_labels_example()
    rotation_example()
    validation_example()

    print("All advanced examples completed!")
    print(f"Check '{OUTPUT_DIR}' for generated files.")


if __name__ == "__main__":
    main()
