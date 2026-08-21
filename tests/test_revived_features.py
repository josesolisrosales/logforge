"""A7 / A8 / A14-validation - config that used to be decorative now bites.

Every option here was accepted and silently ignored before the refactor:
``message_templates`` (A7), ``output.format_options`` (A8), and the time-window
knobs. The point of each test is *observable effect*, not "the flag parses".
"""

import json
from datetime import datetime, timedelta

import pytest

from logforge.core.config import LogConfig
from logforge.core.formats import FormatterFactory
from logforge.core.generator import LogGenerator
from tests.conftest import PINNED_WINDOW, SEED, START, generate_lines, lines_of

# ---------------------------------------------------------------------------
# F1 / F2 - message_templates (A7)
# ---------------------------------------------------------------------------

TEMPLATES = {
    "*": ["MARKER-{user_id}-OK"],
    "ERROR": ["ERR-{error_message}"],
}


def _templates_file(tmp_path, payload=None):
    path = tmp_path / "templates.json"
    path.write_text(json.dumps(payload or TEMPLATES), encoding="utf-8")
    return path


def test_f1_message_templates_file_is_actually_used(tmp_path):
    lines = generate_lines(
        tmp_path,
        "standard",
        200,
        ["--message-templates", str(_templates_file(tmp_path))],
    )
    messages = [line.split(" - ", 2)[2] for line in lines]
    assert all(m.startswith(("MARKER-", "ERR-")) for m in messages), messages[:3]

    # The placeholder is substituted, and not with one frozen value.
    users = {
        m[len("MARKER-") : -len("-OK")] for m in messages if m.startswith("MARKER")
    }
    assert len(users) >= 5, users
    assert not any("{" in m for m in messages)


def test_f1_message_templates_via_the_python_api(capsys):
    config = LogConfig(
        total_logs=25,
        seed=SEED,
        message_templates={"*": ["API-{ip_address}"]},
    )
    LogGenerator(config).generate()
    messages = [
        line.split(" - ", 2)[2] for line in capsys.readouterr().out.strip().splitlines()
    ]
    assert len(messages) == 25
    assert all(m.startswith("API-") for m in messages)
    assert len({m for m in messages}) > 1


def test_f1_level_without_a_template_and_without_a_fallback_is_an_error(
    tmp_path, run_cli
):
    path = _templates_file(tmp_path, {"INFO": ["only-info"]})
    result = run_cli(
        "generate",
        "-c",
        "50",
        "--message-templates",
        str(path),
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "message_templates" in result.output
    # It must name the levels it cannot render, not just say "invalid".
    assert "DEBUG" in result.output and "WARNING" in result.output


def test_f2_unknown_placeholder_renders_literally_and_never_crashes(tmp_path):
    """``_TemplateVars.__missing__``: an unknown key renders as itself.

    The design draft wanted a ``ConfigError`` naming the placeholder; the
    shipped contract (CONTRACT.md A7) does not require it, and the data cluster
    chose "never crash generation" instead. This test pins the *implemented*
    behaviour so the choice is visible rather than accidental.
    """
    lines = generate_lines(
        tmp_path,
        "standard",
        20,
        ["--message-templates", str(_templates_file(tmp_path, {"*": ["x-{nope}-y"]}))],
    )
    assert lines
    for line in lines:
        assert line.endswith("x-{nope}-y")


def test_f1_level_dist_steers_which_templates_are_reachable(tmp_path):
    lines = generate_lines(
        tmp_path,
        "standard",
        100,
        [
            "--message-templates",
            str(_templates_file(tmp_path)),
            "--level-dist",
            json.dumps({"ERROR": 1.0}),
        ],
    )
    assert all(" - ERROR - ERR-" in line for line in lines)


# ---------------------------------------------------------------------------
# F3 / F4 - format_options reach the formatter (A8)
# ---------------------------------------------------------------------------


def test_f3_custom_template_from_the_template_flag(tmp_path):
    lines = generate_lines(tmp_path, "custom", 20, ["--template", "{level}::{message}"])
    assert len(lines) == 20
    for line in lines:
        assert line.count("::") == 1
        assert line.split("::", 1)[0] in {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }


def test_f3_custom_template_from_format_options_json(tmp_path):
    lines = generate_lines(
        tmp_path,
        "custom",
        20,
        ["--format-options", json.dumps({"template": "{level}::{message}"})],
        name="opts.txt",
    )
    assert all(line.count("::") == 1 for line in lines)


def test_f3_custom_template_via_the_python_api(capsys):
    config = LogConfig(
        total_logs=5,
        seed=SEED,
        output={"format": "custom", "format_options": {"template": "T|{message}"}},
    )
    LogGenerator(config).generate()
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 5
    assert all(line.startswith("T|") for line in lines)


def test_f4_custom_without_a_template_names_the_missing_option(run_cli):
    result = run_cli(
        "generate",
        "-c",
        "5",
        "-f",
        "custom",
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "format_options" in result.output
    assert "template" in result.output


def test_f4_unknown_format_option_is_rejected_not_swallowed(run_cli):
    result = run_cli(
        "generate",
        "-c",
        "5",
        "-f",
        "json",
        "--format-option",
        "nonsense=1",
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "nonsense" in result.output


# ---------------------------------------------------------------------------
# F5 - CSV options
# ---------------------------------------------------------------------------


def test_f5_csv_fields_and_delimiter_change_the_bytes(tmp_path):
    default = generate_lines(tmp_path, "csv", 20, name="default.csv")
    custom = generate_lines(
        tmp_path,
        "csv",
        20,
        [
            "--format-options",
            json.dumps({"fields": ["level", "message"], "delimiter": "\t"}),
        ],
        name="custom.csv",
    )
    assert default[0] == "timestamp,level,message"
    assert custom[0] == "level\tmessage"
    assert len(custom) == 21
    for row in custom[1:]:
        assert row.count("\t") >= 1


# ---------------------------------------------------------------------------
# F6 - syslog options: explicit pins, record otherwise (CR-1 / #15)
# ---------------------------------------------------------------------------


def test_f6_syslog_options_reach_generated_output(tmp_path):
    """A8: an option that generated records always override is a dead option."""
    pinned = generate_lines(
        tmp_path,
        "syslog",
        60,
        ["--format-option", "hostname=web-01", "--format-option", "facility=4"],
        name="syslog-pinned.txt",
    )
    for line in pinned:
        assert line.startswith("<3")  # facility 4 * 8 + severity 0..7
        assert " web-01 " in line

    # Unpinned, the generated per-record hostname is what shows up.
    default = generate_lines(tmp_path, "syslog", 60, name="syslog-default.txt")
    hostnames = {line.split()[3] for line in default}
    assert len(hostnames) > 1, hostnames
    assert "web-01" not in hostnames


def test_f6_the_record_wins_when_no_syslog_option_was_given():
    """finding #15: the *default* must never override a record's own value."""
    formatter = FormatterFactory.create_formatter("syslog")
    entry = {
        "timestamp": datetime.fromisoformat(START),
        "level": "INFO",
        "message": "hello",
        "hostname": "db-9",
        "facility": 1,
        "process": "cron",
        "pid": 77,
    }
    line = formatter.format(entry)
    assert line.startswith("<14>")  # facility 1 * 8 + severity 6
    assert " db-9 cron[77]: hello" in line


def test_f6_syslog_facility_option_is_validated(run_cli):
    result = run_cli(
        "generate",
        "-c",
        "5",
        "-f",
        "syslog",
        "--format-option",
        "facility=99",
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "facility" in result.output


# ---------------------------------------------------------------------------
# F7 - GELF / CEF options
# ---------------------------------------------------------------------------


def test_f7_gelf_host_option_reaches_every_line(tmp_path):
    lines = generate_lines(
        tmp_path, "gelf", 30, ["--format-option", "host=collector-1"]
    )
    for line in lines:
        assert json.loads(line)["host"] == "collector-1"


def test_f7_gelf_pretty_is_not_a_gelf_option(run_cli):
    result = run_cli(
        "generate",
        "-c",
        "5",
        "-f",
        "gelf",
        "--format-option",
        "pretty=true",
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0


def test_f7_cef_header_options_reach_every_line(tmp_path):
    lines = generate_lines(
        tmp_path,
        "cef",
        30,
        [
            "--format-options",
            json.dumps(
                {
                    "device_vendor": "ACME",
                    "device_product": "WAF",
                    "device_version": "9.9",
                    "signature_id": "100",
                }
            ),
        ],
    )
    for line in lines:
        assert line.startswith("CEF:0|ACME|WAF|9.9|100|")


def test_f7_json_pretty_option_is_honored(tmp_path, run_cli):
    target = tmp_path / "pretty.json"
    run_cli(
        "generate",
        "-c",
        "3",
        "-f",
        "json",
        "--format-option",
        "pretty=true",
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
    )
    text = target.read_text(encoding="utf-8")
    # Pretty output is multi-line per record, so 3 records means > 3 lines.
    assert len(text.splitlines()) > 3
    assert json.loads(text.split("}\n")[0] + "}")


# ---------------------------------------------------------------------------
# F8 / F9 / F10 - the time window
# ---------------------------------------------------------------------------


def _timestamps(lines):
    return [datetime.fromisoformat(json.loads(line)["timestamp"]) for line in lines]


def test_f8_start_and_end_time_bound_every_record(tmp_path):
    lines = generate_lines(tmp_path, "json", 500, [], name="window.json")
    start = datetime.fromisoformat(START)
    end = start + timedelta(hours=1)
    stamps = _timestamps(lines)
    assert stamps == sorted(stamps)
    for stamp in stamps:
        assert start <= stamp <= end
    # The window is actually spanned, not collapsed onto `start`.
    assert stamps[-1] - stamps[0] > timedelta(minutes=50)


def test_f9_duration_derives_the_end_of_the_window(tmp_path, run_cli):
    target = tmp_path / "dur.json"
    run_cli(
        "generate",
        "-c",
        "200",
        "-f",
        "json",
        "--seed",
        str(SEED),
        "--start-time",
        START,
        "--duration",
        "30m",
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
    )
    start = datetime.fromisoformat(START)
    stamps = _timestamps(lines_of(target))
    assert start <= stamps[0]
    assert stamps[-1] <= start + timedelta(minutes=30)
    assert stamps[-1] - stamps[0] > timedelta(minutes=25)


@pytest.mark.parametrize(
    ("flag_value", "expected_spacing"),
    [("4", 0.25), ("120/m", 0.5), ("1/s", 1.0)],
)
def test_f10_rate_sets_the_mean_spacing(
    tmp_path, run_cli, flag_value, expected_spacing
):
    target = tmp_path / "rate.json"
    run_cli(
        "generate",
        "-c",
        "100",
        "-f",
        "json",
        "--seed",
        str(SEED),
        "--start-time",
        START,
        "--rate",
        flag_value,
        "--jitter",
        "0",
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
    )
    stamps = _timestamps(lines_of(target))
    assert len(stamps) == 100
    deltas = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
    mean = sum(deltas) / len(deltas)
    assert mean == pytest.approx(expected_spacing, rel=0.05), deltas[:5]


def test_f10_over_specified_volume_is_rejected(tmp_path, run_cli):
    """count + duration + rate over-determine the window: say so, don't guess."""
    target = tmp_path / "both.json"
    result = run_cli(
        "generate",
        "-c",
        "100",
        "-f",
        "json",
        "--seed",
        str(SEED),
        "--start-time",
        START,
        "--rate",
        "10",
        "--duration",
        "1h",
        "-o",
        str(target),
        "--force",
        "--no-progress",
        "-q",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "total_logs" in result.output
    assert "time.duration" in result.output and "time.rate" in result.output
    assert not target.exists()


# ---------------------------------------------------------------------------
# F11 - compression
# ---------------------------------------------------------------------------


def test_f11_compression_to_stdout_is_a_hard_error(run_cli):
    result = run_cli(
        "generate",
        "-c",
        "5",
        "--compression",
        "gzip",
        "-q",
        "--no-progress",
        expect_success=False,
    )
    assert result.exit_code != 0
    assert "compression" in result.output
    assert "file_path" in result.output or "--output" in result.output


@pytest.mark.parametrize(
    ("codec", "suffix"), [("gzip", ".gz"), ("bz2", ".bz2"), ("lzma", ".xz")]
)
def test_f11_compression_to_a_file_round_trips(tmp_path, run_cli, codec, suffix):
    target = tmp_path / f"out{suffix}"
    run_cli(
        "generate",
        "-c",
        "50",
        "-f",
        "json",
        "--seed",
        str(SEED),
        *PINNED_WINDOW,
        "-o",
        str(target),
        "--compression",
        codec,
        "--force",
        "--no-progress",
        "-q",
    )
    assert target.exists()
    assert target.read_bytes()[:1] != b"{"  # really compressed
    lines = lines_of(target)
    assert len(lines) == 50
    assert all(json.loads(line)["message"] for line in lines)
