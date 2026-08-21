"""A9 / A6 - every format matches its canonical grammar, anomalies or not.

The substring assertions the old suite used are exactly why finding #7
(``[19/Aug/2026:11:32:22 ]`` - a ``%z`` on a naive datetime) shipped. Here the
Apache/nginx timestamp is round-tripped through ``strptime`` with ``%z``.
"""

import csv
import io
import json
from datetime import datetime

import pytest

from tests.conformance import patterns as P
from tests.conftest import generate_lines

pytestmark = pytest.mark.conformance

ANOMALY_MODES = [
    pytest.param([], id="no-anomalies"),
    pytest.param(
        ["--anomalies", "--anomaly-rate", "1.0"],
        id="all-anomalies",
    ),
]

LINES = 200


def _assert_no_repr(lines):
    for line in lines:
        assert P.REPR_FINGERPRINT.search(line) is None, f"python repr leaked: {line}"


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_standard(tmp_path, extra):
    lines = generate_lines(tmp_path, "standard", LINES, extra)
    assert len(lines) == LINES
    for line in lines:
        assert P.STANDARD.match(line), line
    _assert_no_repr(lines)


def test_standard_timestamp_format_option_yields_a_real_offset(tmp_path):
    lines = generate_lines(
        tmp_path,
        "standard",
        20,
        ["--format-option", "timestamp_format=%Y-%m-%dT%H:%M:%S%z"],
    )
    for line in lines:
        stamp = line.split(" - ", 1)[0]
        parsed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z")
        assert parsed.tzinfo is not None
        assert parsed.utcoffset() is not None


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_json(tmp_path, extra):
    lines = generate_lines(tmp_path, "json", LINES, extra)
    assert len(lines) == LINES
    for line in lines:
        obj = json.loads(line)
        assert {"timestamp", "level", "message"} <= set(obj)
        assert datetime.fromisoformat(obj["timestamp"]).tzinfo is not None
        # A5: no in-line label unless --annotate was asked for.
        assert "anomaly" not in obj


@pytest.mark.parametrize("extra", ANOMALY_MODES)
@pytest.mark.parametrize("fmt", ["apache_common", "apache_combined", "nginx"])
def test_web_formats(tmp_path, fmt, extra):
    lines = generate_lines(tmp_path, fmt, LINES, extra, name=f"{fmt}-web.txt")
    assert len(lines) == LINES
    pattern = P.PATTERNS[fmt]
    for line in lines:
        match = pattern.match(line)
        assert match, f"{fmt} line does not match the canonical grammar: {line}"
        # A9 / finding #7: a real %z offset, parseable by strptime.
        stamp = datetime.strptime(match.group("ts"), P.CLF_TS_FORMAT)
        assert stamp.tzinfo is not None
        assert stamp.utcoffset() is not None
        assert match.group("target").startswith("/")  # finding #17
        assert 100 <= int(match.group("status")) <= 599
        assert "  " not in line
    _assert_no_repr(lines)


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_syslog(tmp_path, extra):
    lines = generate_lines(tmp_path, "syslog", LINES, extra)
    assert len(lines) == LINES
    priorities = set()
    hosts = set()
    for line in lines:
        match = P.SYSLOG_3164.match(line)
        assert match, line
        priority = int(match.group("pri"))
        assert 0 <= priority <= 191
        priorities.add(priority)
        hosts.add(match.group("host"))
    # finding #15: the record's generated hostname wins over the constructor
    # default, so `localhost` must not be the only value we ever see.
    assert hosts != {"localhost"}
    assert len(priorities) > 1


def test_syslog_day_is_space_padded(tmp_path):
    """CR-2: RFC3164 uses a space-padded day, never ``%e`` and never ``01``."""
    lines = generate_lines(
        tmp_path,
        "syslog",
        20,
        [
            "--start-time",
            "2026-09-03T00:00:00+00:00",
            "--end-time",
            "2026-09-03T01:00:00+00:00",
        ],
        name="syslog-pad.txt",
    )
    for line in lines:
        match = P.SYSLOG_3164.match(line)
        assert match, line
        assert match.group("ts").startswith("Sep  3 "), match.group("ts")


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_csv(tmp_path, extra):
    """finding #6: CSV honors ``fields``/``delimiter`` instead of 3 hard columns.

    ``host``/``status`` are web-record fields, which ``format=csv`` records do
    not carry (only WEB_FORMATS get them), so the populated-column assertion is
    scoped to the vocabulary this record kind actually emits.
    """
    fields = ["timestamp", "level", "thread_id", "message"]
    lines = generate_lines(
        tmp_path,
        "csv",
        LINES,
        [
            "--format-options",
            json.dumps({"fields": fields, "delimiter": ";"}),
            *extra,
        ],
    )
    assert lines[0] == ";".join(fields)
    reader = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=";"))
    assert reader[0] == fields
    rows = reader[1:]
    assert len(rows) == LINES
    for row in rows:
        assert len(row) == len(fields)
        assert row[0] and row[1] and row[3]


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_logfmt(tmp_path, extra):
    lines = generate_lines(tmp_path, "logfmt", LINES, extra)
    assert len(lines) == LINES
    for line in lines:
        matches = list(P.LOGFMT_PAIR.finditer(line))
        assert matches, line
        # Tokenization must cover the whole line: no un-keyed debris.
        assert " ".join(m.group(0) for m in matches) == line, line
        keys = [m.group("k") for m in matches]
        assert len(keys) == len(set(keys)), keys
    _assert_no_repr(lines)


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_gelf(tmp_path, extra):
    lines = generate_lines(tmp_path, "gelf", LINES, extra)
    assert len(lines) == LINES
    for line in lines:
        obj = json.loads(line)
        assert obj["version"] == "1.1"
        assert obj["host"]
        assert obj["short_message"]
        assert isinstance(obj["timestamp"], (int, float))
        assert 0 <= obj["level"] <= 7
        assert "_id" not in obj  # forbidden by the GELF spec
        for key, value in obj.items():
            if key in P.GELF_SPEC_KEYS:
                continue
            assert key.startswith("_"), key
            # finding #9: additional fields are scalars, never nested objects.
            assert isinstance(value, (str, int, float, bool)), (key, value)


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_cef(tmp_path, extra):
    lines = generate_lines(tmp_path, "cef", LINES, extra)
    assert len(lines) == LINES
    for line in lines:
        match = P.CEF.match(line)
        assert match, line
        assert 0 <= int(match.group("sev")) <= 10
        assert len(match.group("name")) <= 512
        # finding #16: Name is a short label, not the whole message.
        pairs = P.parse_cef_extension(match.group("ext"))
        assert pairs, line
        keys = [key for key, _ in pairs]
        assert len(keys) == len(set(keys)), keys
        for key in keys:
            assert key in P.CEF_DICTIONARY_KEYS, key
    _assert_no_repr(lines)


@pytest.mark.parametrize("extra", ANOMALY_MODES)
def test_custom(tmp_path, extra):
    lines = generate_lines(
        tmp_path,
        "custom",
        LINES,
        ["--template", "{timestamp}|{level}|{message}", *extra],
    )
    assert len(lines) == LINES
    for line in lines:
        assert line.count("|") == 2, line
        assert "<missing:" not in line
    _assert_no_repr(lines)
