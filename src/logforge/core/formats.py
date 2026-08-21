"""Log format definitions and formatters.

Import direction is strictly ``config -> formats``: this module must never import
:mod:`logforge.core.config`.

Every formatter reads the canonical record vocabulary:

* all records: ``timestamp`` (timezone-aware ``datetime``), ``level``, ``message``
* web/access records: ``host``, ``ident``, ``authuser``, ``method``, ``path``,
  ``protocol``, ``request``, ``status``, ``size``, ``referer``, ``user_agent``,
  ``response_time``
* syslog records: ``hostname``, ``facility``, ``process``, ``pid``

The legacy aliases (``remote_addr``, ``remote_user``, ``body_bytes_sent``,
``http_referer``, ``http_user_agent``, ``status_code``, ``response_size``) are gone.
"""

import csv as csv_module
import enum
import io
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import (
    Any,
    Callable,
    ClassVar,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Type,
    Union,
)

import orjson


class LogFormat(enum.StrEnum):
    """Supported log formats."""

    STANDARD = "standard"
    JSON = "json"
    APACHE_COMMON = "apache_common"
    APACHE_COMBINED = "apache_combined"
    NGINX = "nginx"
    SYSLOG = "syslog"
    CSV = "csv"
    LOGFMT = "logfmt"
    GELF = "gelf"
    CEF = "cef"
    CUSTOM = "custom"


# --------------------------------------------------------------------------- #
# Formatter option specifications (consumed by core.config for validation)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class FormatOption:
    """Declarative description of a single ``output.format_options`` key."""

    name: str
    type: type
    default: Any = None
    required: bool = False
    description: str = ""
    example: Any = None
    validate: Optional[Callable[[Any], None]] = None


def _validate_facility(value: Any) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"syslog facility must be an integer, got {value!r}.")
    if not 0 <= value <= 23:
        raise ValueError(f"syslog facility must be in 0..23, got {value}.")


def _validate_delimiter(value: Any) -> None:
    if not isinstance(value, str) or len(value) != 1:
        raise ValueError(f"csv delimiter must be a single character, got {value!r}.")


def _validate_fields(value: Any) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("csv fields must be a non-empty list of field names.")
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                f"csv fields entries must be non-empty strings, got {item!r}."
            )


def _validate_non_empty_str(value: Any) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"value must be a non-empty string, got {value!r}.")


def _validate_template(value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            "custom format template must be a non-empty string, "
            'for example "{timestamp} [{level}] {message}".'
        )


#: Canonical field list used by the CSV formatter when ``fields`` is not given.
DEFAULT_CSV_FIELDS: List[str] = ["timestamp", "level", "message"]

DEFAULT_SYSLOG_FACILITY = 16
DEFAULT_SYSLOG_HOSTNAME = "localhost"

DEFAULT_TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"

FORMAT_OPTION_SPECS: Dict[LogFormat, Dict[str, FormatOption]] = {
    LogFormat.STANDARD: {
        "timestamp_format": FormatOption(
            name="timestamp_format",
            type=str,
            default=DEFAULT_TIMESTAMP_FORMAT,
            description="strftime pattern used for the timestamp column.",
            example="%Y-%m-%dT%H:%M:%S%z",
            validate=_validate_non_empty_str,
        ),
    },
    LogFormat.JSON: {
        "pretty": FormatOption(
            name="pretty",
            type=bool,
            default=False,
            description="Indent each record over multiple lines.",
            example=True,
        ),
    },
    LogFormat.APACHE_COMMON: {},
    LogFormat.APACHE_COMBINED: {},
    LogFormat.NGINX: {},
    LogFormat.SYSLOG: {
        "facility": FormatOption(
            name="facility",
            type=int,
            default=DEFAULT_SYSLOG_FACILITY,
            description=(
                "Syslog facility (0..23). Setting it pins every line; left "
                "unset, each record's own facility is used."
            ),
            example=16,
            validate=_validate_facility,
        ),
        "hostname": FormatOption(
            name="hostname",
            type=str,
            default=DEFAULT_SYSLOG_HOSTNAME,
            description=(
                "Hostname. Setting it pins every line to one host; left unset, "
                "each record's own hostname is used."
            ),
            example="web-01",
            validate=_validate_non_empty_str,
        ),
    },
    LogFormat.CSV: {
        "fields": FormatOption(
            name="fields",
            type=list,
            default=list(DEFAULT_CSV_FIELDS),
            description="Record fields to emit, in order; also the header row.",
            example=["timestamp", "level", "host", "status", "message"],
            validate=_validate_fields,
        ),
        "delimiter": FormatOption(
            name="delimiter",
            type=str,
            default=",",
            description="Single-character column delimiter.",
            example=";",
            validate=_validate_delimiter,
        ),
    },
    LogFormat.LOGFMT: {},
    LogFormat.GELF: {
        "host": FormatOption(
            name="host",
            type=str,
            default="localhost",
            description="Value of the GELF 'host' field (the emitting host).",
            example="web-01",
            validate=_validate_non_empty_str,
        ),
        "version": FormatOption(
            name="version",
            type=str,
            default="1.1",
            description="GELF spec version.",
            example="1.1",
            validate=_validate_non_empty_str,
        ),
    },
    LogFormat.CEF: {
        "device_vendor": FormatOption(
            name="device_vendor",
            type=str,
            default="LogForge",
            description="CEF header field 2.",
            example="ACME",
            validate=_validate_non_empty_str,
        ),
        "device_product": FormatOption(
            name="device_product",
            type=str,
            default="LogGenerator",
            description="CEF header field 3.",
            example="WAF",
            validate=_validate_non_empty_str,
        ),
        "device_version": FormatOption(
            name="device_version",
            type=str,
            default="1.0",
            description="CEF header field 4.",
            example="2.3",
            validate=_validate_non_empty_str,
        ),
        "signature_id": FormatOption(
            name="signature_id",
            type=str,
            default="0",
            description="CEF header field 5; also drives the Name label.",
            example="100",
            validate=_validate_non_empty_str,
        ),
    },
    LogFormat.CUSTOM: {
        "template": FormatOption(
            name="template",
            type=str,
            required=True,
            description="str.format template rendered against the record.",
            example="{timestamp} [{level}] {message}",
            validate=_validate_template,
        ),
    },
}


# --------------------------------------------------------------------------- #
# Shared rendering helpers
# --------------------------------------------------------------------------- #

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_SYSLOG_SEVERITY = {
    "EMERGENCY": 0,
    "EMERG": 0,
    "ALERT": 1,
    "CRITICAL": 2,
    "CRIT": 2,
    "FATAL": 2,
    "ERROR": 3,
    "ERR": 3,
    "WARNING": 4,
    "WARN": 4,
    "NOTICE": 5,
    "INFO": 6,
    "INFORMATIONAL": 6,
    "DEBUG": 7,
    "TRACE": 7,
}

_CEF_SEVERITY = {
    "TRACE": 1,
    "DEBUG": 1,
    "INFO": 3,
    "INFORMATIONAL": 3,
    "NOTICE": 4,
    "WARN": 6,
    "WARNING": 6,
    "ERROR": 8,
    "ERR": 8,
    "CRITICAL": 10,
    "CRIT": 10,
    "FATAL": 10,
    "EMERGENCY": 10,
    "ALERT": 10,
}


def _level(log_entry: Mapping[str, Any]) -> str:
    """Normalized level name."""
    return str(log_entry.get("level", "INFO")).upper()


def _require_datetime(log_entry: Mapping[str, Any]) -> Any:
    """Return the record timestamp.

    Timestamps are always timezone-aware ``datetime`` objects in generated
    records; a string is passed through untouched for callers that hand-build
    records. A missing timestamp is an error - formatters never invent one.
    """
    if "timestamp" not in log_entry:
        raise ValueError("log record has no 'timestamp' field")
    return log_entry["timestamp"]


def _utc_offset(value: datetime) -> str:
    """``+HHMM`` offset for an aware datetime; ``+0000`` for a naive one."""
    offset = value.utcoffset()
    if offset is None:
        return "+0000"
    total = int(offset.total_seconds())
    sign = "-" if total < 0 else "+"
    hours, remainder = divmod(abs(total), 3600)
    return f"{sign}{hours:02d}{remainder // 60:02d}"


def _clf_timestamp(value: Any) -> str:
    """``[19/Aug/2026:11:32:22 +0000]`` - locale independent, no trailing space."""
    if isinstance(value, datetime):
        return (
            f"[{value.day:02d}/{_MONTHS[value.month - 1]}/{value.year:04d}"
            f":{value:%H:%M:%S} {_utc_offset(value)}]"
        )
    return f"[{value}]"


def _rfc3164_timestamp(value: Any) -> str:
    """``Sep  3 01:02:03`` - space padded day, built manually (no ``%e``)."""
    if isinstance(value, datetime):
        return f"{_MONTHS[value.month - 1]} {value.day:2d} {value:%H:%M:%S}"
    return str(value)


def _epoch_seconds(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).timestamp()
        except ValueError:
            return value
    return value


def _json_compact(value: Any) -> str:
    """Compact JSON rendering - never a Python ``repr``."""
    try:
        return orjson.dumps(value, default=str).decode("utf-8")
    except TypeError:
        return json.dumps(value, default=str, separators=(",", ":"))


def _scalar(value: Any) -> str:
    """Render any record value as a flat string (never a Python ``repr``)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (int, float, str)):
        return str(value)
    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        return _json_compact(
            list(value) if isinstance(value, (set, frozenset)) else value
        )
    return str(value)


def _gelf_scalar(value: Any) -> Any:
    """GELF additional field value: scalars only, never a nested object."""
    if isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return _json_compact(value)


def _no_space(value: Any, fallback: str) -> str:
    """Collapse whitespace so a single-token field stays a single token."""
    text = "-".join(str(value).split())
    return text or fallback


def _request_line(log_entry: Mapping[str, Any]) -> str:
    """The canonical ``request`` field, or one rebuilt from its parts."""
    request = log_entry.get("request")
    if request:
        return str(request)
    method = str(log_entry.get("method", "GET"))
    path = str(log_entry.get("path", "/"))
    protocol = str(log_entry.get("protocol", "HTTP/1.1"))
    return f"{method} {path} {protocol}"


class BaseFormatter(ABC):
    """Base class for log formatters."""

    @abstractmethod
    def format(self, log_entry: Dict[str, Any]) -> str:
        """Format a log entry."""

    @abstractmethod
    def get_headers(self) -> Optional[str]:
        """Get headers for the format (if applicable)."""


class StandardFormatter(BaseFormatter):
    """Standard log formatter: timestamp - level - message."""

    def __init__(self, timestamp_format: str = DEFAULT_TIMESTAMP_FORMAT) -> None:
        self.timestamp_format = timestamp_format

    def format(self, log_entry: Dict[str, Any]) -> str:
        timestamp = _require_datetime(log_entry)
        if isinstance(timestamp, datetime):
            timestamp_str = timestamp.strftime(self.timestamp_format)
        else:
            timestamp_str = str(timestamp)

        level = _level(log_entry)
        message = log_entry.get("message", "")

        return f"{timestamp_str} - {level} - {message}"

    def get_headers(self) -> Optional[str]:
        return None


class JSONFormatter(BaseFormatter):
    """JSON log formatter."""

    def __init__(self, pretty: bool = False) -> None:
        self.pretty = pretty

    def format(self, log_entry: Dict[str, Any]) -> str:
        if self.pretty:
            return json.dumps(log_entry, indent=2, default=_json_default)
        return orjson.dumps(log_entry, default=str).decode("utf-8")

    def get_headers(self) -> Optional[str]:
        return None


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


class ApacheCommonFormatter(BaseFormatter):
    """Apache Common Log Format (CLF)."""

    def format(self, log_entry: Dict[str, Any]) -> str:
        host = _no_space(log_entry.get("host", "127.0.0.1"), "127.0.0.1")
        ident = _no_space(log_entry.get("ident", "-"), "-")
        authuser = _no_space(log_entry.get("authuser", "-"), "-")
        timestamp_str = _clf_timestamp(_require_datetime(log_entry))
        request = _request_line(log_entry)
        status = log_entry.get("status", 200)
        size = log_entry.get("size", 0)

        return f'{host} {ident} {authuser} {timestamp_str} "{request}" {status} {size}'

    def get_headers(self) -> Optional[str]:
        return None


class ApacheCombinedFormatter(ApacheCommonFormatter):
    """Apache Combined Log Format."""

    def format(self, log_entry: Dict[str, Any]) -> str:
        common_part = super().format(log_entry)
        referer = log_entry.get("referer", "-")
        user_agent = log_entry.get("user_agent", "-")

        return f'{common_part} "{referer}" "{user_agent}"'


class NginxFormatter(BaseFormatter):
    """Nginx ``combined`` log formatter."""

    def format(self, log_entry: Dict[str, Any]) -> str:
        host = _no_space(log_entry.get("host", "127.0.0.1"), "127.0.0.1")
        authuser = _no_space(log_entry.get("authuser", "-"), "-")
        timestamp_str = _clf_timestamp(_require_datetime(log_entry))
        request = _request_line(log_entry)
        status = log_entry.get("status", 200)
        size = log_entry.get("size", 0)
        referer = log_entry.get("referer", "-")
        user_agent = log_entry.get("user_agent", "-")

        return (
            f"{host} - {authuser} {timestamp_str} "
            f'"{request}" {status} {size} '
            f'"{referer}" "{user_agent}"'
        )

    def get_headers(self) -> Optional[str]:
        return None


class SyslogFormatter(BaseFormatter):
    """Syslog RFC3164 formatter.

    Precedence for ``hostname`` and ``facility`` is: an explicitly supplied
    option pins every line, else the record's own value, else the default
    (finding #15). Pinning matters because generated syslog records always carry
    a random ``hostname``/``facility``, so a record-always-wins rule would make
    ``--format-option hostname=web-01`` unreachable - an advertised option that
    does nothing. ``process`` and ``pid`` have no option and always come from the
    record.
    """

    DEFAULT_PROCESS = "logforge"
    DEFAULT_PID = 1

    def __init__(
        self,
        facility: Optional[int] = None,
        hostname: Optional[str] = None,
    ) -> None:
        self.facility = DEFAULT_SYSLOG_FACILITY if facility is None else int(facility)
        self.hostname = DEFAULT_SYSLOG_HOSTNAME if hostname is None else hostname
        #: Was the value asked for explicitly? Then it wins over the record.
        self.facility_pinned = facility is not None
        self.hostname_pinned = hostname is not None

    def _facility(self, log_entry: Mapping[str, Any]) -> int:
        if self.facility_pinned:
            return self.facility
        value = log_entry.get("facility", self.facility)
        try:
            facility = int(value)
        except (TypeError, ValueError):
            return self.facility
        return facility if 0 <= facility <= 23 else self.facility

    def format(self, log_entry: Dict[str, Any]) -> str:
        severity = _SYSLOG_SEVERITY.get(_level(log_entry), 6)
        priority = self._facility(log_entry) * 8 + severity

        timestamp_str = _rfc3164_timestamp(_require_datetime(log_entry))
        raw_hostname = (
            self.hostname
            if self.hostname_pinned
            else log_entry.get("hostname", self.hostname)
        )
        hostname = _no_space(raw_hostname, DEFAULT_SYSLOG_HOSTNAME)
        tag = _no_space(
            log_entry.get("process", self.DEFAULT_PROCESS), self.DEFAULT_PROCESS
        )
        tag = tag.replace("[", "").replace("]", "")[:32] or self.DEFAULT_PROCESS
        try:
            pid = int(log_entry.get("pid", self.DEFAULT_PID))
        except (TypeError, ValueError):
            pid = self.DEFAULT_PID
        message = log_entry.get("message", "")

        return f"<{priority}>{timestamp_str} {hostname} {tag}[{pid}]: {message}"

    def get_headers(self) -> Optional[str]:
        return None


class CSVFormatter(BaseFormatter):
    """CSV log formatter honoring ``fields`` and ``delimiter``."""

    def __init__(
        self,
        fields: Optional[Sequence[str]] = None,
        delimiter: str = ",",
    ) -> None:
        self.fields: List[str] = list(fields) if fields else list(DEFAULT_CSV_FIELDS)
        _validate_fields(self.fields)
        _validate_delimiter(delimiter)
        self.delimiter = delimiter

    def _row(self, values: Sequence[str]) -> str:
        buffer = io.StringIO()
        writer = csv_module.writer(
            buffer,
            delimiter=self.delimiter,
            quoting=csv_module.QUOTE_MINIMAL,
            lineterminator="",
        )
        writer.writerow(values)
        return buffer.getvalue()

    def format(self, log_entry: Dict[str, Any]) -> str:
        return self._row([_scalar(log_entry.get(name, "")) for name in self.fields])

    def get_headers(self) -> Optional[str]:
        return self._row(self.fields)


class LogfmtFormatter(BaseFormatter):
    """Logfmt formatter (``key=value`` pairs)."""

    def format(self, log_entry: Dict[str, Any]) -> str:
        pairs = []
        for key, value in log_entry.items():
            pairs.append(f"{key}={self._value(value)}")
        return " ".join(pairs)

    @staticmethod
    def _value(value: Any) -> str:
        text = _scalar(value)
        needs_quotes = (
            not text
            or any(char in text for char in ' "=')
            or any(char in text for char in "\t\r\n")
        )
        if not needs_quotes:
            return text
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r", "\\r")
            .replace("\n", "\\n")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'

    def get_headers(self) -> Optional[str]:
        return None


class GELFFormatter(BaseFormatter):
    """GELF (Graylog Extended Log Format) formatter."""

    #: keys carried by the GELF envelope itself
    _ENVELOPE = frozenset({"timestamp", "level", "message"})

    def __init__(self, host: str = "localhost", version: str = "1.1") -> None:
        self.host = host
        self.version = version

    def format(self, log_entry: Dict[str, Any]) -> str:
        gelf_entry: Dict[str, Any] = {
            "version": self.version,
            "host": self.host,
            "timestamp": _epoch_seconds(_require_datetime(log_entry)),
            "level": _SYSLOG_SEVERITY.get(_level(log_entry), 6),
            "short_message": str(log_entry.get("message", "")),
        }

        for key, value in log_entry.items():
            if key in self._ENVELOPE or value is None:
                continue
            # `_id` is forbidden by the GELF spec.
            name = "_record_id" if key == "id" else f"_{key}"
            gelf_entry[name] = _gelf_scalar(value)

        return orjson.dumps(gelf_entry, default=str).decode("utf-8")

    def get_headers(self) -> Optional[str]:
        return None


#: canonical record field -> CEF dictionary key
_CEF_FIELD_MAP = {
    "host": "src",
    "authuser": "suser",
    "method": "requestMethod",
    "path": "request",
    "protocol": "app",
    "referer": "requestContext",
    "user_agent": "requestClientApplication",
    "size": "out",
    "hostname": "dvchost",
    "process": "dproc",
    "pid": "dpid",
}

#: canonical record field -> (custom CEF key, label key, label value)
_CEF_CUSTOM_MAP = {
    "status": ("cn1", "cn1Label", "httpStatus"),
    "response_time": ("cn2", "cn2Label", "responseTimeMs"),
    "anomaly_type": ("cs1", "cs1Label", "anomalyType"),
    "anomaly_severity": ("cs2", "cs2Label", "anomalySeverity"),
    "anomaly_correlation_id": ("cs3", "cs3Label", "anomalyCorrelationId"),
}

#: handled by the header/envelope, or intentionally not represented in CEF
_CEF_SKIP = frozenset({"timestamp", "level", "message", "request", "ident", "facility"})


class CEFFormatter(BaseFormatter):
    """Common Event Format (CEF) formatter.

    Header fields escape ``\\`` and ``|``; extension values escape ``\\``, ``=``
    and newlines. ``Name`` is a short signature-derived label - the message is
    carried by the ``msg`` extension. Extension keys are restricted to the CEF
    dictionary subset LogForge emits; record fields outside that subset are
    dropped rather than emitted as non-dictionary keys.
    """

    NAME_MAX_LENGTH = 128

    def __init__(
        self,
        device_vendor: str = "LogForge",
        device_product: str = "LogGenerator",
        device_version: str = "1.0",
        signature_id: str = "0",
    ) -> None:
        self.device_vendor = device_vendor
        self.device_product = device_product
        self.device_version = device_version
        self.signature_id = signature_id
        self.name = f"{device_product} Event {signature_id}"[: self.NAME_MAX_LENGTH]
        self._header = "|".join(
            (
                "CEF:0",
                self._escape_header(device_vendor),
                self._escape_header(device_product),
                self._escape_header(device_version),
                self._escape_header(signature_id),
                self._escape_header(self.name),
            )
        )

    @staticmethod
    def _escape_header(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace("|", "\\|")

    @staticmethod
    def _escape_extension(value: Any) -> str:
        return (
            _scalar(value)
            .replace("\\", "\\\\")
            .replace("=", "\\=")
            .replace("\r\n", "\\n")
            .replace("\r", "\\n")
            .replace("\n", "\\n")
        )

    def format(self, log_entry: Dict[str, Any]) -> str:
        severity = _CEF_SEVERITY.get(_level(log_entry), 3)
        timestamp = _require_datetime(log_entry)

        extension: Dict[str, str] = {}
        if isinstance(timestamp, datetime):
            extension["rt"] = str(int(timestamp.timestamp() * 1000))
        else:
            extension["rt"] = self._escape_extension(timestamp)

        for key, value in log_entry.items():
            if key in _CEF_SKIP:
                continue
            mapped = _CEF_FIELD_MAP.get(key)
            if mapped is not None:
                extension[mapped] = self._escape_extension(value)
                continue
            custom = _CEF_CUSTOM_MAP.get(key)
            if custom is not None:
                cef_key, label_key, label = custom
                extension[cef_key] = self._escape_extension(value)
                extension[label_key] = label

        extension["msg"] = self._escape_extension(log_entry.get("message", ""))
        rendered = " ".join(f"{key}={value}" for key, value in extension.items())

        return f"{self._header}|{severity}|{rendered}"

    def get_headers(self) -> Optional[str]:
        return None


class _MissingKeyMap(Dict[str, Any]):
    """``format_map`` mapping that reports missing keys instead of raising."""

    def __missing__(self, key: str) -> str:
        return f"<missing:{key}>"


class CustomFormatter(BaseFormatter):
    """Custom formatter using ``str.format`` template strings."""

    def __init__(self, template: str) -> None:
        _validate_template(template)
        self.template = template

    def format(self, log_entry: Dict[str, Any]) -> str:
        rendered = _MissingKeyMap(
            {
                key: value.isoformat() if isinstance(value, datetime) else value
                for key, value in log_entry.items()
            }
        )
        return self.template.format_map(rendered)

    def get_headers(self) -> Optional[str]:
        return None


class FormatterFactory:
    """Factory for creating log formatters."""

    _formatters: ClassVar[Dict[LogFormat, Type[BaseFormatter]]] = {
        LogFormat.STANDARD: StandardFormatter,
        LogFormat.JSON: JSONFormatter,
        LogFormat.APACHE_COMMON: ApacheCommonFormatter,
        LogFormat.APACHE_COMBINED: ApacheCombinedFormatter,
        LogFormat.NGINX: NginxFormatter,
        LogFormat.SYSLOG: SyslogFormatter,
        LogFormat.CSV: CSVFormatter,
        LogFormat.LOGFMT: LogfmtFormatter,
        LogFormat.GELF: GELFFormatter,
        LogFormat.CEF: CEFFormatter,
        LogFormat.CUSTOM: CustomFormatter,
    }

    @staticmethod
    def _coerce(format_type: Union[LogFormat, str]) -> LogFormat:
        if isinstance(format_type, LogFormat):
            return format_type
        return LogFormat(format_type)

    @classmethod
    def get_option_spec(
        cls, format_type: Union[LogFormat, str]
    ) -> Dict[str, FormatOption]:
        """Return the ``output.format_options`` spec for a format."""
        return dict(FORMAT_OPTION_SPECS.get(cls._coerce(format_type), {}))

    @classmethod
    def create_formatter(
        cls, format_type: Union[LogFormat, str], **options: Any
    ) -> BaseFormatter:
        """Create a formatter instance from ``output.format_options`` kwargs."""
        fmt = cls._coerce(format_type)

        formatter_class = cls._formatters.get(fmt)
        if formatter_class is None:
            raise ValueError(f"Unsupported format: {fmt}")

        spec = FORMAT_OPTION_SPECS.get(fmt, {})
        unknown = sorted(set(options) - set(spec))
        if unknown:
            accepted = ", ".join(sorted(spec)) or "none"
            raise ValueError(
                f"Unknown output.format_options key '{unknown[0]}' for format "
                f"'{fmt}'. Accepted keys: {accepted}."
            )

        for name, option in spec.items():
            if option.required and not options.get(name):
                example = json.dumps({name: option.example})
                raise ValueError(
                    f"Format '{fmt}' requires output.format_options.{name}. "
                    f"Example: {example}"
                )
            if name in options and option.validate is not None:
                option.validate(options[name])

        return formatter_class(**options)

    @classmethod
    def get_available_formats(cls) -> List[str]:
        """Get list of available format names."""
        return [fmt.value for fmt in LogFormat]


__all__ = [
    "ApacheCombinedFormatter",
    "ApacheCommonFormatter",
    "BaseFormatter",
    "CEFFormatter",
    "CSVFormatter",
    "CustomFormatter",
    "DEFAULT_CSV_FIELDS",
    "DEFAULT_TIMESTAMP_FORMAT",
    "FORMAT_OPTION_SPECS",
    "FormatOption",
    "FormatterFactory",
    "GELFFormatter",
    "JSONFormatter",
    "LogFormat",
    "LogfmtFormatter",
    "NginxFormatter",
    "StandardFormatter",
    "SyslogFormatter",
]
