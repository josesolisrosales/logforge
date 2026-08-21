"""Data generators for realistic log content.

Two rules govern this module:

* **No global RNG.** Every draw comes from an injected :class:`random.Random`
  and :class:`faker.Faker` instance, so nothing here mutates process state
  (A7). The generator core re-seeds those instances once per record, which is
  what makes output independent of batch size (A2).
* **One name per concept.** The emitted keys are exactly the canonical record
  vocabulary from CR-1 - ``host``/``authuser``/``size``/``referer``/
  ``user_agent``/``method``/``path``/``protocol``. The old alias set
  (``remote_addr``, ``remote_user``, ``body_bytes_sent``, ``http_referer``,
  ``http_user_agent``, ``ip``, ``url``, ``status_code``, ``response_size``) is
  gone; formatters read the canonical names only.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from faker import Faker

if TYPE_CHECKING:  # pragma: no cover - typing only
    from logforge.core.config import LogConfig

#: ``message_templates`` key used when a level has no list of its own.
FALLBACK_TEMPLATE_KEY = "*"

#: Request line parts. ``GET`` is repeated to keep it the common case.
HTTP_METHODS = ("GET", "GET", "GET", "GET", "POST", "POST", "PUT", "DELETE")
HTTP_PROTOCOL = "HTTP/1.1"


class _TemplateVars(Dict[str, Any]):
    """Lazily-resolved placeholder map for ``str.format_map``.

    A placeholder with no provider renders as itself (``{unknown}``) instead of
    raising, so user-supplied templates never crash generation.
    """

    def __init__(self, providers: Dict[str, Callable[[], Any]]) -> None:
        super().__init__()
        self._providers = providers

    def __missing__(self, key: str) -> Any:
        provider = self._providers.get(key)
        value = provider() if provider is not None else "{" + key + "}"
        self[key] = value
        return value


class DataGenerator:
    """Generate realistic log field values from instance-local RNGs.

    Args:
        config: The active :class:`~logforge.core.config.LogConfig`.
        rng: RNG to draw from. A private one is created when omitted.
        fake: Faker instance to draw from. A private one is created when
            omitted. Both are shared with the caller on purpose: the generator
            re-seeds them per record.
    """

    def __init__(
        self,
        config: "LogConfig",
        rng: Optional[random.Random] = None,
        fake: Optional[Faker] = None,
    ) -> None:
        self.config = config
        seed = getattr(config, "seed", None)

        self.rng = rng if rng is not None else random.Random(seed)
        if fake is not None:
            self.fake = fake
        else:
            self.fake = Faker()
            if seed is not None:
                self.fake.seed_instance(seed)

        # A7: the template vocabulary is config-owned, not hardcoded here.
        self.message_templates: Dict[str, List[str]] = {
            level: list(templates)
            for level, templates in config.message_templates.items()
        }

        self._pregenerate_data()
        self._template_providers = self._build_template_providers()

    # ------------------------------------------------------------------ #
    # Pre-generated pools
    # ------------------------------------------------------------------ #

    def _pregenerate_data(self) -> None:
        """Pre-generate value pools so per-record work stays cheap."""
        self.ip_addresses = [str(self.fake.ipv4_private()) for _ in range(1000)]
        self.user_agents = [self.fake.user_agent() for _ in range(100)]

        # CR-1 / #17: a request path always starts with '/'.
        self.paths = ["/" + self.fake.uri_path().lstrip("/") for _ in range(500)]

        self.hostnames = [self.fake.hostname() for _ in range(200)]
        self.usernames = [self.fake.user_name() for _ in range(300)]

        # Most requests are unauthenticated ('-' in CLF).
        self.authusers = ["-"] + self.usernames[:10]
        self.referers = ["-"] + [self.fake.uri() for _ in range(100)]

        # HTTP status codes with a realistic distribution.
        self.http_status_codes = [
            200,
            200,
            200,
            200,
            200,
            200,
            200,
            200,
            404,
            404,
            404,
            500,
            500,
            301,
            302,
            403,
            401,
            503,
            502,
        ]

        # Response sizes (bytes).
        self.response_sizes = [
            1024,
            2048,
            4096,
            8192,
            16384,
            32768,
            65536,
            1000,
            1500,
            3000,
            5000,
            10000,
            25000,
            50000,
        ]

        self.process_names = [
            "nginx",
            "apache2",
            "httpd",
            "sshd",
            "systemd",
            "kernel",
            "docker",
            "python",
            "java",
            "nodejs",
            "postgres",
            "mysql",
            "redis",
            "mongodb",
            "elasticsearch",
            "logstash",
            "kibana",
        ]

        self.syslog_facilities = [
            0,
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            16,
            17,
            18,
            19,
            20,
            21,
            22,
            23,
        ]

    def _build_template_providers(self) -> Dict[str, Callable[[], Any]]:
        """Placeholder name -> value factory, all drawing from ``self.rng``."""
        rng = self.rng
        return {
            "user_id": lambda: rng.choice(self.usernames),
            "username": lambda: rng.choice(self.usernames),
            "query_time": lambda: rng.randint(10, 5000),
            "response_time": lambda: rng.randint(5, 2000),
            "memory_usage": lambda: rng.randint(100, 2000),
            "memory_percent": lambda: rng.randint(50, 95),
            "cache_key": lambda: f"key_{rng.randint(1000, 9999)}",
            "item_count": lambda: rng.randint(1, 1000),
            "batch_size": lambda: rng.randint(10, 500),
            "api_endpoint": lambda: (
                f"/api/v1/{rng.choice(['users', 'products', 'orders'])}"
            ),
            "endpoint": lambda: (
                f"/api/{rng.choice(['users', 'products', 'orders', 'auth'])}"
            ),
            "filename": lambda: (
                f"{rng.choice(['data', 'config', 'log'])}."
                f"{rng.choice(['txt', 'json', 'xml'])}"
            ),
            "host": lambda: rng.choice(self.hostnames),
            "port": lambda: rng.choice([80, 443, 8080, 3000, 5432, 3306]),
            "ip_address": lambda: rng.choice(self.ip_addresses),
            "service_name": lambda: rng.choice(self.process_names),
            "item_id": lambda: f"item_{rng.randint(1000, 9999)}",
            "config_file": lambda: f"config.{rng.choice(['json', 'yaml', 'ini'])}",
            "disk_usage": lambda: rng.randint(80, 99),
            "component": lambda: rng.choice(
                ["auth", "db", "cache", "api", "worker", "scheduler"]
            ),
            "operation": lambda: rng.choice(
                ["fetch", "insert", "update", "delete", "sync", "flush"]
            ),
            "error_message": lambda: rng.choice(
                [
                    "Connection refused",
                    "Timeout",
                    "Invalid credentials",
                    "Permission denied",
                    "Resource not found",
                ]
            ),
            "error_details": lambda: rng.choice(
                [
                    "Invalid format",
                    "Missing required field",
                    "Value out of range",
                    "Malformed request",
                    "Unsupported operation",
                ]
            ),
            "query_error": lambda: rng.choice(
                [
                    "Syntax error",
                    "Table not found",
                    "Column not found",
                    "Constraint violation",
                    "Connection timeout",
                ]
            ),
        }

    # ------------------------------------------------------------------ #
    # Record fields
    # ------------------------------------------------------------------ #

    def templates_for(self, level: str) -> List[str]:
        """Templates for ``level``, falling back to the ``'*'`` list (A7)."""
        templates = self.message_templates.get(level)
        if not templates:
            templates = self.message_templates.get(FALLBACK_TEMPLATE_KEY)
        if not templates:
            available = ", ".join(sorted(self.message_templates)) or "none"
            raise ValueError(
                f"No message_templates entry for level '{level}' and no "
                f'"{FALLBACK_TEMPLATE_KEY}" fallback list. Configured levels: '
                f"{available}."
            )
        return templates

    def generate_message(self, level: str) -> str:
        """Render a message template for ``level``."""
        template = self.rng.choice(self.templates_for(level))
        return template.format_map(_TemplateVars(self._template_providers))

    def generate_web_log_fields(self) -> Dict[str, Any]:
        """Canonical web/access fields (CR-1)."""
        rng = self.rng
        method = rng.choice(HTTP_METHODS)
        path = rng.choice(self.paths)
        return {
            "host": rng.choice(self.ip_addresses),
            "ident": "-",
            "authuser": rng.choice(self.authusers),
            "method": method,
            "path": path,
            "protocol": HTTP_PROTOCOL,
            "request": f"{method} {path} {HTTP_PROTOCOL}",
            "status": rng.choice(self.http_status_codes),
            "size": rng.choice(self.response_sizes),
            "referer": rng.choice(self.referers),
            "user_agent": rng.choice(self.user_agents),
            "response_time": round(rng.uniform(1.0, 5000.0), 3),
        }

    def generate_syslog_fields(self) -> Dict[str, Any]:
        """Canonical syslog fields (CR-1); the formatter reads them."""
        rng = self.rng
        return {
            "hostname": rng.choice(self.hostnames),
            "process": rng.choice(self.process_names),
            "pid": rng.randint(1000, 9999),
            "facility": rng.choice(self.syslog_facilities),
        }

    def generate_additional_fields(self) -> Dict[str, Any]:
        """Optional enrichment fields, each with its own probability."""
        rng = self.rng
        fields: Dict[str, Any] = {}

        if rng.random() < 0.3:
            fields["thread_id"] = rng.randint(1, 32)

        if rng.random() < 0.2:
            fields["session_id"] = str(self.fake.uuid4())

        if rng.random() < 0.1:
            fields["error_code"] = rng.choice(
                ["ERR001", "ERR002", "ERR003", "WARN001", "WARN002"]
            )

        if rng.random() < 0.3:
            fields["component"] = rng.choice(
                ["auth", "db", "cache", "api", "worker", "scheduler"]
            )

        if rng.random() < 0.2:
            fields["request_id"] = str(self.fake.uuid4())

        if rng.random() < 0.1:
            fields["trace_id"] = str(self.fake.uuid4())

        return fields


__all__ = ["FALLBACK_TEMPLATE_KEY", "HTTP_METHODS", "HTTP_PROTOCOL", "DataGenerator"]
