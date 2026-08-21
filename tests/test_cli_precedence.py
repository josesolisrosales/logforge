"""A4 - precedence is defaults < config file < flags actually typed.

The mechanism must be ``click.Context.get_parameter_source() == COMMANDLINE``,
not ``if value != default``. The reproducer is P1: ``--config cfg.json -c 1000``
where the file says 500. A sentinel implementation returns 500 whenever the
typed value happens to equal the Click default, so ``EQUAL_TO_DEFAULT`` cases
are in the matrix on purpose.
"""

import json
from typing import Any

import pytest

from tests.conftest import digest


class Case:
    """One flag, its dotted config path, and the three layer values."""

    def __init__(self, flag, dotted, cli_value, file_value, default, extra=()):
        self.flag = flag
        self.dotted = dotted
        self.cli_value = cli_value
        self.file_value = file_value
        self.default = default
        self.extra = list(extra)

    @property
    def id(self):
        return self.dotted


# `cli_value == default` for count/format/batch-size/jitter: those are the
# sentinel-killers.
CASES = [
    Case("--count", "total_logs", 1000, 500, 1000),
    Case("--format", "output.format", "standard", "json", "standard"),
    Case("--batch-size", "performance.batch_size", 10000, 250, 10000),
    Case("--jitter", "time.jitter", 0.1, 0.4, 0.1),
    Case("--workers", "performance.workers", 2, 4, None),
    Case("--seed", "seed", 42, 99, None),
    Case("--rate", "time.rate", 5.0, 2.0, None),
    # Compression is only legal with a file target (OQ-4).
    Case("--compression", "output.compression", "gzip", "bz2", None, ("-o", "out.log")),
]

EQUAL_TO_DEFAULT = [c for c in CASES if c.cli_value == c.default]
assert EQUAL_TO_DEFAULT, "the sentinel-killer half of P1 must not be empty"


def _dig(mapping, dotted):
    node = mapping
    for part in dotted.split("."):
        node = node[part]
    return node


def _write_config(tmp_path, dotted, value):
    data: dict[str, Any] = {}
    node = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _extra(tmp_path, case):
    return [str(tmp_path / a) if a.endswith(".log") else a for a in case.extra]


def _resolve(run_cli, *args):
    result = run_cli("generate", *args, "--print-config")
    payload = json.loads(result.output[result.output.index("{") :])
    return payload["config"], payload["origins"], result


def _assert_value(config, dotted, expected):
    actual = _dig(config, dotted)
    if isinstance(expected, float):
        assert actual == pytest.approx(expected)
    else:
        assert actual == expected


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_p1_command_line_beats_config_file(tmp_path, run_cli, case):
    cfg = _write_config(tmp_path, case.dotted, case.file_value)
    config, origins, _ = _resolve(
        run_cli,
        "--config",
        str(cfg),
        case.flag,
        str(case.cli_value),
        *_extra(tmp_path, case),
    )
    _assert_value(config, case.dotted, case.cli_value)
    assert origins[case.dotted] == "cli"


@pytest.mark.parametrize("case", EQUAL_TO_DEFAULT, ids=lambda c: c.id)
def test_p1_sentinel_reproducer(tmp_path, run_cli, case):
    """Tier 2 #13 verbatim: the typed value equals the default and still wins."""
    cfg = _write_config(tmp_path, case.dotted, case.file_value)
    config, origins, _ = _resolve(
        run_cli, "--config", str(cfg), case.flag, str(case.default)
    )
    _assert_value(config, case.dotted, case.default)
    assert origins[case.dotted] == "cli"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_p2_config_file_beats_default(tmp_path, run_cli, case):
    cfg = _write_config(tmp_path, case.dotted, case.file_value)
    config, origins, _ = _resolve(
        run_cli, "--config", str(cfg), *_extra(tmp_path, case)
    )
    _assert_value(config, case.dotted, case.file_value)
    assert origins[case.dotted] == "config-file"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_p3_default_applies_when_neither_is_present(tmp_path, run_cli, case):
    config, origins, _ = _resolve(run_cli)
    if case.default is not None:
        _assert_value(config, case.dotted, case.default)
    assert origins[case.dotted] == "default"


def test_p4_every_leaf_has_exactly_one_known_origin(tmp_path, run_cli):
    cfg = _write_config(tmp_path, "output.format", "json")
    config, origins, _ = _resolve(run_cli, "--config", str(cfg), "-c", "7")
    assert origins
    assert set(origins.values()) <= {"cli", "env", "config-file", "default"}
    assert origins["total_logs"] == "cli"
    assert origins["output.format"] == "config-file"
    assert origins["time.jitter"] == "default"

    def leaves(node, prefix=""):
        if isinstance(node, dict) and node:
            for key, value in node.items():
                yield from leaves(value, f"{prefix}{key}.")
        else:
            yield prefix.rstrip(".")

    assert set(leaves(config)) <= set(origins)


def test_p5_print_config_generates_nothing(tmp_path, run_cli):
    target = tmp_path / "should-not-exist.txt"
    result = run_cli("generate", "-c", "10", "-o", str(target), "--print-config", "-q")
    assert result.exit_code == 0
    assert not target.exists()
    json.loads(result.output[result.output.index("{") :])


def test_p6_dry_run_generates_nothing_and_shows_origins(tmp_path, run_cli):
    target = tmp_path / "should-not-exist.txt"
    result = run_cli("generate", "-c", "10", "-o", str(target), "--dry-run")
    assert result.exit_code == 0
    assert not target.exists()
    assert "Origin" in result.output


def test_p7_print_config_round_trip_reproduces_the_bytes(tmp_path, run_cli):
    args = [
        "generate",
        "-c",
        "200",
        "-f",
        "json",
        "--seed",
        "20260820",
        "--start-time",
        "2026-01-01T00:00:00+00:00",
        "--end-time",
        "2026-01-01T01:00:00+00:00",
    ]
    first = tmp_path / "first.txt"
    run_cli(*args, "-o", str(first), "--force", "--no-progress", "-q")

    result = run_cli(*args, "--print-config", "-q")
    payload = json.loads(result.output[result.output.index("{") :])
    resolved = tmp_path / "resolved.json"
    resolved.write_text(json.dumps(payload["config"]), encoding="utf-8")

    second = tmp_path / "second.txt"
    run_cli(
        "generate",
        "--config",
        str(resolved),
        "-o",
        str(second),
        "--force",
        "--no-progress",
        "-q",
    )
    assert digest(first) == digest(second)


def test_p8_no_env_origin_while_the_env_layer_is_deferred(run_cli):
    """P8: the env layer is not in 1.1.0, so ``origins`` must never say "env"."""
    _config, origins, _ = _resolve(run_cli)
    assert "env" not in set(origins.values())
