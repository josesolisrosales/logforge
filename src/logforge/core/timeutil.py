"""Time parsing, timezone resolution, and the resolved time model.

This module is the single home for duration parsing (previously duplicated in
``generators/anomalies.py`` and ``cli.py``), timezone resolution, and the
:class:`ResolvedTime` value object that describes one concrete generation
window.

Nothing here touches the clock at import time: :func:`resolve_timezone`
resolves ``"local"`` when it is called, and the window itself is only resolved
by :meth:`logforge.core.config.LogConfig.resolve_time`, which takes an
injectable ``now``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from datetime import tzinfo
from enum import StrEnum
from typing import Annotated, Any, Dict, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, PlainSerializer, TypeAdapter

DEFAULT_DURATION: Final[timedelta] = timedelta(days=1)
DEFAULT_TOTAL_LOGS: Final[int] = 1000
DEFAULT_TIMEZONE: Final[str] = "UTC"

_DURATION_RE = re.compile(
    r'^\s*(?P<sign>[+-])?\s*(?:(?P<w>\d+(?:\.\d+)?)w)?\s*(?:(?P<d>\d+(?:\.\d+)?)d)?\s*'
    r'(?:(?P<h>\d+(?:\.\d+)?)h)?\s*(?:(?P<m>\d+(?:\.\d+)?)m)?\s*'
    r'(?:(?P<s>\d+(?:\.\d+)?)s)?\s*$',
    re.IGNORECASE,
)
_OFFSET_RE = re.compile(r'^(?P<sign>[+-])(?P<hh>\d{2}):?(?P<mm>\d{2})$')

_DURATION_ERROR = (
    "Invalid duration '{value}'. Use a compact form like '30s', '15m', '2h', "
    "'7d', '1w', '1d12h', or ISO-8601 like 'PT30M'."
)
_TIMEZONE_ERROR = (
    "Unknown timezone '{name}'. Use 'UTC', 'local', an IANA name like "
    "'America/New_York', or a fixed offset like '+05:30'."
)

_UNIT_SECONDS: Final[Dict[str, float]] = {
    "w": 604800.0,
    "d": 86400.0,
    "h": 3600.0,
    "m": 60.0,
    "s": 1.0,
}

_timedelta_adapter: TypeAdapter[timedelta] = TypeAdapter(timedelta)


def parse_duration(value: Any) -> timedelta:
    """Parse a duration into a :class:`datetime.timedelta`.

    Accepted, in order: a ``timedelta`` (returned unchanged), a number of
    seconds, a compact string such as ``"30s"``, ``"15m"``, ``"2h"``,
    ``"7d"``, ``"1w"``, ``"1d12h30m"`` or ``"1.5h"``, and finally anything
    pydantic understands for ``timedelta`` (ISO-8601 ``"PT30M"``,
    ``"HH:MM:SS"``).

    Raises:
        ValueError: for every other input, including ``""``.
    """
    if isinstance(value, timedelta):
        return value
    if isinstance(value, bool):
        raise ValueError(_DURATION_ERROR.format(value=value))
    if isinstance(value, (int, float)):
        return timedelta(seconds=float(value))
    if not isinstance(value, str):
        raise ValueError(_DURATION_ERROR.format(value=value))

    text = value.strip()
    if not text:
        raise ValueError(_DURATION_ERROR.format(value=value))

    try:
        return timedelta(seconds=float(text))
    except ValueError:
        pass

    match = _DURATION_RE.match(text)
    if match is not None:
        groups = match.groupdict()
        sign = -1.0 if groups.pop("sign") == "-" else 1.0
        if any(raw is not None for raw in groups.values()):
            seconds = sum(
                float(raw) * _UNIT_SECONDS[unit]
                for unit, raw in groups.items()
                if raw is not None
            )
            return timedelta(seconds=sign * seconds)

    try:
        return _timedelta_adapter.validate_python(text)
    except Exception as exc:  # pydantic ValidationError, ValueError, ...
        raise ValueError(_DURATION_ERROR.format(value=value)) from exc


def format_duration(value: timedelta) -> str:
    """Render a ``timedelta`` compactly and losslessly.

    ``timedelta(days=1)`` -> ``"1d"``, ``timedelta(seconds=90)`` -> ``"1m30s"``,
    ``timedelta(0)`` -> ``"0s"``. Sub-second precision falls back to a plain
    fractional-seconds form. The result always round-trips through
    :func:`parse_duration`.
    """
    total = value.total_seconds()
    sign = "-" if total < 0 else ""
    total = abs(total)

    if total != int(total):
        return f"{sign}{total}s"

    remaining = int(total)
    if remaining == 0:
        return "0s"

    parts = []
    for unit in ("w", "d", "h", "m", "s"):
        unit_seconds = int(_UNIT_SECONDS[unit])
        count, remaining = divmod(remaining, unit_seconds)
        if count:
            parts.append(f"{count}{unit}")
    return sign + "".join(parts)


def resolve_timezone(name: str) -> tzinfo:
    """Resolve a timezone name into a concrete :class:`~datetime.tzinfo`.

    Accepts ``"UTC"`` (case-insensitive), ``"local"`` (the system zone, read at
    call time), an IANA name such as ``"America/New_York"``, or a fixed offset
    such as ``"+05:30"`` / ``"-0800"``.

    Raises:
        ValueError: if the name cannot be resolved.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError(_TIMEZONE_ERROR.format(name=name))

    text = name.strip()
    lowered = text.lower()
    if lowered == "utc":
        return dt_timezone.utc
    if lowered == "local":
        local = datetime.now().astimezone().tzinfo
        if local is None:  # pragma: no cover - astimezone() always sets tzinfo
            return dt_timezone.utc
        return local

    offset_match = _OFFSET_RE.match(text)
    if offset_match is not None:
        hours = int(offset_match.group("hh"))
        minutes = int(offset_match.group("mm"))
        delta = timedelta(hours=hours, minutes=minutes)
        if offset_match.group("sign") == "-":
            delta = -delta
        try:
            return dt_timezone(delta)
        except ValueError as exc:
            raise ValueError(_TIMEZONE_ERROR.format(name=name)) from exc

    try:
        return ZoneInfo(text)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError) as exc:
        raise ValueError(_TIMEZONE_ERROR.format(name=name)) from exc


#: Pydantic field type for every duration-valued config field.
Duration = Annotated[
    timedelta,
    BeforeValidator(parse_duration),
    PlainSerializer(format_duration, return_type=str, when_used="json"),
]


class TimeDistribution(StrEnum):
    """How the ``total_logs`` timestamps are placed inside the window."""

    EVEN = "even"
    UNIFORM = "uniform"
    NORMAL = "normal"
    EXPONENTIAL = "exponential"


@dataclass(frozen=True, slots=True)
class ResolvedTime:
    """The fully resolved generation window.

    Produced exactly once per run by
    :meth:`logforge.core.config.LogConfig.resolve_time` and threaded into every
    component that needs the window. No component resolves the window again.
    """

    start: datetime
    end: datetime
    duration: timedelta
    count: int
    rate: float
    distribution: TimeDistribution
    distribution_params: Dict[str, float]
    jitter: float
    tz: tzinfo


__all__ = [
    "DEFAULT_DURATION",
    "DEFAULT_TIMEZONE",
    "DEFAULT_TOTAL_LOGS",
    "Duration",
    "ResolvedTime",
    "TimeDistribution",
    "format_duration",
    "parse_duration",
    "resolve_timezone",
]
