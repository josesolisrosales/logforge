"""A1 - ``generate()`` must never close ``sys.stdout``.

This is the regression that 75 pytest errors and both shipped examples hung
off. The autouse guard in ``conftest.py`` covers the whole suite; these tests
pin the specific behaviour, in-process and in a subprocess.
"""

import subprocess
import sys

import pytest

from logforge.core.config import LogConfig
from logforge.core.generator import LogGenerator

README_QUICKSTART = (
    "from logforge import LogGenerator, LogConfig; "
    "LogGenerator(LogConfig(total_logs=3, output={'format':'json'})).generate(); "
    "print('AFTER')"
)


def test_generate_twice_in_one_process_keeps_stdout_open(capsys):
    for _ in range(2):
        LogGenerator(LogConfig(total_logs=5)).generate()
        assert sys.stdout.closed is False

    captured = capsys.readouterr()
    assert len(captured.out.strip().splitlines()) == 10


def test_generate_survives_file_descriptor_level_capture(capfd):
    LogGenerator(LogConfig(total_logs=5)).generate()
    assert sys.stdout.closed is False
    captured = capfd.readouterr()
    assert len(captured.out.strip().splitlines()) == 5


def test_get_output_file_does_not_own_stdout():
    generator = LogGenerator(LogConfig(total_logs=5))
    managed = generator._get_output_file(None)
    assert managed.stream is sys.stdout
    assert managed.owned is False
    managed.close()
    assert sys.stdout.closed is False


@pytest.mark.smoke
def test_readme_quickstart_in_a_subprocess():
    proc = subprocess.run(
        [sys.executable, "-c", README_QUICKSTART],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == "AFTER"
    assert "I/O operation on closed file" not in proc.stderr
    assert "Traceback" not in proc.stderr


def test_owned_file_handle_is_flushed_and_closed(tmp_path):
    """Ownership works in both directions: A1 must not leak the file case."""
    target = tmp_path / "out.txt"

    config = LogConfig(total_logs=5, output={"file_path": target})
    LogGenerator(config).generate()
    assert len(target.read_text(encoding="utf-8").splitlines()) == 5

    appending = LogConfig(
        total_logs=5, output={"file_path": target, "if_exists": "append"}
    )
    LogGenerator(appending).generate()
    assert len(target.read_text(encoding="utf-8").splitlines()) == 10
