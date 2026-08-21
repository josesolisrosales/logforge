"""Command-line interface for LogForge.

Design points that are contractual, not incidental:

* **One merged mapping, one validation pass** (A4 / C6). ``generate`` merges
  ``defaults < config file < flags whose click.Context.get_parameter_source is
  COMMANDLINE`` and then calls :meth:`LogConfig.from_mapping` exactly once. A
  :class:`~logforge.core.config.LogConfig` is never mutated afterwards. There
  is no ``if value != <default>`` sentinel anywhere: that is what made
  ``--config cfg.json -c 1000`` silently yield the file's 500.
* **The window is resolved once** (C3). When we generate, the summary reads
  ``LogGenerator.resolved_time``; when we do not (``--dry-run``,
  ``--print-config``, ``--validate-only``) the CLI calls
  :meth:`LogConfig.resolve_time` itself. Never both.
* **Progress, warnings, summaries and stats always go to stderr** (B7),
  including when the logs themselves go to stdout. Machine-readable payloads
  (``--print-config``, ``--stats-json -``, ``preview`` lines) go to stdout.
* **Nothing is silently swallowed** (B6). :class:`SafeConsole` degrades Rich →
  ``print`` → a stderr diagnostic; it never ends in a bare ``pass``.
* **No ``/dev/null`` literal** (B12): :data:`os.devnull`.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import (
    Any,
    Dict,
    FrozenSet,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    TextIO,
    Tuple,
    cast,
)

import click
import yaml
from click.core import ParameterSource
from click.shell_completion import get_completion_class
from pydantic import ValidationError
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

from logforge.__about__ import __version__
from logforge.core.config import ConfigFileFormat, IfExists, LogConfig
from logforge.core.formats import FormatterFactory, LogFormat
from logforge.core.generator import LogGenerator
from logforge.core.timeutil import (
    ResolvedTime,
    TimeDistribution,
    format_duration,
    parse_duration,
    resolve_timezone,
)
from logforge.utils.performance import BenchmarkRunner

_JSONMap = Dict[str, Any]
_Path = Tuple[str, ...]

ORIGIN_CLI = "cli"
ORIGIN_FILE = "config-file"
ORIGIN_DEFAULT = "default"

#: Message for the removed ``--interval`` flag (C7). Exit code 2, never a
#: Click "no such option" error.
INTERVAL_REMOVED = (
    "--interval has been replaced by --rate (logs per second). "
    "--interval 2.0 becomes --rate 0.5."
)

#: C9 - the config-side half of A2.
UNANCHORED_SEED_WARNING = (
    "--seed is set but the time window is anchored to 'now'; output will "
    "differ between runs. Pin --start-time or --end-time for byte-identical "
    "output."
)

#: Fixed seed/window for the ``list-formats`` sample column (B2), so the table
#: is identical between runs and between machines.
SAMPLE_SEED = 20260820
SAMPLE_START = "2026-03-01T09:00:00+00:00"
SAMPLE_TEMPLATE = "{timestamp} [{level}] {message}"

FORMAT_DESCRIPTIONS: Dict[LogFormat, str] = {
    LogFormat.STANDARD: "Standard 'timestamp - level - message' lines",
    LogFormat.JSON: "One JSON object per line",
    LogFormat.APACHE_COMMON: "Apache Common Log Format (CLF)",
    LogFormat.APACHE_COMBINED: "Apache Combined Log Format",
    LogFormat.NGINX: "Nginx access log format",
    LogFormat.SYSLOG: "Syslog RFC3164",
    LogFormat.CSV: "Comma-separated values with a header row",
    LogFormat.LOGFMT: "logfmt key=value pairs",
    LogFormat.GELF: "Graylog Extended Log Format (JSON)",
    LogFormat.CEF: "ArcSight Common Event Format",
    LogFormat.CUSTOM: "Your own template via --template / format_options",
}

#: Rows of the B3 summary table, in display order.
SUMMARY_PATHS: Tuple[_Path, ...] = (
    ("total_logs",),
    ("seed",),
    ("time", "start_time"),
    ("time", "end_time"),
    ("time", "duration"),
    ("time", "rate"),
    ("time", "distribution"),
    ("time", "distribution_params"),
    ("time", "timezone"),
    ("time", "jitter"),
    ("output", "file_path"),
    ("output", "format"),
    ("output", "format_options"),
    ("output", "compression"),
    ("output", "if_exists"),
    ("output", "buffer_size"),
    ("output", "max_file_size"),
    ("output", "rotation_count"),
    ("output", "labels_path"),
    ("output", "labels_format"),
    ("output", "annotate_anomalies"),
    ("performance", "batch_size"),
    ("performance", "workers"),
    ("level_distribution", "levels"),
    ("custom_fields",),
    ("anomaly_config", "enabled"),
    ("anomaly_config", "base_rate"),
)

_RATE_RE = re.compile(
    r'^\s*(?P<amount>\d+(?:\.\d+)?)\s*'
    r'(?:/\s*(?P<unit>[smhd]|sec|second|min|minute|hour|day))?\s*$',
    re.IGNORECASE,
)
_RATE_UNIT_SECONDS: Dict[str, float] = {
    "s": 1.0,
    "sec": 1.0,
    "second": 1.0,
    "m": 60.0,
    "min": 60.0,
    "minute": 60.0,
    "h": 3600.0,
    "hour": 3600.0,
    "d": 86400.0,
    "day": 86400.0,
}


# --------------------------------------------------------------------------- #
# Console plumbing (B6, B7)
# --------------------------------------------------------------------------- #


def diagnose(message: str) -> None:
    """Report an output failure. Never raises, never silently returns (#22)."""
    payload = f"logforge: {message}\n"
    try:
        sys.stderr.write(payload)
        sys.stderr.flush()
        return
    except Exception:  # noqa: BLE001 - sys.stderr may be closed or replaced
        # nosec B110 - not a swallowed error: the os.write(2) fallback below is
        # the report, and this function must never raise from the error path.
        pass
    try:
        os.write(2, payload.encode("utf-8", "replace"))
    except (OSError, ValueError):
        # File descriptor 2 is gone as well: there is nowhere left to report.
        pass


def _plain_text(value: Any) -> str:
    """Best-effort plain rendering of a Rich renderable."""
    if hasattr(value, "__rich_console__") or hasattr(value, "__rich__"):
        try:
            buffer = io.StringIO()
            Console(file=buffer, width=100, no_color=True).print(value)
            return buffer.getvalue().rstrip("\n")
        except Exception as exc:  # noqa: BLE001 - degrade, do not vanish
            diagnose(f"could not render {type(value).__name__}: {exc!r}")
            return str(value)
    return str(value)


class SafeConsole:
    """Console that degrades instead of disappearing (B6).

    Rich first; then a plain ``print`` to the same stream; then a diagnostic on
    stderr naming what was dropped. ``stderr=True`` is the default for
    everything humans read while logs may be on stdout (B7).
    """

    def __init__(self, *, stderr: bool = False) -> None:
        self.stderr = stderr
        self._console: Optional[Console] = None
        try:
            self._console = Console(stderr=stderr)
        except Exception as exc:  # noqa: BLE001 - no terminal, closed stream...
            diagnose(f"Rich console unavailable ({exc!r}); using plain print")

    @property
    def console(self) -> Optional[Console]:
        """The underlying Rich console, if one could be created."""
        return self._console

    @property
    def stream(self) -> TextIO:
        return sys.stderr if self.stderr else sys.stdout

    def print(self, *args: Any, **kwargs: Any) -> None:
        if self._console is not None:
            try:
                self._console.print(*args, **kwargs)
                return
            except Exception as exc:  # noqa: BLE001 - markup, encoding, pipes
                diagnose(f"Rich output failed ({exc!r}); using plain print")
        text = " ".join(_plain_text(arg) for arg in args)
        try:
            print(text, file=self.stream, flush=True)
        except Exception as exc:  # noqa: BLE001 - stream closed mid-run
            where = "stderr" if self.stderr else "stdout"
            diagnose(f"cannot write to {where} ({exc!r}); dropped: {text}")


#: Human-facing output. Everything the CLI says about itself goes to stderr so
#: that ``logforge generate | ...`` stays a clean log stream (B7).
console = SafeConsole(stderr=True)


def emit(text: str) -> None:
    """One advisory line on stderr.

    Markup off (config text is full of ``[...]``), soft wrap on (the B1 time
    line has a pinned two-line shape that terminal width must not re-flow).
    """
    console.print(text, markup=False, highlight=False, soft_wrap=True)


# --------------------------------------------------------------------------- #
# Mapping helpers
# --------------------------------------------------------------------------- #


def deep_merge(base: _JSONMap, overlay: Mapping[str, Any]) -> _JSONMap:
    """Recursively merge ``overlay`` into ``base`` (mappings merge, rest wins)."""
    for key, value in overlay.items():
        current = base.get(key)
        if isinstance(value, Mapping):
            if isinstance(current, dict):
                deep_merge(current, value)
            else:
                base[key] = deep_merge({}, value)
        else:
            base[key] = value
    return base


def set_path(mapping: _JSONMap, path: _Path, value: Any) -> None:
    """Assign ``value`` at a dotted ``path``, creating intermediate mappings."""
    cursor = mapping
    for key in path[:-1]:
        child = cursor.get(key)
        if not isinstance(child, dict):
            child = {}
            cursor[key] = child
        cursor = child
    cursor[path[-1]] = value


def get_path(mapping: Mapping[str, Any], path: _Path) -> Any:
    """Read a dotted ``path``, or ``None`` when any segment is missing."""
    cursor: Any = mapping
    for key in path:
        if not isinstance(cursor, Mapping) or key not in cursor:
            return None
        cursor = cursor[key]
    return cursor


def leaf_paths(value: Any, prefix: _Path = ()) -> Iterator[_Path]:
    """Yield the dotted path of every scalar / list / empty-mapping leaf."""
    if isinstance(value, Mapping) and value:
        for key, item in value.items():
            yield from leaf_paths(item, prefix + (str(key),))
    elif prefix:
        yield prefix


@dataclass(frozen=True, slots=True)
class Provenance:
    """Which layer set which config path (B3)."""

    cli: FrozenSet[_Path]
    file: FrozenSet[_Path]

    def origin(self, path: _Path) -> str:
        """Origin of ``path``; the longest matching prefix wins, CLI first."""
        for length in range(len(path), 0, -1):
            head = path[:length]
            if head in self.cli:
                return ORIGIN_CLI
            if head in self.file:
                return ORIGIN_FILE
        return ORIGIN_DEFAULT

    def as_map(self, dumped: Mapping[str, Any]) -> Dict[str, str]:
        """``{"dotted.path": origin}`` for every leaf of a dumped config."""
        return {".".join(path): self.origin(path) for path in leaf_paths(dumped)}


@dataclass(frozen=True, slots=True)
class Layers:
    """The merged mapping plus where each value came from."""

    merged: _JSONMap
    provenance: Provenance


# --------------------------------------------------------------------------- #
# Click parameter callbacks
# --------------------------------------------------------------------------- #


def validate_format(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[str]:
    """Validate a log format name against :class:`LogFormat`."""
    if value is None:
        return None
    available = FormatterFactory.get_available_formats()
    if value not in available:
        raise click.BadParameter(
            f"Unknown format '{value}'. Available: {', '.join(available)}."
        )
    return value


def parse_duration_option(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[str]:
    """Parse a duration with :func:`timeutil.parse_duration` (C5)."""
    if value is None:
        return None
    try:
        return format_duration(parse_duration(value))
    except ValueError as exc:
        raise click.BadParameter(str(exc)) from exc


def parse_datetime_option(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[str]:
    """Parse an ISO-8601 instant and return it normalized (A2 wiring)."""
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise click.BadParameter(
            f"Invalid ISO-8601 timestamp '{value}'. Examples: "
            "'2026-03-01T09:00:00+00:00', '2026-03-01 09:00:00', '2026-03-01'."
        ) from exc


def parse_rate_option(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[float]:
    """Parse ``500``, ``500/s``, ``30/m``, ``1000/h`` into logs per second."""
    if value is None:
        return None
    match = _RATE_RE.match(value)
    if match is None:
        raise click.BadParameter(
            f"Invalid rate '{value}'. Use logs per second ('500'), or "
            "'<n>/<s|m|h|d>' ('30/m')."
        )
    amount = float(match.group("amount"))
    unit = (match.group("unit") or "s").lower()
    rate = amount / _RATE_UNIT_SECONDS[unit]
    if rate <= 0:
        raise click.BadParameter(f"Rate must be greater than zero, got '{value}'.")
    return rate


def parse_timezone_option(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[str]:
    """Fail fast on an unresolvable timezone name."""
    if value is None:
        return None
    try:
        resolve_timezone(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc)) from exc
    return value


def parse_json_object(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[Dict[str, Any]]:
    """Parse a JSON object argument (``--custom-fields``, ``--level-dist``)."""
    if value is None:
        return None
    try:
        data = json.loads(value)
    except json.JSONDecodeError as exc:
        raise click.BadParameter(f"Invalid JSON: {exc.msg} (column {exc.colno}).")
    if not isinstance(data, dict):
        raise click.BadParameter(f"Expected a JSON object, got {type(data).__name__}.")
    return data


def parse_json_file(
    ctx: click.Context,
    param: Optional[click.Parameter],
    value: Optional[str],
    *,
    param_hint: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Load a JSON object from a file (``--message-templates``).

    Also called directly (not as a click callback) for ``--anomaly-config``, so
    the offending parameter is named explicitly rather than left to click.
    """
    if value is None:
        return None
    hint = param_hint or (param.get_error_hint(ctx) if param is not None else None)
    try:
        text = Path(value).read_text(encoding="utf-8")
    except OSError as exc:
        raise click.BadParameter(
            f"Cannot read '{value}': {exc.strerror}.", param_hint=hint
        ) from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise click.BadParameter(
            f"Invalid JSON in '{value}': {exc.msg} (line {exc.lineno}).",
            param_hint=hint,
        ) from exc
    if not isinstance(data, dict):
        raise click.BadParameter(
            f"'{value}' must contain a JSON object, got {type(data).__name__}.",
            param_hint=hint,
        )
    return data


def parse_format_option(
    ctx: click.Context, param: click.Parameter, value: Sequence[str]
) -> Dict[str, Any]:
    """Parse repeatable ``--format-option k=v`` pairs (JSON value, else str)."""
    options: Dict[str, Any] = {}
    for item in value or ():
        key, separator, raw = item.partition("=")
        key = key.strip()
        if not separator or not key:
            raise click.BadParameter(
                f"Expected 'key=value', got '{item}'. Example: "
                "--format-option pretty=true"
            )
        try:
            options[key] = json.loads(raw)
        except json.JSONDecodeError:
            options[key] = raw
    return options


def removed_interval(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> None:
    """``--interval`` is gone; say what replaced it and exit 2 (C7)."""
    if value is None:
        return None
    raise click.UsageError(INTERVAL_REMOVED, ctx=ctx)


# --------------------------------------------------------------------------- #
# Flag -> field map (C7)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class FieldMap:
    """One Click parameter and the config path it writes."""

    param: str
    path: _Path


FIELD_MAP: Tuple[FieldMap, ...] = (
    FieldMap("count", ("total_logs",)),
    FieldMap("seed", ("seed",)),
    FieldMap("level_dist", ("level_distribution", "levels")),
    FieldMap("message_templates", ("message_templates",)),
    FieldMap("custom_fields", ("custom_fields",)),
    FieldMap("start_time", ("time", "start_time")),
    FieldMap("end_time", ("time", "end_time")),
    FieldMap("duration", ("time", "duration")),
    FieldMap("rate", ("time", "rate")),
    FieldMap("distribution", ("time", "distribution")),
    FieldMap("timezone", ("time", "timezone")),
    FieldMap("jitter", ("time", "jitter")),
    FieldMap("output", ("output", "file_path")),
    FieldMap("format", ("output", "format")),
    FieldMap("compression", ("output", "compression")),
    FieldMap("max_file_size", ("output", "max_file_size")),
    FieldMap("rotation_count", ("output", "rotation_count")),
    FieldMap("labels_out", ("output", "labels_path")),
    FieldMap("labels_format", ("output", "labels_format")),
    FieldMap("annotate", ("output", "annotate_anomalies")),
    FieldMap("batch_size", ("performance", "batch_size")),
    FieldMap("workers", ("performance", "workers")),
    FieldMap("anomalies", ("anomaly_config", "enabled")),
    FieldMap("anomaly_rate", ("anomaly_config", "base_rate")),
)


def from_command_line(ctx: click.Context, param: str) -> bool:
    """A4: the *only* test for "the user typed this flag"."""
    return ctx.get_parameter_source(param) is ParameterSource.COMMANDLINE


def _format_option_overrides(ctx: click.Context) -> Dict[_Path, Any]:
    """``--format-option``, ``--format-options`` and ``--template`` (C7)."""
    overrides: Dict[_Path, Any] = {}
    for param in ("format_options", "format_option"):
        if not from_command_line(ctx, param):
            continue
        for key, value in (ctx.params.get(param) or {}).items():
            overrides[("output", "format_options", key)] = value
    if from_command_line(ctx, "template"):
        overrides[("output", "format_options", "template")] = ctx.params["template"]
    return overrides


def _if_exists_override(ctx: click.Context) -> Dict[_Path, Any]:
    """``--force`` / ``--append`` -> ``output.if_exists`` (mutually exclusive)."""
    force = bool(ctx.params.get("force"))
    append = bool(ctx.params.get("append"))
    if force and append:
        raise click.UsageError(
            "--force and --append are mutually exclusive: --force truncates an "
            "existing output file, --append adds to it.",
            ctx=ctx,
        )
    if force:
        return {("output", "if_exists"): IfExists.OVERWRITE.value}
    if append:
        return {("output", "if_exists"): IfExists.APPEND.value}
    return {}


def _anomaly_file_overrides(ctx: click.Context) -> Dict[_Path, Any]:
    """``--anomaly-config FILE``: deep-merged, typos reported by extra=forbid."""
    path = ctx.params.get("anomaly_config")
    if not path:
        return {}
    data = parse_json_file(ctx, None, path, param_hint="'--anomaly-config'") or {}
    return {
        ("anomaly_config",) + leaf: get_path(data, leaf) for leaf in leaf_paths(data)
    }


def cli_overrides(ctx: click.Context) -> Dict[_Path, Any]:
    """Every config path the command line sets, keyed by config path."""
    overrides: Dict[_Path, Any] = {}
    for entry in FIELD_MAP:
        if not from_command_line(ctx, entry.param):
            continue
        value = ctx.params.get(entry.param)
        if value is None:
            continue
        overrides[entry.path] = value
    overrides.update(_format_option_overrides(ctx))
    overrides.update(_if_exists_override(ctx))
    overrides.update(_anomaly_file_overrides(ctx))
    return overrides


# --------------------------------------------------------------------------- #
# Config-file layer
# --------------------------------------------------------------------------- #


def _config_format(value: Optional[str]) -> Optional[ConfigFileFormat]:
    """Narrow a ``click.Choice(['json', 'yaml'])`` value to the config Literal."""
    if value is None:
        return None
    if value not in ("json", "yaml"):  # pragma: no cover - Choice guarantees it
        raise click.BadParameter(f"Unsupported config format '{value}'.")
    return cast(ConfigFileFormat, value)


#: Default ``param_hint`` for config-file diagnostics. ``validate-config`` takes
#: the path as a positional argument, so it passes its own. Quoted to match the
#: hints click renders itself (``click.Parameter.get_error_hint``).
CONFIG_PARAM_HINT = "'--config'"


def _infer_config_format(path: Path, hint: str = CONFIG_PARAM_HINT) -> ConfigFileFormat:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".yaml", ".yml"):
        return "yaml"
    raise click.BadParameter(
        f"Cannot infer the config format from '{path.name}'. Use a .json, "
        ".yaml or .yml extension, or pass --config-format.",
        param_hint=hint,
    )


def load_config_mapping(
    path: str, config_format: Optional[str], hint: str = CONFIG_PARAM_HINT
) -> _JSONMap:
    """Read a config file as a raw mapping (the merge layer, not a LogConfig)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise click.BadParameter(
            f"Configuration file not found: {path}", param_hint=hint
        )

    resolved_format = _config_format(config_format) or _infer_config_format(
        file_path, hint
    )
    text = file_path.read_text(encoding="utf-8")

    try:
        data = json.loads(text) if resolved_format == "json" else yaml.safe_load(text)
    except json.JSONDecodeError as exc:
        raise click.BadParameter(
            f"Invalid JSON in '{path}': {exc.msg} (line {exc.lineno}, "
            f"column {exc.colno}).",
            param_hint=hint,
        ) from exc
    except yaml.YAMLError as exc:
        raise click.BadParameter(
            f"Invalid YAML in '{path}': {exc}", param_hint=hint
        ) from exc

    if data is None:
        return {}
    if not isinstance(data, Mapping):
        raise click.BadParameter(
            f"'{path}' must contain a mapping at the top level, got "
            f"{type(data).__name__}.",
            param_hint=hint,
        )
    return _canonical_level_distribution(_unwrap_envelope(dict(data), file_path, hint))


def _unwrap_envelope(
    data: _JSONMap, path: Path, hint: str = CONFIG_PARAM_HINT
) -> _JSONMap:
    """Accept a ``--print-config`` payload as a config file.

    ``--print-config`` emits ``{"config": {...}, "origins": {...}}``, and the
    round-trip ``logforge generate ... --print-config > c.json && logforge
    generate --config c.json`` has to work. ``origins`` is a report, not a
    field, so the envelope is unwrapped here rather than tolerated by the
    schema.
    """
    if set(data) == {"config", "origins"} and isinstance(data["config"], Mapping):
        return dict(data["config"])
    if "origins" in data and "config" in data:
        raise click.BadParameter(
            f"'{path}' looks like a --print-config payload but has extra "
            f"top-level keys: {sorted(set(data) - {'config', 'origins'})}.",
            param_hint=hint,
        )
    return data


def _canonical_level_distribution(data: _JSONMap) -> _JSONMap:
    """Rewrite a bare ``level_distribution`` mapping to ``{"levels": ...}``.

    ``LogLevelDistribution`` accepts both shapes, but only the canonical one
    merges predictably with ``--level-dist``.
    """
    levels = data.get("level_distribution")
    if isinstance(levels, Mapping) and set(levels) != {"levels"}:
        data["level_distribution"] = {"levels": dict(levels)}
    return data


def build_layers(ctx: click.Context) -> Layers:
    """Merge defaults < config file < command line into one mapping (C6)."""
    merged: _JSONMap = {}
    file_paths: FrozenSet[_Path] = frozenset()

    config_file = ctx.params.get("config")
    if config_file:
        file_data = load_config_mapping(config_file, ctx.params.get("config_format"))
        deep_merge(merged, file_data)
        file_paths = frozenset(leaf_paths(file_data))

    overrides = cli_overrides(ctx)
    for path, value in overrides.items():
        set_path(merged, path, value)

    cli_paths = set(overrides)

    # --benchmark without -o measures generation, not the filesystem (B12).
    if (
        ctx.params.get("benchmark")
        and get_path(merged, ("output", "file_path")) is None
    ):
        set_path(merged, ("output", "file_path"), os.devnull)
        cli_paths.add(("output", "file_path"))

    return Layers(merged, Provenance(frozenset(cli_paths), file_paths))


def build_config(ctx: click.Context) -> Tuple[LogConfig, Provenance]:
    """The single ``LogConfig.from_mapping`` call for this process (C6)."""
    layers = build_layers(ctx)
    return LogConfig.from_mapping(layers.merged), layers.provenance


# --------------------------------------------------------------------------- #
# Rendering (B1, B3)
# --------------------------------------------------------------------------- #


def format_rate(rate: float) -> str:
    """Rates span 1e-5 .. 1e6; keep both ends readable."""
    return f"{rate:,.2f}" if rate >= 1 else f"{rate:.6g}"


def time_summary(config: LogConfig, resolved: ResolvedTime) -> str:
    """The B1 "what was derived" line, per config spec section 4.8."""
    origins = config.volume_origins()
    shape = [config.time.timezone, str(resolved.distribution)]
    if resolved.distribution is TimeDistribution.EVEN:
        shape.append(f"jitter {resolved.jitter:.0%}")
    else:
        shape.extend(
            f"{name} {value:g}"
            for name, value in sorted(resolved.distribution_params.items())
        )
    return (
        f"Time: {resolved.count:,} logs ({origins.get('total_logs', 'derived')}) "
        f"over {format_duration(resolved.duration)} "
        f"({origins.get('duration', 'derived')}) "
        f"at {format_rate(resolved.rate)} logs/s "
        f"({origins.get('rate', 'derived')}) from\n"
        f"      {resolved.start.isoformat()} to {resolved.end.isoformat()} "
        f"[{', '.join(shape)}]"
    )


def _render_value(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=False) if value else "{}"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def config_table(
    config: LogConfig,
    provenance: Optional[Provenance] = None,
    *,
    title: str = "Resolved configuration",
) -> Table:
    """Config summary; with an Origin column when provenance is known (B3)."""
    dumped = config.to_mapping()
    table = Table(title=title)
    table.add_column("Setting", style="cyan", no_wrap=True)
    table.add_column("Value", style="white", overflow="fold")
    if provenance is not None:
        table.add_column("Origin", style="magenta", no_wrap=True)

    for path in SUMMARY_PATHS:
        row = [".".join(path), _render_value(get_path(dumped, path))]
        if provenance is not None:
            row.append(provenance.origin(path))
        table.add_row(*row)
    return table


def warning_panel(warnings: Sequence[str], title: str) -> Panel:
    """Panel of advisories; ``Text`` so config text is never read as markup."""
    body = Text("\n".join(f"warning: {item}" for item in warnings))
    return Panel(body, title=title, border_style="yellow")


def show_warnings(warnings: Sequence[str]) -> None:
    if warnings:
        console.print(warning_panel(warnings, "Configuration warnings"))


def check_reproducibility(config: LogConfig) -> None:
    """C9: a seed without an anchored window is not reproducible."""
    if (
        config.seed is not None
        and config.time.start_time is None
        and config.time.end_time is None
    ):
        emit(f"warning: {UNANCHORED_SEED_WARNING}")


def format_performance_stats(stats: Mapping[str, Any]) -> str:
    return "\n".join(
        [
            f"Duration: {stats.get('duration_seconds', 0.0):.2f} seconds",
            f"Logs generated: {int(stats.get('total_logs_generated', 0)):,}",
            f"Logs per second: {stats.get('logs_per_second', 0.0):,.0f}",
            f"Peak memory: {stats.get('peak_memory_usage_mb', 0.0):.1f} MB",
            f"Peak CPU: {stats.get('peak_cpu_usage_percent', 0.0):.1f}%",
        ]
    )


# --------------------------------------------------------------------------- #
# Stats (B9)
# --------------------------------------------------------------------------- #


def output_files(config: LogConfig) -> List[str]:
    """Files this run may have written; ``["-"]`` for stdout."""
    path = config.output.file_path
    if path is None:
        return ["-"]
    files = [str(path)]
    for index in range(1, config.output.rotation_count + 1):
        rotated = path.with_name(f"{path.name}.{index}")
        if rotated.exists():
            files.append(str(rotated))
    return files


def bytes_written(config: LogConfig) -> int:
    """Measured output size; 0 for stdout, which we do not own."""
    if config.output.file_path is None:
        return 0
    total = 0
    for name in output_files(config):
        try:
            total += Path(name).stat().st_size
        except OSError:
            continue
    return total


def anomalies_injected(generator: LogGenerator, config: LogConfig) -> Optional[int]:
    """Number of injected anomalies, or ``None`` when nothing counted them.

    Preference order: a counter on the generator, then the label sidecar we
    just wrote. A wrong ``0`` would be worse than an absent key, so the key is
    omitted when neither source exists.
    """
    counted = getattr(generator, "anomalies_injected", None)
    if isinstance(counted, int):
        return counted

    if not config.anomaly_config.enabled:
        return 0

    labels_path = config.output.labels_path
    if labels_path is None:
        return None
    try:
        with open(labels_path, "r", encoding="utf-8") as handle:
            lines = sum(1 for line in handle if line.strip())
    except OSError as exc:
        diagnose(f"cannot count labels in {labels_path} ({exc.strerror})")
        return None
    header = 1 if config.output.labels_format == "csv" and lines else 0
    return max(0, lines - header)


def stats_payload(generator: LogGenerator, config: LogConfig) -> Dict[str, Any]:
    """Machine-readable stats for ``--stats-json``. Measured values only."""
    stats = generator.get_performance_stats()
    payload: Dict[str, Any] = {
        "total_logs_generated": int(stats.get("total_logs_generated", 0)),
        "duration_seconds": float(stats.get("duration_seconds", 0.0)),
        "logs_per_second": float(stats.get("logs_per_second", 0.0)),
        "peak_memory_usage_mb": float(stats.get("peak_memory_usage_mb", 0.0)),
        "peak_cpu_usage_percent": float(stats.get("peak_cpu_usage_percent", 0.0)),
        "bytes_written": bytes_written(config),
        "output_files": output_files(config),
    }
    injected = anomalies_injected(generator, config)
    if injected is not None:
        payload["anomalies_injected"] = injected
    return payload


def write_stats_json(target: str, payload: Mapping[str, Any]) -> None:
    """Write the stats payload to a path, or to stdout for ``-``."""
    text = json.dumps(payload, indent=2)
    if target == "-":
        click.echo(text)
        return
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    emit(f"stats written to {path}")


# --------------------------------------------------------------------------- #
# Errors (B6)
# --------------------------------------------------------------------------- #


def format_validation_error(exc: ValidationError) -> str:
    lines = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "<config>"
        message = str(error.get("msg", "invalid value"))
        for prefix in ("Value error, ", "Assertion failed, "):
            message = message.removeprefix(prefix)
        lines.append(f"  {location}: {message}")
    return "Configuration error:\n" + "\n".join(lines)


def fail(message: str, *, verbose: bool = False) -> None:
    """Print a real error to stderr and exit 1 (B6)."""
    console.print(Text(message), style="red")
    if verbose:
        import traceback

        trace = traceback.format_exc()
        if trace and "NoneType: None" not in trace:
            console.print(Text(trace))
    raise SystemExit(1)


def exit_broken_pipe() -> None:
    """``logforge generate | head`` is a normal way to stop, not a crash.

    The reader is gone, so stdout must be detached before interpreter shutdown
    tries to flush it (that flush is what prints "Exception ignored while
    flushing sys.stdout" and turns the exit code into 120). Exit 141, the
    conventional 128 + SIGPIPE.
    """
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass
    diagnose("output stream closed by the reader; stopping")
    raise SystemExit(141)


def handle_error(exc: BaseException, *, verbose: bool) -> None:
    """Map an exception onto a message and exit."""
    if isinstance(exc, BrokenPipeError):
        exit_broken_pipe()
    elif isinstance(exc, ValidationError):
        fail(format_validation_error(exc), verbose=verbose)
    elif isinstance(exc, FileExistsError):
        fail(f"Output error: {exc}", verbose=verbose)
    elif isinstance(exc, OSError):
        strerror = getattr(exc, "strerror", None) or str(exc)
        filename = getattr(exc, "filename", None)
        where = f" ({filename})" if filename else ""
        fail(f"Output error: {strerror}{where}", verbose=verbose)
    elif isinstance(exc, ValueError):
        fail(f"Configuration error: {exc}", verbose=verbose)
    else:
        fail(f"{type(exc).__name__}: {exc}", verbose=verbose)


# --------------------------------------------------------------------------- #
# Generation drivers
# --------------------------------------------------------------------------- #


def generate_with_progress(generator: LogGenerator, total: int) -> None:
    """Generate with a stderr progress bar; never generate twice (B7)."""
    try:
        progress = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TextColumn("•"),
            TextColumn("[progress.completed]{task.completed:,}/{task.total:,}"),
            TextColumn("•"),
            TimeRemainingColumn(),
            console=console.console,
            transient=False,
            # Rich replaces sys.stdout while a bar is live so that prints land
            # above it. Our console is stderr, so that would siphon the log
            # stream itself onto stderr. B7 requires the opposite.
            redirect_stdout=False,
            redirect_stderr=False,
        )
    except Exception as exc:  # noqa: BLE001 - no terminal, odd stream
        diagnose(f"progress display unavailable ({exc!r}); generating without it")
        generator.generate()
        return

    broken = False

    with progress:
        task = progress.add_task("Generating logs...", total=total)

        def progress_callback(fraction: float, logs_generated: int) -> None:
            nonlocal broken
            if broken:
                return
            try:
                progress.update(task, completed=logs_generated)
            except Exception as exc:  # noqa: BLE001 - keep generating
                broken = True
                diagnose(f"progress update failed ({exc!r}); continuing quietly")
            generator.performance_monitor.log_progress(logs_generated)

        generator.generate(progress_callback)


def run_generation(config: LogConfig, *, show_progress: bool) -> LogGenerator:
    """Build the generator (one ``resolve_time``) and run it."""
    generator = LogGenerator(config)
    show_warnings(generator.validate_config())
    if show_progress:
        generate_with_progress(generator, config.total_logs)
    else:
        generator.generate()
    return generator


def run_benchmark_mode(config: LogConfig, *, show_progress: bool) -> LogGenerator:
    """``generate --benchmark``: a measured estimate, no invented target (A10)."""
    generator = LogGenerator(config)
    show_warnings(generator.validate_config())
    emit(f"estimated time: {generator.estimate_generation_time():.2f}s (measured)")
    if show_progress:
        generate_with_progress(generator, config.total_logs)
    else:
        generator.generate()
    return generator


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


@click.group()
# Explicit version + package_name: a bare version_option() resolves from the
# installed distribution's metadata, which is stale in an editable checkout
# until the next `pip install -e .`. Reading __about__ means `--version` always
# reports the version of the code actually running.
@click.version_option(__version__, package_name='logforge')
@click.option('--verbose', '-v', is_flag=True, help='Enable verbose output')
@click.pass_context
def cli(ctx: click.Context, verbose: bool) -> None:
    """LogForge - High-performance log generator for testing and simulation."""
    ctx.ensure_object(dict)
    ctx.obj['verbose'] = verbose


@cli.command()
@click.option('--count', '-c', type=click.IntRange(min=1), help='Number of logs [1000]')
@click.option(
    '--format',
    '-f',
    callback=validate_format,
    help='Log format (standard, json, apache_common, ...) [standard]',
)
@click.option('--output', '-o', help='Output file path [stdout]')
@click.option(
    '--start-time',
    callback=parse_datetime_option,
    help='Window start, ISO-8601 (pins the window; see --seed)',
)
@click.option(
    '--end-time',
    callback=parse_datetime_option,
    help='Window end, ISO-8601 [now]',
)
@click.option(
    '--duration',
    callback=parse_duration_option,
    help="Window length: 30s, 15m, 2h, 7d, 1w, 1d12h, PT30M [1d]",
)
@click.option(
    '--rate',
    callback=parse_rate_option,
    help="Logs per second: '500' or '<n>/<s|m|h|d>'",
)
@click.option(
    '--distribution',
    type=click.Choice([item.value for item in TimeDistribution]),
    help='Timestamp distribution inside the window [even]',
)
@click.option(
    '--timezone',
    callback=parse_timezone_option,
    help="'UTC', 'local', an IANA name, or '+05:30' [UTC]",
)
@click.option(
    '--jitter',
    type=click.FloatRange(0.0, 1.0),
    help='Timestamp jitter, distribution=even only [0.1]',
)
@click.option(
    '--interval',
    hidden=True,
    is_flag=False,
    flag_value='',
    default=None,
    expose_value=False,
    is_eager=True,
    callback=removed_interval,
    help='Removed; use --rate.',
)
@click.option(
    '--batch-size', type=click.IntRange(min=1), help='Batch size for writing [10000]'
)
@click.option('--workers', type=click.IntRange(min=1), help='Worker processes [auto]')
@click.option(
    '--compression',
    type=click.Choice(['gzip', 'bz2', 'lzma']),
    help='Compression codec (requires --output)',
)
@click.option(
    '--format-option',
    multiple=True,
    callback=parse_format_option,
    help='Formatter option as key=value (repeatable); value parsed as JSON',
)
@click.option(
    '--format-options',
    callback=parse_json_object,
    help='Formatter options as one JSON object',
)
@click.option('--template', help='Template for -f custom (sugar for format_options)')
@click.option('--force', is_flag=True, help='Overwrite an existing output file')
@click.option('--append', is_flag=True, help='Append to an existing output file')
@click.option('--max-file-size', help="Rotate above this size, e.g. '100MB'")
@click.option(
    '--rotation-count', type=click.IntRange(min=1), help='Rotated files to keep [5]'
)
@click.option('--labels-out', help='Write an anomaly label sidecar to this path')
@click.option(
    '--labels-format',
    type=click.Choice(['jsonl', 'csv']),
    help='Label sidecar format [jsonl]',
)
@click.option(
    '--annotate', is_flag=True, default=None, help='Add in-line anomaly annotations'
)
@click.option('--config', help='Configuration file path (JSON or YAML)')
@click.option(
    '--config-format',
    type=click.Choice(['json', 'yaml']),
    help='Config file format when the extension is ambiguous',
)
@click.option(
    '--level-dist', callback=parse_json_object, help='Level weights as a JSON object'
)
@click.option(
    '--message-templates', callback=parse_json_file, help='Message templates JSON file'
)
@click.option(
    '--custom-fields', callback=parse_json_object, help='Custom fields as a JSON object'
)
@click.option('--seed', type=int, help='Random seed for deterministic generation')
@click.option(
    '--anomalies', is_flag=True, default=None, help='Enable anomaly injection'
)
@click.option(
    '--anomaly-rate', type=click.FloatRange(0.0, 1.0), help='Base anomaly rate'
)
@click.option('--anomaly-config', help='Anomaly configuration JSON file')
@click.option('--no-progress', is_flag=True, help='Disable the progress bar')
@click.option('--quiet', '-q', is_flag=True, help='Suppress progress and stats')
@click.option('--stats-json', help="Write performance stats as JSON ('-' for stdout)")
@click.option(
    '--dry-run', is_flag=True, help='Resolve and show the config, generate nothing'
)
@click.option(
    '--print-config', is_flag=True, help='Print the resolved config as JSON and exit'
)
@click.option(
    '--benchmark',
    is_flag=True,
    help='Measure generation (defaults output to os.devnull)',
)
@click.option('--validate-only', is_flag=True, help='Only validate the configuration')
@click.pass_context
def generate(ctx: click.Context, /, **params: Any) -> None:
    """Generate logs.

    Precedence is defaults < --config file < flags you actually typed, resolved
    with click's ParameterSource, so `--config cfg.json -c 1000` yields 1000
    even when the file says something else.
    """
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    try:
        config, provenance = build_config(ctx)
        _run_generate(ctx, config, provenance, verbose=verbose)
    except (click.ClickException, click.exceptions.Exit, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001 - one honest error path (B6)
        handle_error(exc, verbose=verbose)


def _report_only(ctx: click.Context, config: LogConfig, provenance: Provenance) -> bool:
    """Handle the non-generating modes. True when nothing should be generated."""
    params = ctx.params
    wants_report = bool(
        params.get("print_config")
        or params.get("dry_run")
        or params.get("validate_only")
    )
    if not wants_report:
        return False

    # Nothing will generate, so the CLI owns the single resolve_time() call.
    resolved = config.resolve_time()
    show_warnings(config.config_warnings())
    check_reproducibility(config)
    emit(time_summary(config, resolved))

    if params.get("print_config"):
        payload = {
            "config": config.to_mapping(),
            "origins": provenance.as_map(config.to_mapping()),
        }
        click.echo(json.dumps(payload, indent=2))
    if params.get("dry_run"):
        console.print(
            config_table(config, provenance, title="Resolved configuration (dry run)")
        )
    if params.get("validate_only"):
        emit("configuration is valid")
    return True


def _run_generate(
    ctx: click.Context,
    config: LogConfig,
    provenance: Provenance,
    *,
    verbose: bool,
) -> None:
    """Everything after the single ``LogConfig.from_mapping`` call."""
    params = ctx.params
    quiet = bool(params.get("quiet"))

    if _report_only(ctx, config, provenance):
        return

    # --quiet silences progress and the stats panel (B9), not warnings: a
    # non-reproducible seeded run is something the user needs to hear about.
    check_reproducibility(config)

    show_progress = not (quiet or params.get("no_progress"))
    if params.get("benchmark"):
        generator = run_benchmark_mode(config, show_progress=show_progress)
    else:
        generator = run_generation(config, show_progress=show_progress)

    # B1: the summary reads the generator's window; it is never re-resolved.
    if verbose or params.get("benchmark"):
        emit(time_summary(config, generator.resolved_time))
        console.print(config_table(config, provenance))

    if not quiet:
        console.print(
            Panel(
                Text(format_performance_stats(generator.get_performance_stats())),
                title="Performance statistics",
                border_style="green",
            )
        )

    stats_target = params.get("stats_json")
    if stats_target:
        write_stats_json(stats_target, stats_payload(generator, config))


@cli.command()
@click.option(
    '--format',
    '-f',
    callback=validate_format,
    help='Log format to preview [standard]',
)
@click.option(
    '--count', '-c', type=click.IntRange(min=1), default=5, help='Sample lines'
)
@click.option('--seed', type=int, help='Random seed')
@click.option('--start-time', callback=parse_datetime_option, help='Window start')
@click.option('--end-time', callback=parse_datetime_option, help='Window end')
@click.option('--duration', callback=parse_duration_option, help='Window length')
@click.option(
    '--format-option',
    multiple=True,
    callback=parse_format_option,
    help='Formatter option as key=value (repeatable)',
)
@click.option(
    '--format-options', callback=parse_json_object, help='Formatter options as JSON'
)
@click.option('--template', help='Template for -f custom')
@click.option('--config', help='Configuration file path (JSON or YAML)')
@click.option(
    '--config-format', type=click.Choice(['json', 'yaml']), help='Config file format'
)
@click.pass_context
def preview(ctx: click.Context, /, **params: Any) -> None:
    """Print a handful of sample lines for a format (B2).

    Sample lines go to stdout, so `logforge preview -f nginx | less` works.
    """
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    try:
        layers = build_layers(ctx)
        set_path(layers.merged, ("total_logs",), int(params["count"]))
        set_path(layers.merged, ("output", "file_path"), None)
        config = LogConfig.from_mapping(layers.merged)
        for line in sample_lines(config):
            click.echo(line)
    except (click.ClickException, click.exceptions.Exit, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001
        handle_error(exc, verbose=verbose)


def sample_lines(config: LogConfig) -> List[str]:
    """Formatted sample lines for ``config``, header row included."""
    generator = LogGenerator(config)
    lines: List[str] = []
    headers = generator.formatter.get_headers()
    if headers:
        lines.append(headers)
    for record in generator.generate_batch(config.total_logs):
        lines.append(generator.formatter.format(record))
    return lines


def format_sample(log_format: LogFormat) -> str:
    """One deterministic sample line for the ``list-formats`` table (B2)."""
    options: Dict[str, Any] = {}
    if log_format is LogFormat.CUSTOM:
        options["template"] = SAMPLE_TEMPLATE
    try:
        config = LogConfig.from_mapping(
            {
                "total_logs": 1,
                "seed": SAMPLE_SEED,
                "time": {"start_time": SAMPLE_START, "duration": "1s"},
                "output": {"format": log_format.value, "format_options": options},
            }
        )
        return sample_lines(config)[-1]
    except Exception as exc:  # noqa: BLE001 - one bad format must not kill the table
        diagnose(f"could not build a {log_format.value} sample: {exc!r}")
        return f"<unavailable: {exc}>"


@cli.command()
@click.option('--samples/--no-samples', default=True, help='Include a sample line')
def list_formats(samples: bool) -> None:
    """List available log formats, with a sample line each (B2)."""
    table = Table(title="Available log formats")
    table.add_column("Format", style="cyan", no_wrap=True)
    table.add_column("Description", style="white")
    if samples:
        table.add_column("Sample", style="green", overflow="fold")

    for log_format in LogFormat:
        row = [log_format.value, FORMAT_DESCRIPTIONS.get(log_format, "")]
        if samples:
            row.append(format_sample(log_format))
        table.add_row(*row)

    console.print(table)


@cli.command()
@click.argument('shell', type=click.Choice(['bash', 'zsh', 'fish']))
def completion(shell: str) -> None:
    """Print a shell completion script (B10).

    Install with, for example:

        logforge completion zsh > ~/.logforge-complete.zsh
        echo 'source ~/.logforge-complete.zsh' >> ~/.zshrc
    """
    completion_class = get_completion_class(shell)
    if completion_class is None:  # pragma: no cover - Click ships all three
        raise click.ClickException(f"Click has no completion support for {shell}.")
    generator = completion_class(cli, {}, "logforge", "_LOGFORGE_COMPLETE")
    click.echo(generator.source())


@cli.command()
@click.option('--count', '-c', type=click.IntRange(min=1), default=1_000_000)
@click.option('--format', '-f', callback=validate_format, default='standard')
@click.option('--iterations', '-i', type=click.IntRange(min=1), default=3)
@click.option('--workers', type=click.IntRange(min=1), help='Worker processes')
@click.option('--seed', type=int, help='Random seed')
@click.option('--output', help='Save benchmark results as JSON')
@click.option('--log-output', help=f'Log output path [{os.devnull}]')
@click.option(
    '--target-rate',
    type=click.FloatRange(min=0.0, min_open=True),
    help='Compare the measured rate against this many logs/second',
)
@click.pass_context
def benchmark(ctx: click.Context, /, **params: Any) -> None:
    """Run generation benchmarks (stats on stderr, B7)."""
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    mapping: _JSONMap = {
        "total_logs": params["count"],
        "output": {
            "format": params["format"],
            "file_path": params.get("log_output") or os.devnull,
            "if_exists": IfExists.OVERWRITE.value,
        },
    }
    if params.get("workers"):
        mapping["performance"] = {"workers": params["workers"]}
    if params.get("seed") is not None:
        mapping["seed"] = params["seed"]

    try:
        config = LogConfig.from_mapping(mapping)
        emit(f"running benchmark with {config.total_logs:,} logs...")
        results = BenchmarkRunner.run_generation_benchmark(config, params["iterations"])
    except (click.ClickException, click.exceptions.Exit, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001
        handle_error(exc, verbose=verbose)
        return

    console.print(
        Panel(
            Text(BenchmarkRunner.format_benchmark_results(results)),
            title="Benchmark results",
            border_style="green",
        )
    )

    # A10/M4: no hardcoded target. Grade only against a number the user chose.
    target = params.get("target_rate")
    if target:
        measured = float(results.get("avg_logs_per_second", 0.0))
        emit(f"{measured / target:.1%} of the --target-rate {target:,.0f} logs/s")

    if params.get("output"):
        destination = Path(params["output"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(results, indent=2, default=str) + "\n", encoding="utf-8"
        )
        emit(f"results saved to {destination}")


#: The handful of keys a new user actually edits (B4).
SLIM_CONFIG_KEYS: Tuple[_Path, ...] = (
    ("total_logs",),
    ("seed",),
    ("time", "duration"),
    ("output", "format"),
    ("output", "file_path"),
)


@cli.command()
@click.option(
    '--output',
    '-o',
    default='logforge-config.json',
    show_default=True,
    help='Output configuration file path',
)
@click.option('--format', '-f', callback=validate_format, default='standard')
@click.option('--count', '-c', type=click.IntRange(min=1), default=1000)
@click.option('--duration', callback=parse_duration_option, default='1d')
@click.option('--seed', type=int, help='Seed to record in the config')
@click.option('--full', is_flag=True, help='Write every field, not just the essentials')
@click.option(
    '--config-format', type=click.Choice(['json', 'yaml']), help='Output file format'
)
@click.option('--force', is_flag=True, help='Overwrite an existing file')
@click.pass_context
def init_config(ctx: click.Context, /, **params: Any) -> None:
    """Write a starter configuration file (B4: slim by default)."""
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    path = Path(params["output"])
    if path.exists() and not params["force"]:
        raise click.ClickException(
            f"'{path}' already exists; pass --force to overwrite it."
        )

    slim: _JSONMap = {}
    values = {
        ("total_logs",): params["count"],
        ("seed",): params.get("seed"),
        ("time", "duration"): params["duration"],
        ("output", "format"): params["format"],
        ("output", "file_path"): None,
    }
    for key in SLIM_CONFIG_KEYS:
        set_path(slim, key, values[key])

    try:
        config = LogConfig.from_mapping(slim)
        file_format = _config_format(params.get("config_format")) or (
            _infer_config_format(path)
        )
        if params["full"]:
            config.to_file(path, format=file_format)
        else:
            write_mapping(path, slim, file_format)
    except (click.ClickException, click.exceptions.Exit, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001
        handle_error(exc, verbose=verbose)
        return

    shape = "full" if params["full"] else "slim"
    emit(f"{shape} configuration written to {path}")


def write_mapping(path: Path, mapping: Mapping[str, Any], file_format: str) -> None:
    """Write a raw mapping as JSON or YAML."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        if file_format == "json":
            json.dump(mapping, handle, indent=2, sort_keys=False)
            handle.write("\n")
        else:
            yaml.safe_dump(
                dict(mapping), handle, sort_keys=False, default_flow_style=False
            )


@cli.command()
@click.argument('config_file')
@click.option(
    '--config-format', type=click.Choice(['json', 'yaml']), help='Config file format'
)
@click.pass_context
def validate_config(
    ctx: click.Context, config_file: str, config_format: Optional[str]
) -> None:
    """Validate a configuration file and show what it resolves to."""
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    try:
        # Same reader as ``generate --config`` (C6), so a ``--print-config``
        # envelope and a bare ``level_distribution`` validate here too.
        mapping = load_config_mapping(config_file, config_format, "'CONFIG_FILE'")
        config = LogConfig.from_mapping(mapping)
        resolved = config.resolve_time()
    except (click.ClickException, click.exceptions.Exit, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001
        handle_error(exc, verbose=verbose)
        return

    show_warnings(config.config_warnings())
    check_reproducibility(config)
    emit(time_summary(config, resolved))
    console.print(config_table(config))
    emit("configuration is valid")


@cli.command()
@click.argument('log_file', type=click.Path(exists=True, dir_okay=False))
@click.option(
    '--lines', '-n', type=click.IntRange(min=1), default=10, help='Lines to sample'
)
@click.pass_context
def analyze(ctx: click.Context, log_file: str, lines: int) -> None:
    """Summarize the first N lines of a log file (#18: no phantom lines)."""
    verbose = bool(ctx.obj.get('verbose')) if ctx.obj else False
    try:
        sample = read_sample(Path(log_file), lines)
    except OSError as exc:
        fail(f"Cannot read '{log_file}': {exc.strerror or exc}", verbose=verbose)
        return

    if not sample:
        emit(f"{log_file} is empty")
        return

    lengths = [len(line) for line in sample]
    table = Table(title=f"Sample of {log_file}")
    table.add_column("Metric", style="cyan", no_wrap=True)
    table.add_column("Value", style="white", overflow="fold")
    table.add_row("Lines read", f"{len(sample):,}")
    table.add_row("Blank lines", f"{sum(1 for line in sample if not line.strip()):,}")
    table.add_row("Average line length", f"{sum(lengths) / len(lengths):.1f}")
    table.add_row("Shortest / longest", f"{min(lengths)} / {max(lengths)}")
    table.add_row("First line", sample[0])
    console.print(table)


def read_sample(path: Path, limit: int) -> List[str]:
    """Read at most ``limit`` real lines; EOF does not pad with empties (#18)."""
    sample: List[str] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            sample.append(line.rstrip("\n").rstrip("\r"))
            if len(sample) >= limit:
                break
    return sample


def main() -> None:
    """Main entry point."""
    cli()


if __name__ == '__main__':
    main()
