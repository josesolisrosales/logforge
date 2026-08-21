"""Configuration schema, validation, and the resolved time model for LogForge.

Every model here is strict: unknown keys are rejected (``extra="forbid"``) and
validation re-runs on assignment (``validate_assignment=True``).

Two consequences worth knowing before you mutate a config:

* **In-place container mutation bypasses validation.**
  ``config.custom_fields["k"] = v``,
  ``config.level_distribution.levels["ERROR"] = 99`` and
  ``config.output.format_options["x"] = 1`` are *not* validated - only rebinding
  the attribute is. Use :meth:`LogConfig.revalidated` if you have mutated a
  container in place.
* **A failed validator after an assignment leaves the object mutated.** Pydantic
  does not roll back the assignment that tripped a model validator. Never catch
  a ``ValidationError`` raised by an assignment and keep using the object;
  rebuild it with :meth:`LogConfig.from_mapping` or :meth:`LogConfig.revalidated`.

The supported construction pattern is a single validation pass: build one merged
mapping (defaults < config file < command line) and call
:meth:`LogConfig.from_mapping` exactly once.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Dict, List, Literal, NamedTuple, Optional, Tuple, Union

import yaml
from pydantic import (
    BaseModel,
    ByteSize,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    PrivateAttr,
    field_validator,
    model_validator,
)

from logforge.core.formats import FormatOption, FormatterFactory, LogFormat
from logforge.core.timeutil import (
    DEFAULT_DURATION,
    DEFAULT_TIMEZONE,
    DEFAULT_TOTAL_LOGS,
    Duration,
    ResolvedTime,
    TimeDistribution,
    format_duration,
    resolve_timezone,
)

#: Repeated on every model - ``model_config`` is not inherited by nested models.
_STRICT = ConfigDict(
    validate_assignment=True,
    extra="forbid",
    validate_default=False,
    arbitrary_types_allowed=False,
)

Origin = Literal["given", "derived", "default"]
ConfigFileFormat = Literal["json", "yaml"]

_RATE_TOLERANCE = 1e-6
_WINDOW_TOLERANCE = timedelta(seconds=1)
_COMPRESSED_SUFFIXES = {".gz": "gzip", ".bz2": "bz2", ".xz": "lzma"}


class AnomalyType(StrEnum):
    """Available anomaly types."""

    # Security anomalies
    FAILED_AUTH = "failed_auth"
    PRIVILEGE_ESCALATION = "privilege_escalation"
    SUSPICIOUS_ACCESS = "suspicious_access"
    DATA_EXFILTRATION = "data_exfiltration"
    BRUTE_FORCE = "brute_force"
    INJECTION_ATTACK = "injection_attack"

    # Performance anomalies
    HIGH_LATENCY = "high_latency"
    MEMORY_SPIKE = "memory_spike"
    CPU_SPIKE = "cpu_spike"
    SLOW_QUERY = "slow_query"
    TIMEOUT_CASCADE = "timeout_cascade"
    RESOURCE_EXHAUSTION = "resource_exhaustion"

    # System failures
    SERVICE_UNAVAILABLE = "service_unavailable"
    DATABASE_ERROR = "database_error"
    NETWORK_ERROR = "network_error"
    DISK_FULL = "disk_full"

    # Behavioral anomalies
    UNUSUAL_VOLUME = "unusual_volume"
    GEOGRAPHIC_ANOMALY = "geographic_anomaly"
    TIME_ANOMALY = "time_anomaly"
    USER_BEHAVIOR = "user_behavior"


class TemporalPattern(StrEnum):
    """Temporal anomaly patterns."""

    CONSTANT = "constant"
    BURST = "burst"
    GRADUAL_INCREASE = "gradual_increase"
    GRADUAL_DECREASE = "gradual_decrease"
    PERIODIC = "periodic"
    SPIKE = "spike"


class Compression(StrEnum):
    """Supported output compression codecs."""

    GZIP = "gzip"
    BZ2 = "bz2"
    LZMA = "lzma"


class IfExists(StrEnum):
    """What to do when an output path already exists."""

    ERROR = "error"
    OVERWRITE = "overwrite"
    APPEND = "append"


class LabelsFormat(StrEnum):
    """Serialization of the anomaly label sidecar."""

    JSONL = "jsonl"
    CSV = "csv"


class _ParamSpec(NamedTuple):
    """Bounds and default for one ``time.distribution_params`` key."""

    default: float
    minimum: float
    maximum: float
    min_inclusive: bool = False
    max_inclusive: bool = True

    def contains(self, value: float) -> bool:
        low_ok = value >= self.minimum if self.min_inclusive else value > self.minimum
        high_ok = value <= self.maximum if self.max_inclusive else value < self.maximum
        return low_ok and high_ok

    def describe(self) -> str:
        low = ">=" if self.min_inclusive else ">"
        high = "<=" if self.max_inclusive else "<"
        return f"{low} {self.minimum:g} and {high} {self.maximum:g}"


#: Per-distribution allowlist of ``time.distribution_params`` keys.
_DISTRIBUTION_PARAM_SPECS: Dict[TimeDistribution, Dict[str, _ParamSpec]] = {
    TimeDistribution.EVEN: {},
    TimeDistribution.UNIFORM: {},
    TimeDistribution.NORMAL: {
        "center": _ParamSpec(0.5, 0.0, 1.0, False, False),
        "sigma": _ParamSpec(1.0 / 6.0, 0.0, 0.5, False, True),
    },
    TimeDistribution.EXPONENTIAL: {},
}


def _legacy_key_error(data: Any, key: str, message: str) -> None:
    """Raise ``ValueError`` for a removed key before ``extra="forbid"`` fires."""
    if isinstance(data, Mapping) and key in data:
        raise ValueError(message)


def _type_matches(value: Any, expected: type) -> bool:
    """``isinstance`` with int/float and list/tuple coercion allowed."""
    if expected is bool:
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if isinstance(value, expected):
        return True
    if expected is float and isinstance(value, int):
        return True
    if expected is int and isinstance(value, float) and float(value).is_integer():
        return True
    if expected in (list, tuple) and isinstance(value, (list, tuple)):
        return True
    return False


class AnomalyPatternConfig(BaseModel):
    """Configuration for a specific anomaly pattern."""

    model_config = _STRICT

    pattern_type: TemporalPattern = Field(description="Type of temporal pattern")
    anomaly_types: List[AnomalyType] = Field(
        min_length=1, description="Anomaly types to inject during this pattern"
    )
    base_rate: float = Field(
        default=0.05, ge=0.0, le=1.0, description="Base anomaly rate (0-1)"
    )
    peak_rate: Optional[float] = Field(
        default=None, ge=0.0, le=1.0, description="Peak anomaly rate for bursts/spikes"
    )
    duration: Optional[Duration] = Field(
        default=None, description="Duration of pattern (e.g., '5m', '1h', '30s')"
    )
    start_offset: Optional[Duration] = Field(
        default=None,
        description="Offset from the start of the run (e.g., '10m', '1h')",
    )
    period: Optional[Duration] = Field(
        default=None, description="Period for periodic patterns (e.g., '1h', '1d')"
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_keys(cls, data: Any) -> Any:
        _legacy_key_error(
            data,
            "start_time",
            "'start_time' in an anomaly pattern has been renamed to "
            "'start_offset' (it is an offset from the start of the run, not an "
            "absolute time).",
        )
        return data

    @model_validator(mode="after")
    def _check_peak_ge_base(self) -> "AnomalyPatternConfig":
        if self.peak_rate is not None and self.peak_rate < self.base_rate:
            raise ValueError(
                f"peak_rate ({self.peak_rate}) must be >= "
                f"base_rate ({self.base_rate})."
            )
        return self


class AnomalyTypeConfig(BaseModel):
    """Configuration for specific anomaly types."""

    model_config = _STRICT

    weight: float = Field(
        default=1.0, ge=0.0, description="Relative weight for this anomaly type"
    )
    severity_range: Tuple[float, float] = Field(
        default=(0.1, 1.0), description="Severity range (0-1) for this anomaly type"
    )
    format_specific: Dict[str, Any] = Field(
        default_factory=dict, description="Format-specific configuration"
    )
    correlation_groups: List[str] = Field(
        default_factory=list, description="Correlation groups this anomaly belongs to"
    )

    @model_validator(mode="after")
    def _check_severity_range(self) -> "AnomalyTypeConfig":
        low, high = self.severity_range
        if not 0.0 <= low <= high <= 1.0:
            raise ValueError(
                "severity_range must satisfy 0 <= low <= high <= 1, got "
                f"({low}, {high})."
            )
        return self


class AnomalyConfig(BaseModel):
    """Comprehensive anomaly configuration."""

    model_config = _STRICT

    enabled: bool = Field(default=False, description="Enable anomaly injection")
    seed: Optional[int] = Field(
        default=None, description="Random seed for anomaly generation"
    )
    base_rate: float = Field(
        default=0.05, ge=0.0, le=1.0, description="Base anomaly rate across all logs"
    )

    # Temporal patterns
    patterns: List[AnomalyPatternConfig] = Field(
        default_factory=list, description="Temporal anomaly patterns to inject"
    )

    # Anomaly type configuration.
    #
    # Invariant (tested): every type named in the default ``format_mappings``
    # below appears here. `format_mappings` and `anomaly_types` *intersect*, so a
    # type listed only in the mapping can never fire - which used to leave
    # `syslog` advertising five relevant types and producing two, and
    # `apache_combined` six producing five. Config that lies is worse than config
    # that is absent (A12), so the two defaults are kept consistent.
    anomaly_types: Dict[AnomalyType, AnomalyTypeConfig] = Field(
        default_factory=lambda: {
            AnomalyType.FAILED_AUTH: AnomalyTypeConfig(weight=0.3),
            AnomalyType.BRUTE_FORCE: AnomalyTypeConfig(weight=0.25),
            AnomalyType.SUSPICIOUS_ACCESS: AnomalyTypeConfig(weight=0.2),
            AnomalyType.PRIVILEGE_ESCALATION: AnomalyTypeConfig(weight=0.2),
            AnomalyType.HIGH_LATENCY: AnomalyTypeConfig(weight=0.2),
            AnomalyType.MEMORY_SPIKE: AnomalyTypeConfig(weight=0.2),
            AnomalyType.UNUSUAL_VOLUME: AnomalyTypeConfig(weight=0.15),
            AnomalyType.SERVICE_UNAVAILABLE: AnomalyTypeConfig(weight=0.15),
            AnomalyType.CPU_SPIKE: AnomalyTypeConfig(weight=0.15),
            AnomalyType.RESOURCE_EXHAUSTION: AnomalyTypeConfig(weight=0.15),
            AnomalyType.SLOW_QUERY: AnomalyTypeConfig(weight=0.1),
            AnomalyType.DATABASE_ERROR: AnomalyTypeConfig(weight=0.1),
            AnomalyType.NETWORK_ERROR: AnomalyTypeConfig(weight=0.1),
            AnomalyType.USER_BEHAVIOR: AnomalyTypeConfig(weight=0.1),
            AnomalyType.GEOGRAPHIC_ANOMALY: AnomalyTypeConfig(weight=0.1),
        },
        description="Configuration for each anomaly type",
    )

    # Format-specific mappings
    format_mappings: Dict[LogFormat, List[AnomalyType]] = Field(
        default_factory=lambda: {
            LogFormat.APACHE_COMMON: [
                AnomalyType.FAILED_AUTH,
                AnomalyType.BRUTE_FORCE,
                AnomalyType.SUSPICIOUS_ACCESS,
                AnomalyType.SERVICE_UNAVAILABLE,
                AnomalyType.UNUSUAL_VOLUME,
            ],
            LogFormat.APACHE_COMBINED: [
                AnomalyType.FAILED_AUTH,
                AnomalyType.BRUTE_FORCE,
                AnomalyType.SUSPICIOUS_ACCESS,
                AnomalyType.SERVICE_UNAVAILABLE,
                AnomalyType.UNUSUAL_VOLUME,
                AnomalyType.GEOGRAPHIC_ANOMALY,
            ],
            LogFormat.JSON: [
                AnomalyType.HIGH_LATENCY,
                AnomalyType.MEMORY_SPIKE,
                AnomalyType.CPU_SPIKE,
                AnomalyType.SLOW_QUERY,
                AnomalyType.DATABASE_ERROR,
                AnomalyType.USER_BEHAVIOR,
            ],
            LogFormat.SYSLOG: [
                AnomalyType.PRIVILEGE_ESCALATION,
                AnomalyType.FAILED_AUTH,
                AnomalyType.SERVICE_UNAVAILABLE,
                AnomalyType.RESOURCE_EXHAUSTION,
                AnomalyType.NETWORK_ERROR,
            ],
        },
        description="Anomaly types relevant to each log format",
    )

    # Correlation configuration
    correlation_probability: float = Field(
        default=0.3,
        ge=0.0,
        le=1.0,
        description="Probability of correlated anomalies occurring together",
    )
    correlation_window: Duration = Field(
        default_factory=lambda: timedelta(minutes=5),
        description="Time window for anomaly correlation (e.g., '5m')",
    )


class LogLevelDistribution(BaseModel):
    """Log level frequency distribution.

    ``levels`` keys are the authoritative log-level vocabulary. Values are
    *relative weights*: they are normalized to sum to 1.0, so
    ``{"INFO": 9, "ERROR": 1}`` means 90%/10%.
    """

    model_config = _STRICT

    levels: Dict[str, float] = Field(
        default_factory=lambda: {
            "DEBUG": 0.25,
            "INFO": 0.60,
            "WARNING": 0.12,
            "ERROR": 0.025,
            "CRITICAL": 0.005,
        },
        description="Relative weights per log level (normalized to sum 1.0)",
    )

    _raw_total: float = PrivateAttr(default=1.0)
    _raw_within_unit: bool = PrivateAttr(default=True)

    @model_validator(mode="before")
    @classmethod
    def _accept_bare_mapping(cls, data: Any) -> Any:
        """Accept both ``{"levels": {...}}`` and a bare ``{...}`` mapping."""
        if isinstance(data, Mapping) and data and set(data) != {"levels"}:
            return {"levels": dict(data)}
        return data

    @field_validator("levels")
    @classmethod
    def _check_levels(cls, value: Dict[str, float]) -> Dict[str, float]:
        if not value:
            raise ValueError("level_distribution.levels must not be empty.")
        for name, weight in value.items():
            if not name or not name.strip():
                raise ValueError(
                    "level_distribution.levels keys must be non-empty strings."
                )
            if weight < 0:
                raise ValueError(
                    f"level_distribution.levels['{name}'] must be >= 0, got {weight}."
                )
        if not any(weight > 0 for weight in value.values()):
            raise ValueError(
                "level_distribution.levels must contain at least one weight "
                "greater than zero."
            )
        return value

    @model_validator(mode="after")
    def _normalize_levels(self) -> "LogLevelDistribution":
        total = sum(self.levels.values())
        self._raw_total = total
        self._raw_within_unit = all(weight <= 1.0 for weight in self.levels.values())
        if total > 0 and total != 1.0:
            self.__dict__["levels"] = {
                name: weight / total for name, weight in self.levels.items()
            }
        return self

    def normalization_warning(self) -> Optional[str]:
        """Advisory for weights that look like probabilities but do not sum to 1."""
        if not self._raw_within_unit or abs(self._raw_total - 1.0) <= 0.01:
            return None
        effective = ", ".join(
            f"{name}={weight:.3f}" for name, weight in self.levels.items()
        )
        return (
            f"level_distribution.levels sums to {self._raw_total:.3f}, not 1.0; "
            f"weights were normalized (effective: {effective})."
        )


class TimeConfig(BaseModel):
    """Time-related configuration.

    ``duration``, ``rate`` and ``LogConfig.total_logs`` form the volume
    triangle; ``start_time``, ``end_time`` and ``duration`` form the window
    triangle. Supply at most two legs of each - the rest is derived.
    """

    model_config = _STRICT

    start_time: Optional[datetime] = Field(
        default=None,
        description="Absolute start of the window (defaults to end - duration)",
    )
    end_time: Optional[datetime] = Field(
        default=None, description="Absolute end of the window (defaults to now)"
    )
    duration: Optional[Duration] = Field(
        default=None, description="Window length (e.g., '1h', '30m', '1d')"
    )
    rate: Optional[PositiveFloat] = Field(default=None, description="Logs per second")
    distribution: TimeDistribution = Field(
        default=TimeDistribution.EVEN,
        description="How timestamps are placed inside the window",
    )
    distribution_params: Dict[str, float] = Field(
        default_factory=dict,
        description="Distribution parameters (normal: center, sigma)",
    )
    timezone: str = Field(
        default=DEFAULT_TIMEZONE,
        description="'UTC', 'local', an IANA name, or a fixed offset like '+05:30'",
    )
    jitter: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description="Timestamp jitter factor (0-1); only for distribution='even'",
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_keys(cls, data: Any) -> Any:
        _legacy_key_error(
            data,
            "interval",
            "time.interval has been removed. A numeric 'interval: N' becomes "
            "'time.rate: 1/N' (logs per second); 'interval: \"uniform\"' / "
            "'\"normal\"' / '\"exponential\"' becomes 'time.distribution'; "
            "'interval: \"poisson\"' becomes 'time.distribution: \"exponential\"'.",
        )
        return data

    @model_validator(mode="after")
    def _normalize_time(self) -> "TimeConfig":
        tz = resolve_timezone(self.timezone)

        for name in ("start_time", "end_time"):
            value = getattr(self, name)
            if value is None:
                continue
            if value.tzinfo is None:
                self.__dict__[name] = value.replace(tzinfo=tz)
            else:
                self.__dict__[name] = value.astimezone(tz)

        spec = _DISTRIBUTION_PARAM_SPECS[self.distribution]
        for key, value in self.distribution_params.items():
            param = spec.get(key)
            if param is None:
                accepted = ", ".join(sorted(spec)) or "none"
                raise ValueError(
                    f"Unknown time.distribution_params key '{key}' for "
                    f"distribution '{self.distribution}'. Accepted: {accepted} "
                    "(or none)."
                )
            if not param.contains(value):
                raise ValueError(
                    f"time.distribution_params.{key} for distribution "
                    f"'{self.distribution}' must be {param.describe()}, "
                    f"got {value}."
                )

        if (
            "jitter" in self.model_fields_set
            and self.distribution is not TimeDistribution.EVEN
        ):
            raise ValueError(
                "time.jitter only applies to time.distribution='even'; "
                f"distribution='{self.distribution}' already randomizes spacing. "
                "Remove time.jitter or set distribution='even'."
            )

        return self

    def resolved_distribution_params(self) -> Dict[str, float]:
        """``distribution_params`` merged over this distribution's defaults."""
        merged = {
            name: param.default
            for name, param in _DISTRIBUTION_PARAM_SPECS[self.distribution].items()
        }
        merged.update(self.distribution_params)
        return merged


class OutputConfig(BaseModel):
    """Output configuration."""

    model_config = _STRICT

    file_path: Optional[Path] = Field(
        default=None, description="Output file path (None for stdout)"
    )
    format: LogFormat = Field(default=LogFormat.STANDARD, description="Log format name")
    format_options: Dict[str, Any] = Field(
        default_factory=dict,
        description="Formatter constructor options, validated per format",
    )
    compression: Optional[Compression] = Field(
        default=None, description="Compression codec (gzip, bz2, lzma)"
    )
    buffer_size: PositiveInt = Field(
        default=65536, description="Buffer size for batch writing"
    )
    if_exists: IfExists = Field(
        default=IfExists.ERROR,
        description="Behavior when the output path exists (error/overwrite/append)",
    )
    max_file_size: Optional[ByteSize] = Field(
        default=None,
        gt=0,
        description="Rotate once the file exceeds this size (e.g., '100MB')",
    )
    rotation_count: PositiveInt = Field(
        default=5, description="Number of rotated files to keep"
    )
    labels_path: Optional[Path] = Field(
        default=None, description="Anomaly label sidecar path (None to disable)"
    )
    labels_format: LabelsFormat = Field(
        default=LabelsFormat.JSONL, description="Label sidecar format (jsonl or csv)"
    )
    annotate_anomalies: bool = Field(
        default=False,
        description="Add in-line anomaly annotations to records (label leakage)",
    )

    @model_validator(mode="after")
    def _validate_output(self) -> "OutputConfig":
        self._validate_format_options()

        if self.compression is not None and self.file_path is None:
            raise ValueError(
                f"output.compression='{self.compression}' requires "
                "output.file_path; compressed output to stdout is not supported. "
                "Write to a file, or pipe: logforge generate ... | gzip > out.log.gz"
            )

        if self.labels_path is not None:
            if self.file_path is None:
                raise ValueError(
                    "output.labels_path requires output.file_path; label line "
                    "numbers are only meaningful against a written log file."
                )
            if self.labels_path.expanduser() == self.file_path.expanduser():
                raise ValueError(
                    "output.labels_path must differ from output.file_path."
                )

        return self

    def _validate_format_options(self) -> None:
        spec: Dict[str, FormatOption] = FormatterFactory.get_option_spec(self.format)
        accepted = ", ".join(sorted(spec)) or "none"

        for key in self.format_options:
            if key not in spec:
                raise ValueError(
                    f"Unknown output.format_options key '{key}' for format "
                    f"'{self.format}'. Accepted keys: {accepted} (or none)."
                )

        for name, option in spec.items():
            if name in self.format_options:
                value = self.format_options[name]
                if not _type_matches(value, option.type):
                    raise ValueError(
                        f"output.format_options.{name} for format "
                        f"'{self.format}' must be {option.type.__name__}, "
                        f"got {type(value).__name__}."
                    )
            elif option.required:
                example = json.dumps({name: option.example})
                raise ValueError(
                    f"Format '{self.format}' requires "
                    f"output.format_options.{name}. Example: {example}"
                )

            if name in self.format_options and option.validate is not None:
                option.validate(self.format_options[name])


class PerformanceConfig(BaseModel):
    """Performance-related configuration."""

    model_config = _STRICT

    batch_size: PositiveInt = Field(
        default=10000, description="Number of logs to generate in each batch"
    )
    workers: Optional[PositiveInt] = Field(
        default=None, description="Number of worker processes (None for auto-detect)"
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_keys(cls, data: Any) -> Any:
        _legacy_key_error(
            data,
            "memory_limit",
            "performance.memory_limit has been removed; it never had an effect "
            "and a portable per-worker memory cap does not exist. Use "
            "performance.batch_size to bound memory.",
        )
        _legacy_key_error(
            data,
            "use_numpy",
            "performance.use_numpy has been removed; numpy is a hard dependency "
            "and every array path is unconditional, so the flag never had an "
            "effect.",
        )
        _legacy_key_error(
            data,
            "precompute_timestamps",
            "performance.precompute_timestamps has been removed; setting it to "
            "false discarded the whole time model. Timestamps always come from "
            "the resolved time window.",
        )
        return data


class LogConfig(BaseModel):
    """Main configuration class for LogForge.

    Construct once from a fully merged mapping (:meth:`from_mapping`). The
    volume triangle (``total_logs`` / ``time.duration`` / ``time.rate``) is
    resolved at validation time and written back, so a dumped config always
    carries three consistent legs. The window itself is *not* baked in: call
    :meth:`resolve_time` once per run.
    """

    model_config = _STRICT

    # Core settings
    total_logs: PositiveInt = Field(
        default=DEFAULT_TOTAL_LOGS, description="Total number of logs to generate"
    )
    seed: Optional[int] = Field(
        default=None, description="Random seed for deterministic generation"
    )
    level_distribution: LogLevelDistribution = Field(
        default_factory=LogLevelDistribution,
        description="Log level vocabulary and relative weights",
    )

    # Time configuration
    time: TimeConfig = Field(
        default_factory=TimeConfig, description="Time-related settings"
    )

    # Output configuration
    output: OutputConfig = Field(
        default_factory=OutputConfig, description="Output settings"
    )

    # Performance configuration
    performance: PerformanceConfig = Field(
        default_factory=PerformanceConfig, description="Performance settings"
    )

    # Custom fields
    custom_fields: Dict[str, Any] = Field(
        default_factory=dict, description="Custom fields to include in logs"
    )

    # Template configuration
    message_templates: Dict[str, List[str]] = Field(
        default_factory=lambda: {
            "DEBUG": ["Debug message: {operation} completed", "Debugging {component}"],
            "INFO": ["User {user_id} logged in", "Processing {item_count} items"],
            "WARNING": [
                "High memory usage: {memory_percent}%",
                "Slow query: {query_time}ms",
            ],
            "ERROR": ["Failed to process {item_id}", "Connection timeout to {host}"],
            "CRITICAL": ["System overload", "Database connection failed"],
        },
        description="Message templates per level; '*' is the fallback key",
    )

    # Anomaly configuration
    anomaly_config: AnomalyConfig = Field(
        default_factory=AnomalyConfig, description="Anomaly injection configuration"
    )

    _volume_origins: Dict[str, Origin] = PrivateAttr(default_factory=dict)

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_keys(cls, data: Any) -> Any:
        _legacy_key_error(
            data,
            "log_levels",
            "'log_levels' has been removed; level_distribution.levels is now "
            'the single source of truth for the level vocabulary. Rewrite: '
            '"level_distribution": {"INFO": 0.9, "ERROR": 0.1}',
        )
        return data

    @model_validator(mode="after")
    # C901: the volume triangle is 17 branches because every (count, duration,
    # rate, start, end) combination has its own diagnostic. Splitting it is a
    # config-cluster change; the suppression is scoped to this one function.
    def _resolve_volume(self) -> "LogConfig":  # noqa: C901
        """Resolve the volume triangle. Pure - never reads the clock."""
        time_config = self.time
        start_time = time_config.start_time
        end_time = time_config.end_time
        given_duration = time_config.duration
        given_rate = time_config.rate

        # "Given" means the user set it, not that a previous resolution pass
        # wrote it back: derived legs are removed from `model_fields_set` at the
        # end of this validator so that a later assignment re-derives them
        # instead of tripping the consistency checks below.
        fields_set = time_config.model_fields_set
        count_given = "total_logs" in self.model_fields_set
        dur_given = given_duration is not None and "duration" in fields_set
        rate_given = given_rate is not None and "rate" in fields_set
        anchored = start_time is not None and end_time is not None
        if not dur_given:
            given_duration = None
        if not rate_given:
            given_rate = None

        # 1. Window consistency
        if start_time is not None and end_time is not None:
            if end_time <= start_time:
                raise ValueError(
                    f"time.end_time ({end_time.isoformat()}) must be after "
                    f"time.start_time ({start_time.isoformat()})."
                )
            span = end_time - start_time
            if (
                given_duration is not None
                and abs(span - given_duration) > _WINDOW_TOLERANCE
            ):
                raise ValueError(
                    "Inconsistent time window: time.start_time..time.end_time "
                    f"spans {format_duration(span)}, but time.duration is "
                    f"{format_duration(given_duration)}. Specify at most two "
                    "of time.start_time, time.end_time, time.duration."
                )

        # 2. Effective duration
        duration_origin: Origin
        if start_time is not None and end_time is not None:
            dur_eff = end_time - start_time
            duration_origin = "given" if dur_given else "derived"
        elif given_duration is not None:
            dur_eff = given_duration
            duration_origin = "given"
        elif given_rate is not None and count_given:
            dur_eff = timedelta(seconds=self.total_logs / given_rate)
            duration_origin = "derived"
        else:
            dur_eff = DEFAULT_DURATION
            duration_origin = "default"

        if dur_eff.total_seconds() <= 0:
            raise ValueError("time.duration must be greater than zero.")

        # 3. Count
        count_origin: Origin
        if count_given:
            count = self.total_logs
            count_origin = "given"
        elif given_rate is not None:
            count = max(1, round(given_rate * dur_eff.total_seconds()))
            count_origin = "derived"
        else:
            count = DEFAULT_TOTAL_LOGS
            count_origin = "default"

        # 4. Rate consistency
        implied = count / dur_eff.total_seconds()
        if count_given and given_rate is not None and (dur_given or anchored):
            given = given_rate
            if abs(given - implied) / implied > _RATE_TOLERANCE:
                raise ValueError(
                    f"Inconsistent volume: total_logs={count} over "
                    f"time.duration={format_duration(dur_eff)} implies "
                    f"time.rate={implied:.6g}/s, but time.rate={given:.6g}/s "
                    "was given. Specify at most two of total_logs, "
                    "time.duration, time.rate."
                )
        rate = implied

        # 5. Write-back (never via `self.field = ...`: that recurses under
        #    validate_assignment).
        self.__dict__["total_logs"] = count
        if count_origin == "given":
            self.__pydantic_fields_set__.add("total_logs")
        else:
            self.__pydantic_fields_set__.discard("total_logs")

        resolved_time = time_config.model_copy(
            update={"duration": dur_eff, "rate": rate}
        )
        if duration_origin != "given":
            resolved_time.__pydantic_fields_set__.discard("duration")
        if not rate_given:
            resolved_time.__pydantic_fields_set__.discard("rate")
        self.__dict__["time"] = resolved_time

        self._volume_origins = {
            "total_logs": count_origin,
            "duration": duration_origin,
            "rate": "given" if rate_given else "derived",
        }
        return self

    @model_validator(mode="after")
    def _check_template_coverage(self) -> "LogConfig":
        if "*" in self.message_templates:
            return self
        missing = sorted(
            level
            for level in self.level_distribution.levels
            if not self.message_templates.get(level)
        )
        if missing:
            raise ValueError(
                "message_templates is missing entries for level(s): "
                f"{', '.join(missing)}. Add a list for each, or add a \"*\" "
                "fallback list."
            )
        return self

    # ------------------------------------------------------------------ #
    # Time model
    # ------------------------------------------------------------------ #

    def resolve_time(self, now: Optional[datetime] = None) -> ResolvedTime:
        """Resolve the concrete generation window.

        ``now`` defaults to ``datetime.now(tz)``. The result is deterministic
        iff ``time.start_time`` or ``time.end_time`` is set. Call this exactly
        once per run and thread the :class:`ResolvedTime` everywhere; no other
        component may read the clock for the window.
        """
        tz = resolve_timezone(self.time.timezone)
        if now is None:
            now = datetime.now(tz)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=tz)
        else:
            now = now.astimezone(tz)

        duration = self.time.duration or DEFAULT_DURATION
        start_time = self.time.start_time
        end_time = self.time.end_time

        if start_time is not None and end_time is not None:
            start, end = start_time, end_time
        elif start_time is not None:
            start, end = start_time, start_time + duration
        elif end_time is not None:
            start, end = end_time - duration, end_time
        else:
            start, end = now - duration, now

        rate = self.time.rate
        if rate is None:
            rate = self.total_logs / duration.total_seconds()

        return ResolvedTime(
            start=start,
            end=end,
            duration=duration,
            count=self.total_logs,
            rate=rate,
            distribution=self.time.distribution,
            distribution_params=self.time.resolved_distribution_params(),
            jitter=self.time.jitter,
            tz=tz,
        )

    def volume_origins(self) -> Dict[str, Origin]:
        """Where each leg of the volume triangle came from.

        Keys: ``'total_logs'``, ``'duration'``, ``'rate'``.
        """
        return dict(self._volume_origins)

    # ------------------------------------------------------------------ #
    # Load / save
    # ------------------------------------------------------------------ #

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "LogConfig":
        """Single validation entry point. All other loaders funnel through this."""
        return cls.model_validate(dict(data))

    @classmethod
    def from_file(
        cls,
        file_path: Union[str, Path],
        *,
        format: Optional[ConfigFileFormat] = None,
    ) -> "LogConfig":
        """Load a config from a ``.json``, ``.yaml`` or ``.yml`` file."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Configuration file not found: {file_path}")

        file_format = format or _infer_config_format(path)
        text = path.read_text(encoding="utf-8")

        if file_format == "json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON in config file '{path}': {exc.msg} "
                    f"(line {exc.lineno}, column {exc.colno})"
                ) from exc
        else:
            try:
                data = yaml.safe_load(text)
            except yaml.YAMLError as exc:
                raise ValueError(
                    f"Invalid YAML in config file '{path}': {_yaml_error(exc)}"
                ) from exc

        if data is None:
            data = {}
        if not isinstance(data, Mapping):
            raise ValueError(
                f"Config file '{path}' must contain a mapping at the top level, "
                f"got {type(data).__name__}."
            )

        return cls.from_mapping(data)

    def _dump(self, *, exclude_defaults: bool = False) -> Dict[str, Any]:
        """``model_dump`` minus keys that would not validate on the way back in.

        ``time.jitter`` is only legal for ``distribution='even'``, so emitting it
        unconditionally makes ``--print-config | --config`` round-tripping
        impossible for every other distribution (P7).
        """
        data: Dict[str, Any] = self.model_dump(
            mode="json", exclude_defaults=exclude_defaults
        )
        time_section = data.get("time")
        if (
            isinstance(time_section, dict)
            and self.time.distribution is not TimeDistribution.EVEN
        ):
            time_section.pop("jitter", None)
        return data

    def to_mapping(self) -> Dict[str, Any]:
        """JSON/YAML-safe fully-resolved mapping."""
        return self._dump()

    def to_file(
        self,
        file_path: Union[str, Path],
        *,
        format: Optional[ConfigFileFormat] = None,
        exclude_defaults: bool = False,
    ) -> None:
        """Write this config to a ``.json``, ``.yaml`` or ``.yml`` file."""
        path = Path(file_path)
        file_format = format or _infer_config_format(path)
        data = self._dump(exclude_defaults=exclude_defaults)

        path.parent.mkdir(parents=True, exist_ok=True)

        with open(path, "w", encoding="utf-8") as handle:
            if file_format == "json":
                json.dump(data, handle, indent=2, sort_keys=False)
                handle.write("\n")
            else:
                yaml.safe_dump(
                    data,
                    handle,
                    sort_keys=False,
                    default_flow_style=False,
                    allow_unicode=True,
                )

    def revalidated(self) -> "LogConfig":
        """Return a fresh, fully re-resolved copy of this config."""
        return LogConfig.from_mapping(self.to_mapping())

    # ------------------------------------------------------------------ #
    # Advisories
    # ------------------------------------------------------------------ #

    def config_warnings(self) -> List[str]:
        """Non-fatal advisories. Pure; no IO, no clock."""
        warnings: List[str] = []

        normalization = self.level_distribution.normalization_warning()
        if normalization is not None:
            warnings.append(normalization)

        file_path = self.output.file_path
        if file_path is not None and self.output.compression is None:
            suffix = file_path.suffix.lower()
            if suffix in _COMPRESSED_SUFFIXES:
                warnings.append(
                    f"output.file_path ends in '{suffix}' but "
                    "output.compression is not set; the file will be written "
                    "uncompressed."
                )

        if self.output.labels_path is not None and not self.anomaly_config.enabled:
            warnings.append(
                "output.labels_path is set but anomaly_config.enabled is false; "
                "the label file will be empty."
            )

        return warnings


def _yaml_error(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc)
    if mark is not None:
        return f"{problem} (line {mark.line + 1}, column {mark.column + 1})"
    return str(problem)


def _infer_config_format(path: Path) -> ConfigFileFormat:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".yaml", ".yml"):
        return "yaml"
    raise ValueError(
        f"Cannot infer config format from '{path.name}'. Use a .json, .yaml, "
        "or .yml extension, or pass format='json'|'yaml'."
    )


__all__ = [
    "AnomalyConfig",
    "AnomalyPatternConfig",
    "AnomalyType",
    "AnomalyTypeConfig",
    "Compression",
    "ConfigFileFormat",
    "IfExists",
    "LabelsFormat",
    "LogConfig",
    "LogLevelDistribution",
    "Origin",
    "OutputConfig",
    "PerformanceConfig",
    "ResolvedTime",
    "TemporalPattern",
    "TimeConfig",
    "TimeDistribution",
]
