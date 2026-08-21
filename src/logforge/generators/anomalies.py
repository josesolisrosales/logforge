"""Anomaly injection for LogForge.

Three rules govern this module.

* **One vocabulary (CR-1).** :meth:`AnomalyInjector.apply_anomaly_to_log` writes
  *only* canonical record field names - ``level``, ``message``,
  ``host``/``authuser``/``method``/``path``/``status``/``size``/``user_agent``/
  ``response_time`` for web records, ``facility``/``process`` for syslog
  records. The pre-1.1 injector wrote ``status_code``/``ip``/``url``/
  ``response_size``/``user``, which no formatter reads - that is why anomalies
  used to be a byte-for-byte no-op on Apache and Nginx output (#8).
* **No label leakage (A5).** The in-line ``anomaly`` key is emitted only when
  ``output.annotate_anomalies`` is true. Ground truth belongs in the
  out-of-band sidecar, built from :meth:`AnomalyEvent.to_label_record` (CR-5).
  When annotating a text format the annotation is flattened to the scalar keys
  ``anomaly_type`` / ``anomaly_severity`` / ``anomaly_correlation_id`` - never a
  ``str(dict)`` (#9).
* **No hollow types (A13).** Every :class:`~logforge.core.config.AnomalyType`
  member has a metadata builder, a level, a message, a web-record effect and a
  syslog-record effect. :data:`ANOMALY_EFFECTS` is *derived* from those tables,
  so a member with no handler shows up as an empty entry instead of a silent
  no-op (#10).

Duration parsing lives in :mod:`logforge.core.timeutil` (C5); every
duration-typed config field arrives here already parsed as a ``timedelta``.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import (
    Any,
    Callable,
    ClassVar,
    Dict,
    FrozenSet,
    List,
    Optional,
    Set,
    Tuple,
    Union,
)

from logforge.core.config import (
    AnomalyConfig,
    AnomalyPatternConfig,
    AnomalyType,
    AnomalyTypeConfig,
    LogConfig,
    TemporalPattern,
)
from logforge.core.formats import LogFormat
from logforge.core.timeutil import ResolvedTime, format_duration, parse_duration

#: One log record. Kept local so this module does not depend on the CLI layer.
Record = Dict[str, Any]

#: Severity at or above which an anomaly escalates to its high level.
HIGH_SEVERITY = 0.8

#: The flat annotation columns :meth:`AnomalyInjector._annotate_record` writes
#: for formats that cannot carry a nested object (CR-4.2). Formats with a fixed
#: column list - CSV - have to widen that list by these names, or ``--annotate``
#: would be a silent no-op.
ANNOTATION_FIELDS: Tuple[str, ...] = (
    "anomaly_type",
    "anomaly_severity",
    "anomaly_correlation_id",
)

__all__ = [
    "ANNOTATION_FIELDS",
    "ANOMALY_EFFECTS",
    "HIGH_SEVERITY",
    "AnomalyEvent",
    "AnomalyInjector",
    "TemporalPatternGenerator",
    # C5 compatibility re-export; the implementation lives in core.timeutil.
    "parse_duration",
]


# --------------------------------------------------------------------------- #
# Value pools
# --------------------------------------------------------------------------- #

_SUSPICIOUS_IP_TEMPLATES = (
    "10.0.0.{}",
    "192.168.1.{}",
    "172.16.0.{}",
    "1.1.1.{}",
    "8.8.8.{}",
    "208.67.222.{}",
    "185.220.{}.{}",
    "199.87.{}.{}",
)

#: Routable ranges only - ``data.py`` draws private addresses, so a foreign
#: source address is always visibly different from the record it replaces.
_FOREIGN_IP_TEMPLATES = (
    "203.0.113.{}",
    "198.51.100.{}",
    "91.203.{}.{}",
    "45.155.{}.{}",
    "103.224.{}.{}",
)

_SUSPICIOUS_USER_AGENTS = (
    "curl/7.68.0",
    "wget/1.20.3",
    "python-requests/2.25.1",
    "sqlmap/1.4.9",
    "Nmap Scripting Engine",
    "Mozilla/4.0 (compatible; MSIE 6.0; Windows NT 5.1)",
    "Bot/1.0",
    "Scanner/1.0",
)

_AUTH_METHODS = ("password", "token", "certificate", "oauth")

#: Accounts an attacker or a misbehaving job would touch. Deliberately unlike
#: Faker's ``user_name()`` pool so the rendered record always changes.
_TARGET_ACCOUNTS = (
    "root",
    "admin",
    "svc-deploy",
    "backup-agent",
    "etl-runner",
    "jenkins",
    "postgres",
    "ops-oncall",
)

# Multi-segment English paths; ``data.py`` draws Faker's Latin ``uri_path()``,
# so these never coincide with the path they replace.
_AUTH_ENDPOINTS = (
    "/api/v1/auth/login",
    "/session/authenticate",
    "/oauth2/token",
    "/user/signin",
)
_ADMIN_ENDPOINTS = (
    "/admin/users",
    "/api/v1/admin/roles",
    "/manage/settings",
    "/internal/permissions",
)
_EXPORT_ENDPOINTS = (
    "/api/v1/export/customers.csv",
    "/reports/download/all-accounts.xlsx",
    "/backup/db-dump.sql",
    "/api/v1/users?page_size=100000",
)
_SLOW_ENDPOINTS = (
    "/api/v1/reports/generate",
    "/api/v1/search/aggregate",
    "/dashboard/metrics/rollup",
    "/api/v1/orders/reconcile",
)
_HOT_ENDPOINTS = (
    "/api/v1/feed",
    "/api/v1/events/ingest",
    "/assets/app/bundle.js",
    "/api/v1/prices/stream",
)
_SENSITIVE_ENDPOINTS = (
    "/api/v1/payroll/records",
    "/hr/employee-files",
    "/api/v1/keys/rotate",
    "/finance/ledger/export",
)

#: Percent-encoded payloads: no raw quote or space, so the CLF request field
#: stays a single quoted token.
_INJECTION_PAYLOADS = (
    ("sql", "/api/v1/products?id=1%27%20OR%20%271%27%3D%271", "1%27+OR+%271%27%3D%271"),
    ("xss", "/search?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E", "%3Cscript%3Ealert(1)"),
    (
        "path_traversal",
        "/download?file=..%2F..%2F..%2Fetc%2Fpasswd",
        "..%2Fetc%2Fpasswd",
    ),
    ("command", "/api/v1/ping?host=127.0.0.1%3Bid", "127.0.0.1%3Bid"),
    ("ldap", "/directory/lookup?cn=%2A%29%28uid%3D%2A", "%2A%29%28uid%3D%2A"),
)

_SERVICES = (
    "database",
    "cache",
    "auth-service",
    "payment-api",
    "notification-service",
    "file-storage",
)
_DATABASES = ("orders", "accounts", "inventory", "sessions", "analytics")
_DB_OPERATIONS = ("SELECT", "INSERT", "UPDATE", "DELETE", "COMMIT")
_DB_ERROR_CODES = ("57P01", "40001", "53300", "08006", "23505")
_TABLES = ("orders", "order_items", "users", "events", "invoices")
_QUERY_KINDS = ("SELECT", "JOIN", "AGGREGATE", "FULL SCAN")
_UPSTREAMS = ("checkout-api", "identity", "pricing", "search", "recommendations")
_RESOURCES = ("file descriptors", "worker threads", "db connections", "sockets")
_NETWORK_ERROR_KINDS = (
    "connection reset",
    "DNS resolution failure",
    "TLS handshake failure",
    "packet loss",
)
_MOUNT_POINTS = ("/var/log", "/data", "/", "/var/lib/postgresql")
_ACCESS_PATTERNS = (
    "unusual time",
    "unusual location",
    "privilege probe",
    "data enumeration",
    "lateral movement",
)
_ROLES = (
    ("viewer", "editor"),
    ("editor", "admin"),
    ("user", "root"),
    ("guest", "user"),
)
_ESCALATION_MECHANISMS = ("sudo", "setuid binary", "container escape", "token replay")
_COUNTRIES = ("RU", "CN", "BR", "NG", "IR", "KP", "VN")
_BEHAVIORS = (
    "new endpoint access",
    "volume change",
    "unrecognized device",
    "role change",
)
_TRANSFER_CHANNELS = ("https", "scp", "s3 sync", "smtp")
_BUSINESS_HOURS = "09:00-18:00"


def _ip(rng: random.Random, templates: Tuple[str, ...]) -> str:
    template = rng.choice(templates)
    if "{}.{}" in template:
        return template.format(rng.randint(1, 254), rng.randint(1, 254))
    return template.format(rng.randint(1, 254))


# --------------------------------------------------------------------------- #
# Per-type metadata builders (A13: every type gets real, specific metadata)
# --------------------------------------------------------------------------- #


def _md_failed_auth(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "failed_attempts": int(1 + severity * 20),
        "auth_method": rng.choice(_AUTH_METHODS),
        "source_ip": _ip(rng, _SUSPICIOUS_IP_TEMPLATES),
        "user_agent": rng.choice(_SUSPICIOUS_USER_AGENTS),
        "target_account": rng.choice(_TARGET_ACCOUNTS),
        "endpoint": rng.choice(_AUTH_ENDPOINTS),
    }


def _md_privilege_escalation(rng: random.Random, severity: float) -> Dict[str, Any]:
    from_role, to_role = rng.choice(_ROLES)
    return {
        "target_account": rng.choice(_TARGET_ACCOUNTS),
        "from_role": from_role,
        "to_role": to_role,
        "mechanism": rng.choice(_ESCALATION_MECHANISMS),
        "endpoint": rng.choice(_ADMIN_ENDPOINTS),
    }


def _md_suspicious_access(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "access_pattern": rng.choice(_ACCESS_PATTERNS),
        "risk_score": round(severity, 4),
        "source_ip": _ip(rng, _SUSPICIOUS_IP_TEMPLATES),
        "endpoint": rng.choice(_ADMIN_ENDPOINTS),
    }


def _md_data_exfiltration(rng: random.Random, severity: float) -> Dict[str, Any]:
    record_count = int(1_000 + severity * 5_000_000)
    return {
        "record_count": record_count,
        "bytes_transferred": record_count * rng.randint(120, 480),
        "destination_ip": _ip(rng, _FOREIGN_IP_TEMPLATES),
        "transfer_channel": rng.choice(_TRANSFER_CHANNELS),
        "endpoint": rng.choice(_EXPORT_ENDPOINTS),
    }


def _md_brute_force(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "attempt_count": int(10 + severity * 100),
        "target_accounts": rng.randint(1, 10),
        "source_ip": _ip(rng, _SUSPICIOUS_IP_TEMPLATES),
        "user_agent": rng.choice(_SUSPICIOUS_USER_AGENTS),
        "endpoint": rng.choice(_AUTH_ENDPOINTS),
    }


def _md_injection_attack(rng: random.Random, severity: float) -> Dict[str, Any]:
    kind, path, payload = rng.choice(_INJECTION_PAYLOADS)
    return {
        "injection_kind": kind,
        "payload": payload,
        "blocked": severity < HIGH_SEVERITY,
        "source_ip": _ip(rng, _SUSPICIOUS_IP_TEMPLATES),
        "user_agent": rng.choice(_SUSPICIOUS_USER_AGENTS),
        "endpoint": path,
    }


def _md_high_latency(rng: random.Random, severity: float) -> Dict[str, Any]:
    baseline = rng.randint(40, 250)
    response_time = round(baseline + severity * 29_000, 3)
    return {
        "response_time": response_time,
        "normal_response_time": baseline,
        "anomaly_multiplier": round(response_time / baseline, 3),
        "endpoint": rng.choice(_SLOW_ENDPOINTS),
    }


def _md_memory_spike(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "memory_usage": round(80 + severity * 19, 2),
        "normal_memory": round(rng.uniform(10, 70), 2),
        "memory_threshold": 80.0,
        "heap_mb": rng.choice((512, 1024, 2048, 4096, 8192)),
    }


def _md_cpu_spike(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "cpu_usage": round(70 + severity * 30, 2),
        "normal_cpu": round(rng.uniform(5, 60), 2),
        "cpu_threshold": 70.0,
        "load_average": round(1 + severity * 31, 2),
    }


def _md_slow_query(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "query_time_ms": round(500 + severity * 59_500, 3),
        "rows_examined": int(10_000 + severity * 20_000_000),
        "query_kind": rng.choice(_QUERY_KINDS),
        "table": rng.choice(_TABLES),
        "endpoint": rng.choice(_SLOW_ENDPOINTS),
    }


def _md_timeout_cascade(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "timeout_ms": round(1_000 + severity * 29_000, 3),
        "depth": int(2 + severity * 6),
        "upstream_service": rng.choice(_UPSTREAMS),
        "failed_calls": int(5 + severity * 500),
    }


def _md_resource_exhaustion(rng: random.Random, severity: float) -> Dict[str, Any]:
    limit = rng.choice((256, 1024, 4096, 16384))
    used = int(limit * min(1.0, 0.8 + severity * 0.2))
    return {
        "resource": rng.choice(_RESOURCES),
        "used": used,
        "limit": limit,
        "utilization": round(used / limit * 100, 2),
    }


def _md_service_unavailable(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "service_name": rng.choice(_SERVICES),
        "error_rate": round(severity * 100, 2),
        "downtime_duration": int(severity * 3600),
    }


def _md_database_error(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "database": rng.choice(_DATABASES),
        "db_error_code": rng.choice(_DB_ERROR_CODES),
        "operation": rng.choice(_DB_OPERATIONS),
        "retry_count": int(severity * 5),
    }


def _md_network_error(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "network_error_kind": rng.choice(_NETWORK_ERROR_KINDS),
        "peer": rng.choice(_UPSTREAMS),
        "packet_loss_percent": round(severity * 100, 2),
        "retries": int(1 + severity * 9),
    }


def _md_disk_full(rng: random.Random, severity: float) -> Dict[str, Any]:
    total_bytes = rng.choice((50, 100, 250, 500)) * 1_000_000_000
    used_percent = round(90 + severity * 10, 2)
    return {
        "mount_point": rng.choice(_MOUNT_POINTS),
        "used_percent": used_percent,
        "free_bytes": int(total_bytes * (100 - used_percent) / 100),
        "total_bytes": total_bytes,
    }


def _md_unusual_volume(rng: random.Random, severity: float) -> Dict[str, Any]:
    normal_volume = rng.randint(100, 1000)
    request_volume = int(normal_volume * (1 + severity * 10))
    return {
        "request_volume": request_volume,
        "normal_volume": normal_volume,
        "volume_multiplier": round(request_volume / normal_volume, 3),
        "source_ip": _ip(rng, _SUSPICIOUS_IP_TEMPLATES),
        "endpoint": rng.choice(_HOT_ENDPOINTS),
    }


def _md_geographic_anomaly(rng: random.Random, severity: float) -> Dict[str, Any]:
    country, previous_country = rng.sample(_COUNTRIES, 2)
    distance_km = int(500 + severity * 19_500)
    return {
        "country": country,
        "previous_country": previous_country,
        "distance_km": distance_km,
        "impossible_travel": severity >= HIGH_SEVERITY,
        "source_ip": _ip(rng, _FOREIGN_IP_TEMPLATES),
        "target_account": rng.choice(_TARGET_ACCOUNTS),
    }


def _md_time_anomaly(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "local_hour": rng.choice((0, 1, 2, 3, 4, 22, 23)),
        "business_hours": _BUSINESS_HOURS,
        "target_account": rng.choice(_TARGET_ACCOUNTS),
        "endpoint": rng.choice(_SENSITIVE_ENDPOINTS),
    }


def _md_user_behavior(rng: random.Random, severity: float) -> Dict[str, Any]:
    return {
        "target_account": rng.choice(_TARGET_ACCOUNTS),
        "behavior": rng.choice(_BEHAVIORS),
        "deviation_score": round(severity, 4),
        "endpoint": rng.choice(_SENSITIVE_ENDPOINTS),
    }


_MetadataBuilder = Callable[[random.Random, float], Dict[str, Any]]

#: ``AnomalyType`` -> metadata builder. Every member is present (A13).
_METADATA_BUILDERS: Dict[AnomalyType, _MetadataBuilder] = {
    AnomalyType.FAILED_AUTH: _md_failed_auth,
    AnomalyType.PRIVILEGE_ESCALATION: _md_privilege_escalation,
    AnomalyType.SUSPICIOUS_ACCESS: _md_suspicious_access,
    AnomalyType.DATA_EXFILTRATION: _md_data_exfiltration,
    AnomalyType.BRUTE_FORCE: _md_brute_force,
    AnomalyType.INJECTION_ATTACK: _md_injection_attack,
    AnomalyType.HIGH_LATENCY: _md_high_latency,
    AnomalyType.MEMORY_SPIKE: _md_memory_spike,
    AnomalyType.CPU_SPIKE: _md_cpu_spike,
    AnomalyType.SLOW_QUERY: _md_slow_query,
    AnomalyType.TIMEOUT_CASCADE: _md_timeout_cascade,
    AnomalyType.RESOURCE_EXHAUSTION: _md_resource_exhaustion,
    AnomalyType.SERVICE_UNAVAILABLE: _md_service_unavailable,
    AnomalyType.DATABASE_ERROR: _md_database_error,
    AnomalyType.NETWORK_ERROR: _md_network_error,
    AnomalyType.DISK_FULL: _md_disk_full,
    AnomalyType.UNUSUAL_VOLUME: _md_unusual_volume,
    AnomalyType.GEOGRAPHIC_ANOMALY: _md_geographic_anomaly,
    AnomalyType.TIME_ANOMALY: _md_time_anomaly,
    AnomalyType.USER_BEHAVIOR: _md_user_behavior,
}


# --------------------------------------------------------------------------- #
# Per-type record effects
# --------------------------------------------------------------------------- #

#: ``AnomalyType`` -> (level below ``HIGH_SEVERITY``, level at or above it).
_LEVELS: Dict[AnomalyType, Tuple[str, str]] = {
    AnomalyType.FAILED_AUTH: ("WARNING", "ERROR"),
    AnomalyType.PRIVILEGE_ESCALATION: ("ERROR", "CRITICAL"),
    AnomalyType.SUSPICIOUS_ACCESS: ("WARNING", "ERROR"),
    AnomalyType.DATA_EXFILTRATION: ("ERROR", "CRITICAL"),
    AnomalyType.BRUTE_FORCE: ("ERROR", "CRITICAL"),
    AnomalyType.INJECTION_ATTACK: ("ERROR", "CRITICAL"),
    AnomalyType.HIGH_LATENCY: ("WARNING", "ERROR"),
    AnomalyType.MEMORY_SPIKE: ("WARNING", "ERROR"),
    AnomalyType.CPU_SPIKE: ("WARNING", "ERROR"),
    AnomalyType.SLOW_QUERY: ("WARNING", "ERROR"),
    AnomalyType.TIMEOUT_CASCADE: ("ERROR", "CRITICAL"),
    AnomalyType.RESOURCE_EXHAUSTION: ("ERROR", "CRITICAL"),
    AnomalyType.SERVICE_UNAVAILABLE: ("ERROR", "CRITICAL"),
    AnomalyType.DATABASE_ERROR: ("ERROR", "CRITICAL"),
    AnomalyType.NETWORK_ERROR: ("WARNING", "ERROR"),
    AnomalyType.DISK_FULL: ("ERROR", "CRITICAL"),
    AnomalyType.UNUSUAL_VOLUME: ("WARNING", "ERROR"),
    AnomalyType.GEOGRAPHIC_ANOMALY: ("WARNING", "ERROR"),
    AnomalyType.TIME_ANOMALY: ("WARNING", "ERROR"),
    AnomalyType.USER_BEHAVIOR: ("WARNING", "ERROR"),
}

#: ``AnomalyType`` -> ``str.format`` template rendered against the metadata.
#: Deliberately free of single quotes so a rendered message can never look like
#: a Python ``repr`` to the conformance suite's ``REPR_FINGERPRINT``.
_MESSAGES: Dict[AnomalyType, str] = {
    AnomalyType.FAILED_AUTH: (
        "Authentication failed for user {target_account} via {auth_method} "
        "from {source_ip} ({failed_attempts} consecutive failures)"
    ),
    AnomalyType.PRIVILEGE_ESCALATION: (
        "Privilege escalation for user {target_account}: {from_role} -> "
        "{to_role} via {mechanism}"
    ),
    AnomalyType.SUSPICIOUS_ACCESS: (
        "Suspicious {access_pattern} from {source_ip} on {endpoint} "
        "(risk score {risk_score:.2f})"
    ),
    AnomalyType.DATA_EXFILTRATION: (
        "Large outbound transfer of {record_count} records "
        "({bytes_transferred} bytes) to {destination_ip} over "
        "{transfer_channel}"
    ),
    AnomalyType.BRUTE_FORCE: (
        "Brute-force attempt: {attempt_count} tries against {target_accounts} "
        "account(s) from {source_ip} within {time_window}"
    ),
    AnomalyType.INJECTION_ATTACK: (
        "{injection_kind} injection attempt on {endpoint} from {source_ip}, "
        "blocked={blocked}"
    ),
    AnomalyType.HIGH_LATENCY: (
        "Request to {endpoint} took {response_time}ms, "
        "{anomaly_multiplier:.1f}x the {normal_response_time}ms baseline"
    ),
    AnomalyType.MEMORY_SPIKE: (
        "Memory usage {memory_usage}% of {heap_mb}MB exceeds the "
        "{memory_threshold}% threshold"
    ),
    AnomalyType.CPU_SPIKE: (
        "CPU usage {cpu_usage}% exceeds the {cpu_threshold}% threshold "
        "(load average {load_average})"
    ),
    AnomalyType.SLOW_QUERY: (
        "Slow query on table {table}: {query_kind} took {query_time_ms}ms and "
        "examined {rows_examined} rows"
    ),
    AnomalyType.TIMEOUT_CASCADE: (
        "Timeout cascade: {failed_calls} calls to {upstream_service} exceeded "
        "{timeout_ms}ms across {depth} hops"
    ),
    AnomalyType.RESOURCE_EXHAUSTION: (
        "Resource exhausted: {used} of {limit} {resource} in use " "({utilization}%)"
    ),
    AnomalyType.SERVICE_UNAVAILABLE: (
        "Service {service_name} unavailable: {error_rate}% of requests "
        "failing, down for {downtime_duration}s"
    ),
    AnomalyType.DATABASE_ERROR: (
        "Database {database} returned {db_error_code} during {operation} "
        "(retry {retry_count})"
    ),
    AnomalyType.NETWORK_ERROR: (
        "Network {network_error_kind} talking to {peer}: "
        "{packet_loss_percent}% loss after {retries} retries"
    ),
    AnomalyType.DISK_FULL: (
        "Disk {mount_point} at {used_percent}% capacity, {free_bytes} of "
        "{total_bytes} bytes free"
    ),
    AnomalyType.UNUSUAL_VOLUME: (
        "Request volume {request_volume}/min on {endpoint} is "
        "{volume_multiplier:.1f}x the {normal_volume}/min baseline"
    ),
    AnomalyType.GEOGRAPHIC_ANOMALY: (
        "Access from {country} ({source_ip}) by user {target_account}; "
        "previous access from {previous_country}, {distance_km}km away, "
        "impossible_travel={impossible_travel}"
    ),
    AnomalyType.TIME_ANOMALY: (
        "Off-hours access by user {target_account} at {local_hour}:00 local "
        "(business hours {business_hours}) on {endpoint}"
    ),
    AnomalyType.USER_BEHAVIOR: (
        "Behavior change for user {target_account}: {behavior} on {endpoint} "
        "(deviation {deviation_score:.2f})"
    ),
}


def _web_failed_auth(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
    record["method"] = "POST"
    record["path"] = md["endpoint"]
    record["authuser"] = "-"
    record["user_agent"] = md["user_agent"]
    record["status"] = 401
    record["size"] = 0


def _web_privilege_escalation(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["method"] = "POST"
    record["path"] = md["endpoint"]
    record["authuser"] = md["target_account"]
    record["status"] = 403
    record["size"] = 0


def _web_suspicious_access(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["host"] = md["source_ip"]
    record["method"] = rng.choice(("POST", "PUT", "DELETE"))
    record["path"] = md["endpoint"]
    record["status"] = rng.choice((403, 404))
    record["size"] = 0


def _web_data_exfiltration(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["method"] = "GET"
    record["path"] = md["endpoint"]
    record["status"] = 200
    record["size"] = md["bytes_transferred"]


def _web_brute_force(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
    record["host"] = md["source_ip"]
    record["method"] = "POST"
    record["path"] = md["endpoint"]
    record["authuser"] = "-"
    record["user_agent"] = md["user_agent"]
    record["status"] = 401
    record["size"] = 0


def _web_injection_attack(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["host"] = md["source_ip"]
    record["method"] = "GET"
    record["path"] = md["endpoint"]
    record["user_agent"] = md["user_agent"]
    record["status"] = 400 if md["blocked"] else 500
    record["size"] = 0


def _web_high_latency(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
    record["path"] = md["endpoint"]
    record["status"] = 200
    record["response_time"] = md["response_time"]


def _web_slow_query(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
    record["path"] = md["endpoint"]
    record["status"] = 504
    record["size"] = 0
    record["response_time"] = md["query_time_ms"]


def _web_timeout_cascade(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["status"] = 504
    record["size"] = 0
    record["response_time"] = md["timeout_ms"]


def _web_unusual_volume(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
    record["host"] = md["source_ip"]
    record["path"] = md["endpoint"]
    record["status"] = 200


def _web_geographic_anomaly(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["host"] = md["source_ip"]
    record["authuser"] = md["target_account"]


def _web_account_endpoint(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    """``time_anomaly`` / ``user_behavior``: known account, unusual resource."""
    record["authuser"] = md["target_account"]
    record["path"] = md["endpoint"]
    record["status"] = 200


def _web_status(status: int) -> Callable[[random.Random, Record, Dict[str, Any]], None]:
    """Server-side failure: a fixed status and an empty body."""

    def effect(rng: random.Random, record: Record, md: Dict[str, Any]) -> None:
        record["status"] = status
        record["size"] = 0

    return effect


def _web_service_unavailable(
    rng: random.Random, record: Record, md: Dict[str, Any]
) -> None:
    record["status"] = rng.choice((500, 502, 503, 504))
    record["size"] = 0


_WebEffect = Callable[[random.Random, Record, Dict[str, Any]], None]

#: ``AnomalyType`` -> mutation of the CR-1 web/access fields. Every member is
#: present, so Apache/Nginx output is never a byte-for-byte no-op (#8).
_WEB_EFFECTS: Dict[AnomalyType, _WebEffect] = {
    AnomalyType.FAILED_AUTH: _web_failed_auth,
    AnomalyType.PRIVILEGE_ESCALATION: _web_privilege_escalation,
    AnomalyType.SUSPICIOUS_ACCESS: _web_suspicious_access,
    AnomalyType.DATA_EXFILTRATION: _web_data_exfiltration,
    AnomalyType.BRUTE_FORCE: _web_brute_force,
    AnomalyType.INJECTION_ATTACK: _web_injection_attack,
    AnomalyType.HIGH_LATENCY: _web_high_latency,
    AnomalyType.MEMORY_SPIKE: _web_status(503),
    AnomalyType.CPU_SPIKE: _web_status(503),
    AnomalyType.SLOW_QUERY: _web_slow_query,
    AnomalyType.TIMEOUT_CASCADE: _web_timeout_cascade,
    AnomalyType.RESOURCE_EXHAUSTION: _web_status(503),
    AnomalyType.SERVICE_UNAVAILABLE: _web_service_unavailable,
    AnomalyType.DATABASE_ERROR: _web_status(500),
    AnomalyType.NETWORK_ERROR: _web_status(502),
    AnomalyType.DISK_FULL: _web_status(507),
    AnomalyType.UNUSUAL_VOLUME: _web_unusual_volume,
    AnomalyType.GEOGRAPHIC_ANOMALY: _web_geographic_anomaly,
    AnomalyType.TIME_ANOMALY: _web_account_endpoint,
    AnomalyType.USER_BEHAVIOR: _web_account_endpoint,
}

# Syslog facility numbers (RFC 3164). The formatter reads ``facility`` as an
# int in 0..23 and falls back to its option value for anything else.
_KERN, _USER, _DAEMON, _AUTH, _CRON, _AUTHPRIV, _LOCAL0 = 0, 1, 3, 4, 9, 10, 16

#: ``AnomalyType`` -> canonical syslog field overrides (CR-1: ``facility`` and
#: ``process`` are read from the record, #15).
_SYSLOG_EFFECTS: Dict[AnomalyType, Dict[str, Any]] = {
    AnomalyType.FAILED_AUTH: {"facility": _AUTHPRIV, "process": "sshd"},
    AnomalyType.PRIVILEGE_ESCALATION: {"facility": _AUTHPRIV, "process": "sudo"},
    AnomalyType.SUSPICIOUS_ACCESS: {"facility": _AUTH, "process": "sshd"},
    AnomalyType.DATA_EXFILTRATION: {"facility": _AUTH, "process": "rsync"},
    AnomalyType.BRUTE_FORCE: {"facility": _AUTHPRIV, "process": "sshd"},
    AnomalyType.INJECTION_ATTACK: {"facility": _LOCAL0, "process": "nginx"},
    AnomalyType.HIGH_LATENCY: {"facility": _LOCAL0, "process": "nginx"},
    AnomalyType.MEMORY_SPIKE: {"facility": _KERN, "process": "kernel"},
    AnomalyType.CPU_SPIKE: {"facility": _KERN, "process": "kernel"},
    AnomalyType.SLOW_QUERY: {"facility": _LOCAL0, "process": "postgres"},
    AnomalyType.TIMEOUT_CASCADE: {"facility": _LOCAL0, "process": "envoy"},
    AnomalyType.RESOURCE_EXHAUSTION: {"facility": _KERN, "process": "kernel"},
    AnomalyType.SERVICE_UNAVAILABLE: {"facility": _DAEMON, "process": "systemd"},
    AnomalyType.DATABASE_ERROR: {"facility": _LOCAL0, "process": "postgres"},
    AnomalyType.NETWORK_ERROR: {"facility": _KERN, "process": "kernel"},
    AnomalyType.DISK_FULL: {"facility": _KERN, "process": "kernel"},
    AnomalyType.UNUSUAL_VOLUME: {"facility": _LOCAL0, "process": "nginx"},
    AnomalyType.GEOGRAPHIC_ANOMALY: {"facility": _AUTHPRIV, "process": "sshd"},
    AnomalyType.TIME_ANOMALY: {"facility": _AUTHPRIV, "process": "sshd"},
    AnomalyType.USER_BEHAVIOR: {"facility": _AUTH, "process": "auditd"},
}

#: Formats whose records carry the CR-1 web/access vocabulary.
_WEB_FORMATS: FrozenSet[LogFormat] = frozenset(
    {LogFormat.APACHE_COMMON, LogFormat.APACHE_COMBINED, LogFormat.NGINX}
)

#: Formats that render ``level`` and/or ``message``, so a level/message effect
#: is visible in the emitted line.
_TEXT_VISIBLE_FORMATS: FrozenSet[str] = frozenset(
    {
        LogFormat.STANDARD.value,
        LogFormat.JSON.value,
        LogFormat.CSV.value,
        LogFormat.LOGFMT.value,
        LogFormat.GELF.value,
        LogFormat.CEF.value,
        LogFormat.SYSLOG.value,
    }
)

_WEB_VISIBLE_FORMATS: FrozenSet[str] = frozenset(fmt.value for fmt in _WEB_FORMATS)


def _visible_formats(anomaly_type: AnomalyType) -> FrozenSet[str]:
    """Formats whose rendered line changes when ``anomaly_type`` is injected."""
    formats: Set[str] = set()
    if anomaly_type in _MESSAGES and anomaly_type in _LEVELS:
        formats |= _TEXT_VISIBLE_FORMATS
    if anomaly_type in _WEB_EFFECTS:
        formats |= _WEB_VISIBLE_FORMATS
    return frozenset(formats)


#: A13 ratchet: anomaly type -> format names it visibly changes. Derived from
#: the effect tables above, so an ``AnomalyType`` member without handlers shows
#: up here as an empty set instead of silently doing nothing.
ANOMALY_EFFECTS: Dict[AnomalyType, FrozenSet[str]] = {
    anomaly_type: _visible_formats(anomaly_type) for anomaly_type in AnomalyType
}


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class AnomalyEvent:
    """A single anomaly event.

    The event - not the log record - is the ground truth. Only the generator
    knows which output line a record landed on, so it calls
    :meth:`to_label_record` with that line number (CR-5).
    """

    anomaly_type: AnomalyType
    timestamp: datetime
    severity: float
    metadata: Dict[str, Any] = field(default_factory=dict)
    correlation_id: Optional[str] = None

    def to_label_record(self, line: int, **extra: Any) -> Dict[str, Any]:
        """Out-of-band label for the record written on 1-based ``line``.

        ``line`` counts physical lines actually written, including a header row
        if the format emitted one. Keys are ordered ``line``, ``timestamp``,
        ``type``, ``severity``, ``correlation_id``; ``extra`` is appended.
        """
        record: Dict[str, Any] = {
            "line": line,
            "timestamp": self.timestamp.isoformat(),
            "type": self.anomaly_type.value,
            "severity": self.severity,
            "correlation_id": self.correlation_id,
        }
        record.update(extra)
        return record


# --------------------------------------------------------------------------- #
# Temporal patterns
# --------------------------------------------------------------------------- #


class TemporalPatternGenerator:
    """Turns one :class:`AnomalyPatternConfig` into a rate-over-time curve."""

    def __init__(
        self,
        config: AnomalyPatternConfig,
        start_time: datetime,
        total_duration: timedelta,
    ) -> None:
        self.config = config
        self.start_time = start_time
        self.total_duration = total_duration
        # C5: duration/start_offset/period are already ``timedelta`` here.
        self.pattern_start_time = start_time + (config.start_offset or timedelta(0))
        self.pattern_duration = config.duration or total_duration

    def get_anomaly_rate(self, timestamp: datetime) -> float:
        """The anomaly rate this pattern asks for at ``timestamp``."""
        if not self._is_pattern_active(timestamp):
            return 0.0

        config = self.config
        progress = self._get_pattern_progress(timestamp)
        pattern = config.pattern_type

        if pattern == TemporalPattern.CONSTANT:
            return config.base_rate

        if pattern == TemporalPattern.BURST:
            return config.peak_rate or (config.base_rate * 10)

        if pattern == TemporalPattern.GRADUAL_INCREASE:
            peak_rate = config.peak_rate or (config.base_rate * 5)
            return config.base_rate + (peak_rate - config.base_rate) * progress

        if pattern == TemporalPattern.GRADUAL_DECREASE:
            peak_rate = config.peak_rate or (config.base_rate * 5)
            return peak_rate - (peak_rate - config.base_rate) * progress

        if pattern == TemporalPattern.SPIKE:
            spike_center = 0.5
            spike_width = 0.1
            distance = abs(progress - spike_center)
            if distance > spike_width:
                return config.base_rate
            peak_rate = config.peak_rate or (config.base_rate * 20)
            intensity = 1.0 - (distance / spike_width)
            return config.base_rate + (peak_rate - config.base_rate) * intensity

        # TemporalPattern.PERIODIC - a sine wave over ``period``.
        if config.period is None:
            return config.base_rate
        period_seconds = config.period.total_seconds()
        if period_seconds <= 0:
            return config.base_rate
        elapsed = (timestamp - self.pattern_start_time).total_seconds()
        cycle_ratio = (elapsed % period_seconds) / period_seconds
        intensity = (math.sin(2 * math.pi * cycle_ratio) + 1) / 2
        peak_rate = config.peak_rate or (config.base_rate * 3)
        return config.base_rate + (peak_rate - config.base_rate) * intensity

    def _is_pattern_active(self, timestamp: datetime) -> bool:
        pattern_end = self.pattern_start_time + self.pattern_duration
        return self.pattern_start_time <= timestamp <= pattern_end

    def _get_pattern_progress(self, timestamp: datetime) -> float:
        """Progress through the pattern, 0.0 to 1.0."""
        if not self._is_pattern_active(timestamp):
            return 0.0
        total = self.pattern_duration.total_seconds()
        if total <= 0:
            return 1.0
        elapsed = (timestamp - self.pattern_start_time).total_seconds()
        return min(elapsed / total, 1.0)


# --------------------------------------------------------------------------- #
# Injector
# --------------------------------------------------------------------------- #


class AnomalyInjector:
    """Decides *when* an anomaly fires and *how* it changes the record.

    Args:
        config: A :class:`~logforge.core.config.LogConfig` (preferred - it also
            carries ``output.annotate_anomalies``) or a bare
            :class:`~logforge.core.config.AnomalyConfig`.
        log_format: The format being written; picks the record handler.
        resolved: The run's single :class:`~logforge.core.timeutil.ResolvedTime`
            (C3). Nothing here reads the clock.
        annotate: Overrides ``output.annotate_anomalies`` (A5).
    """

    #: CR-4.3: one handler per format that has a ``format_mappings`` entry.
    _FORMAT_HANDLERS: ClassVar[Dict[LogFormat, str]] = {
        LogFormat.APACHE_COMMON: "_apply_web_anomaly",
        LogFormat.APACHE_COMBINED: "_apply_web_anomaly",
        LogFormat.NGINX: "_apply_web_anomaly",
        LogFormat.SYSLOG: "_apply_syslog_anomaly",
        LogFormat.JSON: "_apply_record_anomaly",
        LogFormat.GELF: "_apply_record_anomaly",
        LogFormat.CEF: "_apply_record_anomaly",
        LogFormat.LOGFMT: "_apply_record_anomaly",
        LogFormat.CSV: "_apply_record_anomaly",
        LogFormat.STANDARD: "_apply_record_anomaly",
        LogFormat.CUSTOM: "_apply_record_anomaly",
    }

    #: Formats whose serialization keeps a nested object intact (CR-4.2).
    #: GELF is deliberately absent: the spec allows only scalar additional
    #: fields, so a nested object would be flattened into a JSON-encoded blob
    #: that no GELF consumer can query. It takes the flat-scalar path instead.
    _NESTED_ANNOTATION_FORMATS: ClassVar[FrozenSet[LogFormat]] = frozenset(
        {LogFormat.JSON}
    )

    def __init__(
        self,
        config: Union[LogConfig, AnomalyConfig],
        log_format: Union[LogFormat, str],
        resolved: ResolvedTime,
        *,
        annotate: Optional[bool] = None,
    ) -> None:
        if isinstance(config, LogConfig):
            self.log_config: Optional[LogConfig] = config
            self.config: AnomalyConfig = config.anomaly_config
            annotate_default = config.output.annotate_anomalies
        else:
            self.log_config = None
            self.config = config
            annotate_default = False

        # A5: the in-line ``anomaly`` key is opt-in.
        self.annotate: bool = annotate_default if annotate is None else annotate

        self.log_format = _coerce_format(log_format)
        self._handler_name = (
            self._FORMAT_HANDLERS.get(self.log_format, "_apply_record_anomaly")
            if isinstance(self.log_format, LogFormat)
            else "_apply_record_anomaly"
        )
        self.resolved = resolved
        self.start_time = resolved.start
        self.total_duration = resolved.duration

        # ``anomaly_config.seed`` pins the stream on its own; otherwise fall back
        # to the top-level seed so ``--seed`` alone is reproducible (A2).
        seed_base = self.config.seed
        if seed_base is None and self.log_config is not None:
            seed_base = self.log_config.seed
        self.seed_base: Optional[int] = seed_base
        self.anomaly_random = random.Random(seed_base)

        self.pattern_generators = [
            TemporalPatternGenerator(pattern, resolved.start, resolved.duration)
            for pattern in self.config.patterns
        ]

        self.relevant_anomaly_types = self._get_relevant_anomaly_types()

        self.active_correlations: Dict[str, List[AnomalyEvent]] = {}
        self.correlation_counter = 0

    def reseed(self, seed: int) -> None:
        """Re-seed the anomaly RNG so its draws depend only on ``(seed, index)``.

        A2 covers anomaly rolls too: the caller (``LogGenerator``) owns the
        record index and derives ``seed`` from it, so ``--seed`` plus a pinned
        window is byte-identical with anomalies on and independent of
        ``--batch-size``. A no-op stream when ``seed_base`` is ``None``.
        """
        if self.seed_base is None:
            return
        self.anomaly_random.seed(seed)

    # ------------------------------------------------------------------ #
    # Selection
    # ------------------------------------------------------------------ #

    def _get_relevant_anomaly_types(self) -> Set[AnomalyType]:
        """Anomaly types both configured and relevant to this format."""
        format_mapping: List[AnomalyType] = []
        if isinstance(self.log_format, LogFormat):
            format_mapping = self.config.format_mappings.get(self.log_format) or []
        configured_types = set(self.config.anomaly_types)

        if format_mapping:
            return set(format_mapping) & configured_types
        return configured_types

    def should_inject_anomaly(self, timestamp: datetime) -> bool:
        """Whether an anomaly fires at ``timestamp``."""
        if not self.config.enabled:
            return False

        total_rate = self.config.base_rate
        for generator in self.pattern_generators:
            total_rate = max(total_rate, generator.get_anomaly_rate(timestamp))

        return self.anomaly_random.random() < total_rate

    def generate_anomaly(
        self, timestamp: datetime, base_log_data: Record
    ) -> Optional[AnomalyEvent]:
        """Roll for an anomaly at ``timestamp``, returning the event or ``None``."""
        if not self.should_inject_anomaly(timestamp):
            return None

        anomaly_type = self._select_anomaly_type(timestamp)
        if anomaly_type is None:
            return None

        type_config = self.config.anomaly_types.get(anomaly_type, AnomalyTypeConfig())
        severity = self.anomaly_random.uniform(*type_config.severity_range)

        metadata = self._generate_anomaly_metadata(
            anomaly_type, severity, base_log_data
        )
        correlation_id = self._handle_correlation(anomaly_type, timestamp)

        anomaly = AnomalyEvent(
            anomaly_type=anomaly_type,
            timestamp=timestamp,
            severity=severity,
            metadata=metadata,
            correlation_id=correlation_id,
        )

        if correlation_id:
            self._add_to_correlation(correlation_id, anomaly)

        return anomaly

    def _select_anomaly_type(self, timestamp: datetime) -> Optional[AnomalyType]:
        """Pick a type, preferring the types of any active pattern."""
        active_pattern_types: Set[AnomalyType] = set()
        for generator in self.pattern_generators:
            if generator.get_anomaly_rate(timestamp) > 0:
                active_pattern_types.update(generator.config.anomaly_types)

        if active_pattern_types:
            candidate_types = active_pattern_types & self.relevant_anomaly_types
        else:
            candidate_types = self.relevant_anomaly_types

        if not candidate_types:
            return None

        types = sorted(candidate_types)
        weights = [
            self.config.anomaly_types.get(anomaly_type, AnomalyTypeConfig()).weight
            for anomaly_type in types
        ]
        if not any(weight > 0 for weight in weights):
            return None

        return self.anomaly_random.choices(types, weights=weights)[0]

    # ------------------------------------------------------------------ #
    # Metadata
    # ------------------------------------------------------------------ #

    def _generate_anomaly_metadata(
        self, anomaly_type: AnomalyType, severity: float, base_log_data: Record
    ) -> Dict[str, Any]:
        """Type-specific metadata. Every type contributes real keys (A13)."""
        metadata: Dict[str, Any] = {"severity": severity}

        builder = _METADATA_BUILDERS.get(anomaly_type)
        if builder is not None:
            metadata.update(builder(self.anomaly_random, severity))

        if anomaly_type is AnomalyType.BRUTE_FORCE:
            metadata["time_window"] = format_duration(self.config.correlation_window)

        return metadata

    def _generate_suspicious_ip(self) -> str:
        """An address from a range worth alerting on."""
        return _ip(self.anomaly_random, _SUSPICIOUS_IP_TEMPLATES)

    def _generate_suspicious_user_agent(self) -> str:
        """A scanner/scripted-client user agent."""
        return self.anomaly_random.choice(_SUSPICIOUS_USER_AGENTS)

    # ------------------------------------------------------------------ #
    # Correlation
    # ------------------------------------------------------------------ #

    def _handle_correlation(
        self, anomaly_type: AnomalyType, timestamp: datetime
    ) -> Optional[str]:
        """Join an open correlation group, or open a new one."""
        if self.anomaly_random.random() > self.config.correlation_probability:
            return None

        # C5: ``correlation_window`` is already a ``timedelta``.
        correlation_window = self.config.correlation_window

        for correlation_id, events in self.active_correlations.items():
            if events and (timestamp - events[-1].timestamp) <= correlation_window:
                return correlation_id

        self.correlation_counter += 1
        correlation_id = f"corr_{self.correlation_counter:04d}"
        self.active_correlations[correlation_id] = []
        return correlation_id

    def _add_to_correlation(self, correlation_id: str, anomaly: AnomalyEvent) -> None:
        if correlation_id and correlation_id in self.active_correlations:
            self.active_correlations[correlation_id].append(anomaly)

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #

    def apply_anomaly_to_log(self, log_data: Record, anomaly: AnomalyEvent) -> Record:
        """Return a copy of ``log_data`` carrying ``anomaly``'s effects.

        Only CR-1 canonical field names are written (plus the opt-in annotation
        keys). The input mapping is never mutated.
        """
        record = dict(log_data)

        handler: Callable[[Record, AnomalyEvent], None] = getattr(
            self, self._handler_name
        )
        handler(record, anomaly)

        self._annotate_record(record, anomaly)
        return record

    def _apply_level_and_message(self, record: Record, anomaly: AnomalyEvent) -> None:
        """Escalate ``level`` and rewrite ``message`` from the metadata."""
        levels = _LEVELS.get(anomaly.anomaly_type)
        if levels is not None:
            low, high = levels
            record["level"] = high if anomaly.severity >= HIGH_SEVERITY else low

        template = _MESSAGES.get(anomaly.anomaly_type)
        if template is not None:
            record["message"] = template.format(**anomaly.metadata)

    def _apply_record_anomaly(self, record: Record, anomaly: AnomalyEvent) -> None:
        """Handler for ``standard``/``json``/``csv``/``logfmt``/``gelf``/``cef``."""
        self._apply_level_and_message(record, anomaly)

        response_time = anomaly.metadata.get("response_time")
        if response_time is None:
            response_time = anomaly.metadata.get("query_time_ms")
        if response_time is None:
            response_time = anomaly.metadata.get("timeout_ms")
        if response_time is not None:
            record["response_time"] = response_time

    def _apply_web_anomaly(self, record: Record, anomaly: AnomalyEvent) -> None:
        """Shared handler for ``apache_common``/``apache_combined``/``nginx``."""
        self._apply_level_and_message(record, anomaly)

        effect = _WEB_EFFECTS.get(anomaly.anomaly_type)
        if effect is not None:
            effect(self.anomaly_random, record, anomaly.metadata)

        # CR-1: ``request`` is derived, so it has to follow method/path/protocol.
        record["request"] = "{} {} {}".format(
            record.get("method", "GET"),
            record.get("path", "/"),
            record.get("protocol", "HTTP/1.1"),
        )

    def _apply_syslog_anomaly(self, record: Record, anomaly: AnomalyEvent) -> None:
        """Handler for ``syslog``: level/message plus facility and process."""
        self._apply_level_and_message(record, anomaly)
        record.update(_SYSLOG_EFFECTS.get(anomaly.anomaly_type, {}))

    def _annotate_record(self, record: Record, anomaly: AnomalyEvent) -> None:
        """A5: in-line annotation, only when explicitly requested."""
        if not self.annotate:
            return

        if self.log_format in self._NESTED_ANNOTATION_FORMATS:
            record["anomaly"] = {
                "type": anomaly.anomaly_type.value,
                "severity": anomaly.severity,
                "correlation_id": anomaly.correlation_id,
                **anomaly.metadata,
            }
            return

        # CR-4.2/#9: flat scalars for text formats - never ``str(dict)``.
        record["anomaly_type"] = anomaly.anomaly_type.value
        record["anomaly_severity"] = round(anomaly.severity, 6)
        record["anomaly_correlation_id"] = anomaly.correlation_id or ""


def _coerce_format(log_format: Union[LogFormat, str]) -> Union[LogFormat, str]:
    """``LogFormat`` when the name is known, else the raw string."""
    if isinstance(log_format, LogFormat):
        return log_format
    try:
        return LogFormat(log_format)
    except ValueError:
        return str(log_format)
