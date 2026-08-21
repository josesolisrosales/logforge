"""A5 - anomaly labels live out of band, and the join is exact.

Default output carries no ``anomaly`` key at all: label leakage is the bug, not
a feature. ``--annotate`` opts back in, and the annotated run is what proves the
sidecar's line numbers point where they claim to.
"""

import csv
import io
import json
from datetime import datetime, timezone

import pytest

from logforge.core.formats import DEFAULT_CSV_FIELDS
from logforge.core.labels import LABEL_FIELDS, LabelWriter
from logforge.generators.anomalies import ANNOTATION_FIELDS
from tests.conftest import END, SEED, START, digest, lines_of

# CR-5: keys in this order, `line` 1-based and counting a header row.
CR5_KEYS = ["line", "timestamp", "type", "severity", "correlation_id"]

COUNT = 2000


def _generate(run_cli, tmp_path, name, fmt="json", extra=(), labels="labels.jsonl"):
    out = tmp_path / name
    labels_path = tmp_path / labels if labels else None
    args = [
        "generate",
        "-c",
        str(COUNT),
        "-f",
        fmt,
        "--seed",
        str(SEED),
        "--start-time",
        START,
        "--end-time",
        END,
        "-o",
        str(out),
        "--force",
        "--no-progress",
        "-q",
        "--anomalies",
        "--anomaly-rate",
        "0.2",
    ]
    if labels_path is not None:
        args += ["--labels-out", str(labels_path)]
    args += [str(a) for a in extra]
    run_cli(*args)
    return out, labels_path


def _records(path):
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert "\n\n" not in text
    return [json.loads(line) for line in text.splitlines()]


def test_s1_s2_sidecar_is_jsonl_with_the_cr5_schema(tmp_path, run_cli):
    _out, labels = _generate(run_cli, tmp_path, "out.txt")
    records = _records(labels)
    assert records
    for record in records:
        assert list(record) == CR5_KEYS
    assert list(LABEL_FIELDS) == CR5_KEYS


def test_s3_line_numbers_are_one_based_and_count_the_header(tmp_path, run_cli):
    out, labels = _generate(run_cli, tmp_path, "out.csv", fmt="csv")
    records = _records(labels)
    physical = lines_of(out)
    assert physical[0].startswith("timestamp")  # header is line 1
    assert min(r["line"] for r in records) >= 2
    for record in records:
        assert 1 <= record["line"] <= len(physical)


def test_s4_s7_records_are_sorted_and_resolvable(tmp_path, run_cli):
    out, labels = _generate(run_cli, tmp_path, "out.txt")
    records = _records(labels)
    physical = lines_of(out)
    numbers = [r["line"] for r in records]
    assert numbers == sorted(numbers)
    assert len(numbers) == len(set(numbers))
    for record in records:
        assert physical[record["line"] - 1].strip()


def _marker(fmt, line):
    """Does this line carry an in-line anomaly label?"""
    if fmt == "json":
        return '"anomaly"' in line
    if fmt == "gelf":
        # GELF additional fields are `_`-prefixed and scalar (finding #9), so the
        # label is three flat keys rather than a nested `_anomaly` object.
        return '"_anomaly_type"' in line
    if fmt == "cef":
        return "anomalyType" in line
    if fmt == "csv":
        # `--annotate` widens the column list, so the header *names* the
        # annotation columns while only a populated cell is a real label.
        columns = next(csv.reader([line]))
        tail = columns[len(DEFAULT_CSV_FIELDS) :]
        return bool(any(tail)) and tail != list(ANNOTATION_FIELDS)
    return "anomaly_type" in line


# Formats whose grammar has room for extra keys. Fixed-layout grammars
# (apache_*, nginx, standard, syslog) have nowhere to put an annotation, so for
# them the oracle is the byte-identity half only.
MARKER_FORMATS = ["json", "logfmt", "gelf", "cef", "csv"]
FIXED_LAYOUT_FORMATS = ["standard", "apache_common", "nginx", "syslog"]


@pytest.mark.parametrize("fmt", MARKER_FORMATS)
def test_s5_annotate_oracle(tmp_path, run_cli, fmt):
    """The format-agnostic join oracle.

    Same seed, twice: once plain, once with ``--annotate``. The sidecars must be
    byte-identical, every sidecar-referenced line must carry the marker, and no
    other line may.
    """
    plain_out, plain_labels = _generate(
        run_cli, tmp_path, f"plain-{fmt}.txt", fmt=fmt, labels=f"plain-{fmt}.jsonl"
    )
    ann_out, ann_labels = _generate(
        run_cli,
        tmp_path,
        f"ann-{fmt}.txt",
        fmt=fmt,
        extra=["--annotate"],
        labels=f"ann-{fmt}.jsonl",
    )

    assert digest(plain_labels) == digest(ann_labels)

    records = _records(ann_labels)
    marked = {r["line"] for r in records}
    plain_lines = lines_of(plain_out)
    annotated_lines = lines_of(ann_out)
    assert len(plain_lines) == len(annotated_lines)

    for number, line in enumerate(annotated_lines, start=1):
        has_marker = _marker(fmt, line)
        if number in marked:
            assert has_marker, f"line {number} of {fmt} carries no label"
        else:
            assert not has_marker, f"line {number} of {fmt} leaked a label"

    # A5 default: no label anywhere without --annotate.
    for line in plain_lines:
        assert not _marker(fmt, line)


@pytest.mark.parametrize("fmt", FIXED_LAYOUT_FORMATS)
def test_s5_sidecar_is_independent_of_annotation(tmp_path, run_cli, fmt):
    """--annotate must not perturb the label stream, in any format."""
    plain_out, plain_labels = _generate(
        run_cli, tmp_path, f"plain-{fmt}.txt", fmt=fmt, labels=f"plain-{fmt}.jsonl"
    )
    _ann_out, ann_labels = _generate(
        run_cli,
        tmp_path,
        f"ann-{fmt}.txt",
        fmt=fmt,
        extra=["--annotate"],
        labels=f"ann-{fmt}.jsonl",
    )
    assert digest(plain_labels) == digest(ann_labels)
    for line in lines_of(plain_out):
        assert "anomaly" not in line


def test_s6_record_count_matches_stats_json(tmp_path, run_cli):
    out = tmp_path / "out.txt"
    labels = tmp_path / "labels.jsonl"
    stats = tmp_path / "stats.json"
    run_cli(
        "generate",
        "-c",
        str(COUNT),
        "-f",
        "json",
        "--seed",
        str(SEED),
        "--start-time",
        START,
        "--end-time",
        END,
        "-o",
        str(out),
        "--force",
        "--no-progress",
        "-q",
        "--anomalies",
        "--anomaly-rate",
        "0.2",
        "--labels-out",
        str(labels),
        "--stats-json",
        str(stats),
    )
    payload = json.loads(stats.read_text(encoding="utf-8"))
    records = _records(labels)
    assert len(records) == payload["anomalies_injected"]
    assert 0 < len(records) < COUNT


def test_s8_sidecar_timestamp_matches_the_referenced_line(tmp_path, run_cli):
    out, labels = _generate(run_cli, tmp_path, "out.txt", fmt="json")
    physical = lines_of(out)
    start = datetime.fromisoformat(START)
    end = datetime.fromisoformat(END)
    for record in _records(labels):
        line = json.loads(physical[record["line"] - 1])
        line_ts = datetime.fromisoformat(line["timestamp"])
        label_ts = datetime.fromisoformat(record["timestamp"])
        assert label_ts.replace(microsecond=0) == line_ts.replace(microsecond=0)
        assert start <= label_ts <= end


def test_s9_line_numbers_index_the_decompressed_stream(tmp_path, run_cli):
    out, labels = _generate(
        run_cli, tmp_path, "out.txt.gz", extra=["--compression", "gzip"]
    )
    physical = lines_of(out)
    records = _records(labels)
    assert len(physical) == COUNT
    for record in records:
        assert json.loads(physical[record["line"] - 1])


def test_s10_rotation_line_numbers(tmp_path, run_cli):
    """A12 rotation: nothing is lost while parts stay under rotation_count."""
    _out, labels = _generate(
        run_cli, tmp_path, "rot.txt", extra=["--max-file-size", "100KB"]
    )
    parts = sorted(tmp_path.glob("rot.txt*"))
    assert len(parts) > 1, "100KB should have forced at least one rotation"
    total = sum(len(lines_of(part)) for part in parts)
    assert total == COUNT
    records = _records(labels)
    assert records
    numbers = [r["line"] for r in records]
    assert numbers == sorted(numbers)
    assert max(numbers) <= COUNT


def test_s12_sidecar_is_deterministic(tmp_path, run_cli):
    _o1, l1 = _generate(run_cli, tmp_path, "a.txt", labels="a.jsonl")
    _o2, l2 = _generate(run_cli, tmp_path, "b.txt", labels="b.jsonl")
    assert digest(l1) == digest(l2)


def test_s13_no_sidecar_and_no_label_by_default(tmp_path, run_cli):
    out, labels = _generate(run_cli, tmp_path, "out.txt", labels=None)
    assert labels is None
    assert not list(tmp_path.glob("*.jsonl"))
    for line in lines_of(out):
        assert "anomaly" not in line


def test_s14_annotate_without_sidecar_and_nested_label_path(tmp_path, run_cli):
    out, _ = _generate(
        run_cli, tmp_path, "annotated.txt", extra=["--annotate"], labels=None
    )
    assert any('"anomaly"' in line for line in lines_of(out))

    nested = tmp_path / "deep" / "nested" / "labels.jsonl"
    _out2, labels = _generate(
        run_cli, tmp_path, "out2.txt", labels="deep/nested/labels.jsonl"
    )
    assert nested.exists()
    assert labels == nested


class TestLabelWriter:
    """The writer itself, at the seams the CLI cannot reach."""

    def test_a_writer_with_no_path_is_a_no_op(self, tmp_path):
        with LabelWriter() as writer:
            assert writer.enabled is False
            writer.write({"line": 1})
            writer.write_event(1, object())  # would explode if it were used
            writer.flush()
        assert not list(tmp_path.iterdir())

    def test_writing_before_open_is_an_error_not_a_silent_drop(self, tmp_path):
        writer = LabelWriter(tmp_path / "labels.jsonl")
        with pytest.raises(RuntimeError, match="not open"):
            writer.write({"line": 1})

    def test_if_exists_error_refuses_a_non_empty_sidecar(self, tmp_path):
        path = tmp_path / "labels.jsonl"
        path.write_text('{"line": 1}\n', encoding="utf-8")
        with pytest.raises(FileExistsError, match="--force"):
            LabelWriter(path).open()

        # An existing *empty* file is not a clobber risk.
        empty = tmp_path / "empty.jsonl"
        empty.touch()
        with LabelWriter(empty) as writer:
            writer.write({"line": 1, "type": "failed_auth"})
        assert empty.read_text(encoding="utf-8").count("\n") == 1

    def test_overwrite_truncates_and_append_keeps(self, tmp_path):
        path = tmp_path / "labels.jsonl"
        path.write_text('{"line": 99}\n', encoding="utf-8")

        with LabelWriter(path, if_exists="overwrite") as writer:
            writer.write({"line": 1})
        assert "99" not in path.read_text(encoding="utf-8")

        with LabelWriter(path, if_exists="append") as writer:
            writer.write({"line": 2})
        assert len(path.read_text(encoding="utf-8").splitlines()) == 2

    def test_append_suppresses_a_second_csv_header(self, tmp_path):
        path = tmp_path / "labels.csv"
        with LabelWriter(path, labels_format="csv") as writer:
            writer.write({"line": 1, "type": "failed_auth", "severity": 0.5})
        with LabelWriter(path, labels_format="csv", if_exists="append") as writer:
            writer.write({"line": 2, "type": "high_latency", "severity": 0.9})

        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
        assert rows[0] == list(LABEL_FIELDS)
        assert [row[0] for row in rows[1:]] == ["1", "2"]

    def test_jsonl_keeps_extra_keys_and_normalizes_datetimes(self, tmp_path):
        path = tmp_path / "labels.jsonl"
        moment = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
        with LabelWriter(path) as writer:
            writer.write({"line": 1, "timestamp": moment, "extra": "kept"})
            assert writer.count == 1

        record = json.loads(path.read_text(encoding="utf-8"))
        assert record["timestamp"] == moment.isoformat()
        assert record["extra"] == "kept"
        # CR-5 order first, extras after.
        assert list(record)[: len(LABEL_FIELDS)] == list(LABEL_FIELDS)

    def test_a_directory_in_the_way_is_not_mistaken_for_a_sidecar(self, tmp_path):
        """``stat`` succeeds on a directory; only a regular file is a clobber."""
        path = tmp_path / "labels.jsonl"
        path.mkdir()
        with pytest.raises(OSError):
            LabelWriter(path).open()


def test_csv_sidecar_uses_the_same_field_order(tmp_path, run_cli):
    _out, labels = _generate(
        run_cli,
        tmp_path,
        "out.txt",
        extra=["--labels-format", "csv"],
        labels="labels.csv",
    )
    rows = list(csv.reader(io.StringIO(labels.read_text(encoding="utf-8"))))
    assert rows[0] == CR5_KEYS
    assert len(rows) > 1
    for row in rows[1:]:
        assert len(row) == len(CR5_KEYS)
        assert int(row[0]) >= 1
