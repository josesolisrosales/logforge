"""A6 / A13 - an injected anomaly changes the rendered line, in every format.

Pre-1.1 the injector wrote ``status_code``/``ip``/``url`` - names no formatter
reads - so ``--anomalies`` was a byte-for-byte no-op on Apache and Nginx
(finding #8). The oracle here is deliberately format-agnostic: same seed, same
pinned window, anomaly rate 0.0 vs 1.0, and the bytes must move.
"""

import csv
import json

import pytest

from logforge.core.config import (
    AnomalyConfig,
    AnomalyType,
    AnomalyTypeConfig,
    LogConfig,
)
from logforge.generators.anomalies import (
    ANNOTATION_FIELDS,
    ANOMALY_EFFECTS,
    AnomalyInjector,
)
from tests.conformance import patterns as P
from tests.conftest import ALL_FORMATS, SEED, generate_lines

LINES = 200

# `custom` needs a template before it can render anything at all.
EXTRA_PER_FORMAT = {"custom": ["--template", "{timestamp}|{level}|{message}"]}


def _lines(tmp_path, fmt, extra=()):
    return generate_lines(
        tmp_path,
        fmt,
        LINES,
        [*EXTRA_PER_FORMAT.get(fmt, []), *extra],
        name=f"{fmt}-{'anom' if extra else 'plain'}.txt",
    )


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_n1_anomalies_change_the_line_in_every_format(tmp_path, fmt):
    plain = _lines(tmp_path, fmt)
    injected = _lines(tmp_path, fmt, ["--anomalies", "--anomaly-rate", "1.0"])

    # A header row (csv) is identical by construction; compare the payload.
    offset = 1 if fmt == "csv" else 0
    plain_body, injected_body = plain[offset:], injected[offset:]
    assert len(plain_body) == len(injected_body) == LINES

    differing = sum(1 for a, b in zip(plain_body, injected_body) if a != b)
    assert (
        differing >= 0.9 * LINES
    ), f"{fmt}: only {differing}/{LINES} lines changed at anomaly_rate=1.0"


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_n2_anomalous_lines_still_match_their_grammar(tmp_path, fmt):
    """An anomaly may not corrupt the format it is rendered into."""
    injected = _lines(tmp_path, fmt, ["--anomalies", "--anomaly-rate", "1.0"])
    pattern = P.PATTERNS.get(fmt)
    if pattern is None:
        pytest.skip(f"{fmt} has no line grammar; covered by test_format_conformance")
    for line in injected:
        assert pattern.match(line), f"anomalous {fmt} line broke the grammar: {line}"


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_n3_annotation_never_leaks_a_python_repr(tmp_path, fmt):
    """finding #9: annotations flatten to scalars, never ``str(dict)``."""
    annotated = _lines(
        tmp_path, fmt, ["--anomalies", "--anomaly-rate", "1.0", "--annotate"]
    )
    for line in annotated:
        assert P.REPR_FINGERPRINT.search(line) is None, line
        assert "AnomalyType." not in line
        assert "<AnomalyEvent" not in line


def test_n3_json_annotation_is_a_structured_object(tmp_path):
    annotated = _lines(
        tmp_path, "json", ["--anomalies", "--anomaly-rate", "1.0", "--annotate"]
    )
    for line in annotated:
        anomaly = json.loads(line)["anomaly"]
        assert isinstance(anomaly, dict)
        assert anomaly["type"] in set(AnomalyType)
        assert 0.0 <= anomaly["severity"] <= 1.0


def test_n3_text_annotation_is_flattened_to_scalar_keys(tmp_path):
    annotated = _lines(
        tmp_path, "logfmt", ["--anomalies", "--anomaly-rate", "1.0", "--annotate"]
    )
    for line in annotated:
        pairs = dict((m.group("k"), m.group("v")) for m in P.LOGFMT_PAIR.finditer(line))
        assert pairs["anomaly_type"] in set(AnomalyType)
        assert 0.0 <= float(pairs["anomaly_severity"].strip('"')) <= 1.0
        assert "anomaly" not in pairs  # the nested object must not appear


def test_n3_gelf_annotation_uses_scalar_additional_fields(tmp_path):
    """GELF allows only scalar additional fields, so it takes the flat path."""
    annotated = _lines(
        tmp_path, "gelf", ["--anomalies", "--anomaly-rate", "1.0", "--annotate"]
    )
    for line in annotated:
        record = json.loads(line)
        # A nested object here would be JSON-encoded into an unqueryable blob.
        assert "_anomaly" not in record
        assert record["_anomaly_type"] in set(AnomalyType)
        assert 0.0 <= float(record["_anomaly_severity"]) <= 1.0


def test_n3_csv_annotation_is_reachable_through_the_column_list(tmp_path):
    """A fixed-column format must widen its columns or ``--annotate`` does nothing."""
    annotated = _lines(
        tmp_path, "csv", ["--anomalies", "--anomaly-rate", "1.0", "--annotate"]
    )
    header = next(csv.reader([annotated[0]]))
    assert header[-3:] == list(ANNOTATION_FIELDS)
    for row in annotated[1:]:
        columns = next(csv.reader([row]))
        assert len(columns) == len(header)
        assert columns[-3] in set(AnomalyType)
        assert 0.0 <= float(columns[-2]) <= 1.0


def test_n3_csv_keeps_its_default_columns_without_annotate(tmp_path):
    plain = _lines(tmp_path, "csv", ["--anomalies", "--anomaly-rate", "1.0"])
    assert next(csv.reader([plain[0]])) == ["timestamp", "level", "message"]


def test_n3_explicit_csv_fields_win_over_the_annotation_columns(tmp_path):
    """If the caller named the columns, the caller owns them."""
    annotated = _lines(
        tmp_path,
        "csv",
        [
            "--anomalies",
            "--anomaly-rate",
            "1.0",
            "--annotate",
            "--format-option",
            'fields=["timestamp","message"]',
        ],
    )
    assert next(csv.reader([annotated[0]])) == ["timestamp", "message"]


def test_n3_annotation_fields_constant_matches_what_the_injector_writes():
    """The CSV column widening reads this constant; drift would re-break it."""
    injector = _injector(AnomalyType.HIGH_LATENCY, fmt="csv", annotate=True)
    resolved = injector.resolved
    base = {"timestamp": resolved.start, "level": "INFO", "message": "m"}
    event = injector.generate_anomaly(resolved.start, base)
    assert event is not None
    annotated = injector.apply_anomaly_to_log(dict(base), event)
    written = {key for key in annotated if key.startswith("anomaly")}
    assert written == set(ANNOTATION_FIELDS)


# ---------------------------------------------------------------------------
# A13 - no hollow anomaly types
# ---------------------------------------------------------------------------


def test_n4_every_anomaly_type_has_an_effect_entry():
    assert set(ANOMALY_EFFECTS) == set(AnomalyType)


@pytest.mark.parametrize("anomaly_type", list(AnomalyType), ids=lambda t: t.value)
def test_n4_no_anomaly_type_is_a_silent_no_op(anomaly_type):
    """The A13 ratchet: an empty entry means "accepted and does nothing"."""
    formats = ANOMALY_EFFECTS[anomaly_type]
    assert formats, f"{anomaly_type.value} changes no format's output"
    assert formats <= set(ALL_FORMATS)


def _injector(anomaly_type, fmt="json", annotate=False):
    config = LogConfig(
        total_logs=10,
        seed=SEED,
        output={"format": fmt, "annotate_anomalies": annotate},
        anomaly_config=AnomalyConfig(
            enabled=True,
            base_rate=1.0,
            seed=SEED,
            anomaly_types={anomaly_type: AnomalyTypeConfig(weight=1.0)},
            format_mappings={},
        ),
    )
    return AnomalyInjector(config, fmt, config.resolve_time())


@pytest.mark.parametrize("anomaly_type", list(AnomalyType), ids=lambda t: t.value)
def test_n5_every_type_contributes_type_specific_metadata(anomaly_type):
    injector = _injector(anomaly_type)
    resolved = injector.resolved
    event = injector.generate_anomaly(resolved.start, {"level": "INFO", "message": "m"})
    assert event is not None, anomaly_type
    assert event.anomaly_type is anomaly_type
    extra = set(event.metadata) - {"severity"}
    assert extra, f"{anomaly_type.value} produced no type-specific metadata"
    assert 0.0 <= event.severity <= 1.0


@pytest.mark.parametrize("anomaly_type", list(AnomalyType), ids=lambda t: t.value)
def test_n5_every_type_moves_the_record(anomaly_type):
    """Each type must alter the canonical record, not merely annotate it."""
    injector = _injector(anomaly_type)
    resolved = injector.resolved
    base = {
        "timestamp": resolved.start,
        "level": "INFO",
        "message": "baseline message",
    }
    event = injector.generate_anomaly(resolved.start, base)
    assert event is not None
    modified = injector.apply_anomaly_to_log(dict(base), event)
    assert modified != base
    # A5: no in-line label unless annotation was requested.
    assert "anomaly" not in modified


@pytest.mark.parametrize("anomaly_type", list(AnomalyType), ids=lambda t: t.value)
def test_n5_web_records_use_the_canonical_vocabulary(anomaly_type):
    """CR-1: the injector writes ``status``/``host``/``path``, never ``status_code``."""
    injector = _injector(anomaly_type, fmt="apache_common")
    resolved = injector.resolved
    base = {
        "timestamp": resolved.start,
        "level": "INFO",
        "message": "m",
        "host": "10.0.0.1",
        "ident": "-",
        "authuser": "-",
        "method": "GET",
        "path": "/index.html",
        "protocol": "HTTP/1.1",
        "request": "GET /index.html HTTP/1.1",
        "status": 200,
        "size": 123,
        "referer": "-",
        "user_agent": "curl/8",
        "response_time": 1.5,
    }
    event = injector.generate_anomaly(resolved.start, base)
    assert event is not None
    modified = injector.apply_anomaly_to_log(dict(base), event)
    forbidden = {"status_code", "ip", "url", "response_size", "user"}
    assert not forbidden & set(modified), sorted(forbidden & set(modified))
