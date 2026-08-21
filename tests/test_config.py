"""Tests for configuration module."""

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from logforge.core.config import (
    AnomalyConfig,
    AnomalyPatternConfig,
    AnomalyType,
    AnomalyTypeConfig,
    LogConfig,
    LogLevelDistribution,
    OutputConfig,
    PerformanceConfig,
    TemporalPattern,
    TimeConfig,
)
from logforge.core.timeutil import (
    format_duration,
    parse_duration,
    resolve_timezone,
)


class TestLogLevelDistribution:
    """Test LogLevelDistribution class."""

    def test_default_distribution(self):
        """Test default distribution."""
        dist = LogLevelDistribution()
        assert isinstance(dist.levels, dict)
        assert sum(dist.levels.values()) == pytest.approx(1.0, rel=1e-6)

    def test_custom_distribution(self):
        """Test custom distribution."""
        custom_levels = {"INFO": 0.8, "ERROR": 0.2}
        dist = LogLevelDistribution(levels=custom_levels)
        assert dist.levels == custom_levels

    def test_weights_are_normalized_not_rejected(self):
        """Values are relative weights: ``{"INFO": 9, "ERROR": 1}`` is 90/10."""
        dist = LogLevelDistribution(levels={"INFO": 9, "ERROR": 1})
        assert dist.levels == pytest.approx({"INFO": 0.9, "ERROR": 0.1})

    def test_probabilities_that_do_not_sum_to_one_get_an_advisory(self):
        dist = LogLevelDistribution(levels={"INFO": 0.5, "ERROR": 0.3})
        assert dist.levels == pytest.approx({"INFO": 0.625, "ERROR": 0.375})
        warning = dist.normalization_warning()
        assert warning is not None
        assert "normalized" in warning

    def test_invalid_distribution(self):
        """Empty, negative and all-zero weight sets are rejected."""
        with pytest.raises(ValidationError):
            LogLevelDistribution(levels={})
        with pytest.raises(ValidationError):
            LogLevelDistribution(levels={"INFO": -1.0})
        with pytest.raises(ValidationError):
            LogLevelDistribution(levels={"INFO": 0.0})


class TestTimeConfig:
    """Test TimeConfig class."""

    def test_default_config(self):
        """Nothing is baked in at construction: the window is resolved per run."""
        config = TimeConfig()
        assert config.duration is None
        assert config.start_time is None
        assert config.end_time is None
        assert config.rate is None
        assert config.jitter == 0.1
        assert config.distribution == "even"
        assert config.timezone == "UTC"

    def test_duration_accepts_compact_strings(self):
        assert TimeConfig(duration="2h").duration == timedelta(hours=2)
        assert TimeConfig(duration="1d12h").duration == timedelta(days=1, hours=12)
        assert TimeConfig(duration="PT30M").duration == timedelta(minutes=30)

    def test_rate_replaces_interval(self):
        """A12/A15: ``interval`` is gone; ``rate`` is logs per second."""
        config = TimeConfig(rate=0.5)
        assert config.rate == 0.5

    def test_removed_interval_key_is_rejected_with_a_migration_hint(self):
        with pytest.raises(ValidationError, match="time.interval has been removed"):
            # The removed keyword is the point of the test, so mypy is told to
            # allow it here rather than anywhere else.
            TimeConfig(interval=5.0)  # type: ignore[call-arg]
        with pytest.raises(ValidationError, match="time.distribution"):
            TimeConfig(interval="uniform")  # type: ignore[call-arg]

    def test_negative_rate(self):
        with pytest.raises(ValidationError):
            TimeConfig(rate=-1.0)

    def test_jitter_is_bounded(self):
        with pytest.raises(ValidationError):
            TimeConfig(jitter=1.5)


class TestOutputConfig:
    """Test OutputConfig class."""

    def test_default_config(self):
        """Test default output configuration."""
        config = OutputConfig()
        assert config.file_path is None
        assert config.format == "standard"
        assert config.compression is None

    def test_custom_config(self):
        """Test custom output configuration."""
        config = OutputConfig(
            file_path=Path("/tmp/test.log"), format="json", compression="gzip"
        )
        assert config.file_path == Path("/tmp/test.log")
        assert config.format == "json"
        assert config.compression == "gzip"


class TestPerformanceConfig:
    """Test PerformanceConfig class."""

    def test_default_config(self):
        """Test default performance configuration."""
        config = PerformanceConfig()
        assert config.batch_size == 10000
        assert config.workers is None

    def test_custom_config(self):
        """Test custom performance configuration."""
        config = PerformanceConfig(batch_size=5000, workers=4)
        assert config.batch_size == 5000
        assert config.workers == 4

    def test_invalid_batch_size(self):
        """Test invalid batch size."""
        with pytest.raises(ValidationError):
            PerformanceConfig(batch_size=0)

    @pytest.mark.parametrize(
        "key", ["use_numpy", "memory_limit", "precompute_timestamps"]
    )
    def test_dead_settings_are_rejected_not_ignored(self, key):
        """A12: a knob that never had an effect must not be silently accepted."""
        with pytest.raises(ValidationError, match="has been removed"):
            PerformanceConfig(**{key: True})


class TestLogConfig:
    """Test LogConfig class."""

    def test_default_config(self):
        """Test default configuration."""
        config = LogConfig()
        assert config.total_logs == 1000
        assert len(config.level_distribution.levels) == 5
        assert isinstance(config.time, TimeConfig)
        assert isinstance(config.output, OutputConfig)
        assert isinstance(config.performance, PerformanceConfig)

    def test_custom_config(self):
        """Test custom configuration."""
        config = LogConfig(
            total_logs=5000,
            level_distribution={"INFO": 0.9, "ERROR": 0.1},
            time=TimeConfig(rate=0.5),
            output=OutputConfig(format="json"),
            performance=PerformanceConfig(batch_size=1000),
        )
        assert config.total_logs == 5000
        assert list(config.level_distribution.levels) == ["INFO", "ERROR"]
        assert config.time.rate == 0.5
        assert config.output.format == "json"
        assert config.performance.batch_size == 1000

    def test_removed_log_levels_key_is_rejected(self):
        """A15: ``log_levels`` is gone; level_distribution is the vocabulary."""
        with pytest.raises(ValidationError, match="level_distribution"):
            # Ditto: the removed keyword is what is being asserted on.
            LogConfig(log_levels=["INFO", "ERROR"])  # type: ignore[call-arg]

    def test_rate_is_derived_from_count_and_duration(self):
        """The volume triangle: give two legs, the third is derived."""
        config = LogConfig(total_logs=7200, time=TimeConfig(duration="1h"))
        assert config.time.rate == pytest.approx(2.0)
        assert config.resolve_time().rate == pytest.approx(2.0)

    def test_duration_is_derived_from_count_and_rate(self):
        config = LogConfig(total_logs=7200, time=TimeConfig(rate=2.0))
        assert config.time.duration == timedelta(hours=1)

    def test_over_specified_volume_triangle_is_rejected(self):
        with pytest.raises(ValidationError, match="Inconsistent volume"):
            LogConfig(total_logs=100, time=TimeConfig(duration="1h", rate=10.0))

    def test_resolve_time_honors_an_anchored_window(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        config = LogConfig(
            time=TimeConfig(start_time=start, end_time=start + timedelta(hours=1))
        )
        resolved = config.resolve_time()
        assert resolved.start == start
        assert resolved.end == start + timedelta(hours=1)
        assert resolved.duration == timedelta(hours=1)
        assert resolved.tz is not None

    def test_resolve_time_is_the_only_clock_reader(self):
        """An unanchored window is resolved per call, against ``now``."""
        config = LogConfig(time=TimeConfig(duration="1h"))
        assert config.time.start_time is None
        pinned = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
        resolved = config.resolve_time(now=pinned)
        assert resolved.end == pinned
        assert resolved.start == pinned - timedelta(hours=1)

    def test_from_file(self):
        """Test loading configuration from file."""
        config_data = {
            "total_logs": 2000,
            "output": {"format": "json"},
            "performance": {"batch_size": 5000},
        }

        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.json', delete=False, encoding='utf-8'
        ) as f:
            json.dump(config_data, f)
            temp_path = f.name

        try:
            config = LogConfig.from_file(temp_path)
            assert config.total_logs == 2000
            assert config.output.format == "json"
            assert config.performance.batch_size == 5000
        finally:
            Path(temp_path).unlink()

    def test_from_file_not_found(self):
        """Test loading from non-existent file."""
        with pytest.raises(FileNotFoundError):
            LogConfig.from_file("/non/existent/file.json")

    def test_to_file(self):
        """Test saving configuration to file."""
        config = LogConfig(total_logs=3000)

        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.json', delete=False, encoding='utf-8'
        ) as f:
            temp_path = f.name

        try:
            config.to_file(temp_path)

            with open(temp_path, 'r', encoding='utf-8') as f:
                saved_data = json.load(f)

            assert saved_data['total_logs'] == 3000
        finally:
            Path(temp_path).unlink()

    def test_invalid_total_logs(self):
        """Test invalid total logs."""
        with pytest.raises(ValidationError):
            LogConfig(total_logs=0)

    def test_message_templates(self):
        """Test message templates."""
        config = LogConfig()
        assert isinstance(config.message_templates, dict)
        assert "INFO" in config.message_templates
        assert "ERROR" in config.message_templates

    def test_custom_fields(self):
        """Test custom fields."""
        custom_fields = {"app_name": "test", "version": "1.0"}
        config = LogConfig(custom_fields=custom_fields)
        assert config.custom_fields == custom_fields

    def test_seed_parameter(self):
        """Test seed parameter."""
        config = LogConfig(seed=42)
        assert config.seed == 42

    def test_anomaly_config_default(self):
        """Test default anomaly configuration."""
        config = LogConfig()
        assert hasattr(config, 'anomaly_config')
        assert isinstance(config.anomaly_config, AnomalyConfig)
        assert config.anomaly_config.enabled is False
        assert config.anomaly_config.base_rate == 0.05


class TestAnomalyType:
    """Test AnomalyType enum."""

    def test_security_anomalies(self):
        """Test security anomaly types."""
        assert AnomalyType.FAILED_AUTH == "failed_auth"
        assert AnomalyType.PRIVILEGE_ESCALATION == "privilege_escalation"
        assert AnomalyType.BRUTE_FORCE == "brute_force"

    def test_performance_anomalies(self):
        """Test performance anomaly types."""
        assert AnomalyType.HIGH_LATENCY == "high_latency"
        assert AnomalyType.MEMORY_SPIKE == "memory_spike"
        assert AnomalyType.CPU_SPIKE == "cpu_spike"

    def test_system_anomalies(self):
        """Test system anomaly types."""
        assert AnomalyType.SERVICE_UNAVAILABLE == "service_unavailable"
        assert AnomalyType.DATABASE_ERROR == "database_error"
        assert AnomalyType.NETWORK_ERROR == "network_error"


class TestTemporalPattern:
    """Test TemporalPattern enum."""

    def test_pattern_types(self):
        """Test temporal pattern types."""
        assert TemporalPattern.CONSTANT == "constant"
        assert TemporalPattern.BURST == "burst"
        assert TemporalPattern.GRADUAL_INCREASE == "gradual_increase"
        assert TemporalPattern.PERIODIC == "periodic"
        assert TemporalPattern.SPIKE == "spike"


class TestAnomalyPatternConfig:
    """Test AnomalyPatternConfig class."""

    def test_basic_pattern(self):
        """Test basic pattern configuration."""
        pattern = AnomalyPatternConfig(
            pattern_type=TemporalPattern.BURST,
            anomaly_types=[AnomalyType.FAILED_AUTH, AnomalyType.BRUTE_FORCE],
        )

        assert pattern.pattern_type == TemporalPattern.BURST
        assert AnomalyType.FAILED_AUTH in pattern.anomaly_types
        assert pattern.base_rate == 0.05

    def test_pattern_with_peak_rate(self):
        """Test pattern with peak rate."""
        pattern = AnomalyPatternConfig(
            pattern_type=TemporalPattern.BURST,
            anomaly_types=[AnomalyType.HIGH_LATENCY],
            base_rate=0.1,
            peak_rate=0.5,
        )

        assert pattern.base_rate == 0.1
        assert pattern.peak_rate == 0.5

    def test_invalid_peak_rate(self):
        """Test invalid peak rate validation."""
        with pytest.raises(ValidationError):
            AnomalyPatternConfig(
                pattern_type=TemporalPattern.BURST,
                anomaly_types=[AnomalyType.HIGH_LATENCY],
                base_rate=0.3,
                peak_rate=0.1,  # Peak rate less than base rate
            )


class TestAnomalyTypeConfig:
    """Test AnomalyTypeConfig class."""

    def test_default_config(self):
        """Test default anomaly type configuration."""
        config = AnomalyTypeConfig()

        assert config.weight == 1.0
        assert config.severity_range == (0.1, 1.0)
        assert config.format_specific == {}
        assert config.correlation_groups == []

    def test_custom_config(self):
        """Test custom anomaly type configuration."""
        config = AnomalyTypeConfig(
            weight=0.5,
            severity_range=(0.2, 0.8),
            format_specific={"apache": {"status_codes": [401, 403]}},
            correlation_groups=["auth_failures"],
        )

        assert config.weight == 0.5
        assert config.severity_range == (0.2, 0.8)
        assert config.format_specific["apache"]["status_codes"] == [401, 403]
        assert "auth_failures" in config.correlation_groups


class TestAnomalyConfig:
    """Test AnomalyConfig class."""

    def test_default_config(self):
        """Test default anomaly configuration."""
        config = AnomalyConfig()

        assert config.enabled is False
        assert config.seed is None
        assert config.base_rate == 0.05
        assert config.patterns == []
        assert isinstance(config.anomaly_types, dict)
        assert isinstance(config.format_mappings, dict)

    def test_enabled_config(self):
        """Test enabled anomaly configuration."""
        config = AnomalyConfig(enabled=True, seed=42, base_rate=0.1)

        assert config.enabled is True
        assert config.seed == 42
        assert config.base_rate == 0.1

    def test_with_patterns(self):
        """Test anomaly configuration with patterns."""
        pattern = AnomalyPatternConfig(
            pattern_type=TemporalPattern.BURST,
            anomaly_types=[AnomalyType.FAILED_AUTH],
            duration="5m",
        )

        config = AnomalyConfig(enabled=True, patterns=[pattern])

        assert len(config.patterns) == 1
        assert config.patterns[0].pattern_type == TemporalPattern.BURST
        # C5: duration-typed fields arrive parsed as timedelta.
        assert config.patterns[0].duration == timedelta(minutes=5)

    def test_format_mappings(self):
        """Test format-specific anomaly mappings."""
        config = AnomalyConfig()

        # Check default mappings exist
        assert "apache_common" in config.format_mappings
        assert "json" in config.format_mappings
        assert "syslog" in config.format_mappings

        # Check that mapped anomaly types are valid
        for format_name, anomaly_types in config.format_mappings.items():
            for anomaly_type in anomaly_types:
                assert isinstance(anomaly_type, AnomalyType)

    def test_every_mapped_type_can_actually_fire(self):
        """The two default tables intersect, so they have to agree.

        A type present only in ``format_mappings`` is advertised as relevant to a
        format and then never selected -- `syslog` used to promise five types and
        emit two. Drift here is silent, so it is asserted.
        """
        config = AnomalyConfig()
        configured = set(config.anomaly_types)

        for log_format, mapped in config.format_mappings.items():
            unreachable = sorted(set(mapped) - configured)
            assert not unreachable, (
                f"{log_format} maps {unreachable}, which the default "
                f"anomaly_types cannot produce"
            )

    def test_anomaly_types_config(self):
        """Test anomaly types configuration."""
        config = AnomalyConfig()

        # Check default anomaly types
        assert AnomalyType.FAILED_AUTH in config.anomaly_types
        assert AnomalyType.HIGH_LATENCY in config.anomaly_types

        # Check that all are AnomalyTypeConfig instances
        for anomaly_type, type_config in config.anomaly_types.items():
            assert isinstance(anomaly_type, AnomalyType)
            assert isinstance(type_config, AnomalyTypeConfig)

    def test_invalid_base_rate(self):
        """Test invalid base rate validation."""
        with pytest.raises(ValidationError):
            AnomalyConfig(base_rate=1.5)  # Rate > 1.0

        with pytest.raises(ValidationError):
            AnomalyConfig(base_rate=-0.1)  # Negative rate

    def test_correlation_config(self):
        """Test correlation configuration."""
        config = AnomalyConfig()

        assert config.correlation_probability == 0.3
        assert config.correlation_window == timedelta(minutes=5)


class TestTimeUtil:
    """B5/CR-2 - the duration and timezone layer the config fields are built on."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (timedelta(0), "0s"),
            (timedelta(seconds=90), "1m30s"),
            (timedelta(days=1), "1d"),
            (timedelta(days=8, hours=2), "1w1d2h"),
            (timedelta(milliseconds=1500), "1.5s"),
        ],
    )
    def test_format_duration_round_trips_through_parse_duration(self, value, expected):
        assert format_duration(value) == expected
        assert parse_duration(format_duration(value)) == value

    def test_format_duration_round_trips_negative_deltas(self):
        assert format_duration(timedelta(seconds=-30)) == "-30s"
        assert parse_duration("-30s") == timedelta(seconds=-30)

    def test_resolve_timezone_accepts_utc_local_iana_and_offsets(self):
        assert resolve_timezone("utc") is timezone.utc
        assert resolve_timezone("local") is not None

        moment = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        assert moment.astimezone(resolve_timezone("+05:30")).hour == 17
        assert moment.astimezone(resolve_timezone("-0800")).hour == 4
        assert moment.astimezone(resolve_timezone("America/New_York")).hour == 7

    @pytest.mark.parametrize("name", ["", "   ", "Mars/Olympus_Mons", "+99:00"])
    def test_resolve_timezone_names_the_alternatives_when_it_fails(self, name):
        """B12: the error has to tell you what would have worked."""
        with pytest.raises(ValueError, match="Unknown timezone") as excinfo:
            resolve_timezone(name)
        message = str(excinfo.value)
        assert "UTC" in message
        assert "IANA" in message
        assert "+05:30" in message
