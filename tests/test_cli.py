"""Tests for CLI module.

Every ``generate`` test here runs the real generator into ``tmp_path``. The
``captured_configs`` spy (see ``conftest.py``) records the ``LogConfig`` the CLI
assembled so the wiring can still be asserted, without replacing the generator
with a ``Mock`` that never produces a log line.
"""

import json
import re
from pathlib import Path

import pytest

from logforge.__about__ import __version__
from logforge.cli import (
    analyze,
    benchmark,
    cli,
    generate,
    init_config,
    list_formats,
    validate_config,
)

#: Rich draws tables with box characters and may hard-wrap inside a cell, so
#: assertions against table content have to be whitespace-insensitive.
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def flatten(output):
    """Strip ANSI, box drawing and line wrapping from rich output."""
    text = ANSI.sub("", output)
    text = re.sub(r"[─-╿]", " ", text)
    return re.sub(r"\s+", " ", text)


@pytest.fixture
def gen(runner, tmp_path, captured_configs):
    """Invoke ``generate`` into ``tmp_path``; return (result, config, target)."""

    def _run(*args, output="out.log", expect_success=True):
        target = tmp_path / output if output else None
        argv = [str(a) for a in args]
        if target is not None:
            argv += ["--output", str(target), "--force"]
        argv += ["--no-progress"]
        result = runner.invoke(generate, argv)
        if expect_success and result.exit_code != 0:
            raise AssertionError(
                f"generate {' '.join(argv)} exited {result.exit_code}\n"
                f"{result.output}\n{result.exception!r}"
            )
        config = captured_configs[-1] if captured_configs else None
        return result, config, target

    return _run


class TestCLI:
    """Test CLI commands."""

    def test_cli_version(self, runner):
        """``--version`` reports the running code's version, not the installed
        distribution's metadata, which goes stale in an editable checkout."""
        result = runner.invoke(cli, ['--version'])
        assert result.exit_code == 0
        assert __version__ in result.output

    def test_cli_help(self, runner):
        """Test CLI help command."""
        result = runner.invoke(cli, ['--help'])
        assert result.exit_code == 0
        assert "LogForge" in result.output
        assert "generate" in result.output
        assert "benchmark" in result.output


class TestGenerateCommand:
    """Test generate command."""

    def test_generate_basic(self, gen):
        """Test basic generate command."""
        result, config, target = gen('--count', '100')
        assert result.exit_code == 0
        assert config.total_logs == 100
        assert len(target.read_text(encoding="utf-8").splitlines()) == 100

    def test_generate_with_output_file(self, gen):
        """Test generate command with output file."""
        _, config, target = gen('--count', '100', output="explicit.log")
        assert config.output.file_path == Path(target)
        assert target.exists()

    def test_generate_with_json_format(self, gen):
        """Test generate command with JSON format."""
        _, config, target = gen('--count', '100', '--format', 'json')
        assert config.output.format == 'json'
        for line in target.read_text(encoding="utf-8").splitlines():
            json.loads(line)

    def test_generate_with_compression(self, gen):
        """Test generate command with compression."""
        import gzip

        _, config, target = gen(
            '--count', '100', '--compression', 'gzip', output="out.log.gz"
        )
        assert config.output.compression == 'gzip'
        with gzip.open(target, "rt", encoding="utf-8") as handle:
            assert len(handle.read().splitlines()) == 100

    def test_generate_with_custom_fields(self, gen):
        """Test generate command with custom fields."""
        custom_fields = '{"app": "test", "version": "1.0"}'
        _, config, target = gen(
            '--count', '10', '--format', 'json', '--custom-fields', custom_fields
        )
        assert config.custom_fields == {"app": "test", "version": "1.0"}
        first = json.loads(target.read_text(encoding="utf-8").splitlines()[0])
        assert first["app"] == "test"
        assert first["version"] == "1.0"

    def test_generate_with_level_distribution(self, gen):
        """Test generate command with level distribution."""
        level_dist = '{"INFO": 0.8, "ERROR": 0.2}'
        _, config, target = gen(
            '--count', '200', '--format', 'json', '--level-dist', level_dist
        )
        assert config.level_distribution.levels == pytest.approx(
            {"INFO": 0.8, "ERROR": 0.2}
        )
        levels = {
            json.loads(line)["level"]
            for line in target.read_text(encoding="utf-8").splitlines()
        }
        assert levels <= {"INFO", "ERROR"}

    def test_generate_with_config_file(self, runner, tmp_path, captured_configs):
        """Test generate command with config file."""
        target = tmp_path / "from-config.log"
        config_data = {
            "total_logs": 500,
            "output": {"format": "json", "file_path": str(target)},
            "custom_fields": {"app": "test"},
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config_data), encoding="utf-8")

        result = runner.invoke(
            generate, ['--config', str(config_path), '--force', '--no-progress']
        )
        assert result.exit_code == 0, result.output

        config = captured_configs[-1]
        assert config.total_logs == 500
        assert config.output.format == 'json'
        assert config.custom_fields == {"app": "test"}
        assert len(target.read_text(encoding="utf-8").splitlines()) == 500

    def test_generate_validate_only(self, runner, tmp_path):
        """``--validate-only`` reports and produces nothing."""
        target = tmp_path / "never.log"
        result = runner.invoke(
            generate,
            ['--count', '100', '--output', str(target), '--validate-only'],
        )
        assert result.exit_code == 0
        assert "configuration is valid" in result.output.lower()
        assert not target.exists()

    def test_generate_with_warnings(self, gen):
        """An unpinned window plus a seed is advisory, not fatal (B10)."""
        result, _, _ = gen('--count', '10', '--seed', '42')
        assert result.exit_code == 0
        assert "warning" in result.output.lower()

    def test_generate_benchmark_mode(self, gen):
        """Test generate command in benchmark mode."""
        result, _, target = gen('--count', '100', '--benchmark')
        assert result.exit_code == 0
        assert "measured" in result.output.lower()
        assert target.exists()

    def test_generate_invalid_format(self, runner):
        """Test generate command with invalid format."""
        result = runner.invoke(
            generate, ['--count', '100', '--format', 'invalid_format']
        )
        assert result.exit_code == 2
        assert "Unknown format 'invalid_format'" in result.output
        # B12: the error has to name the alternatives.
        assert "apache_common" in result.output

    def test_generate_invalid_count(self, runner):
        """Test generate command with invalid count."""
        result = runner.invoke(generate, ['--count', '0'])
        assert result.exit_code == 2
        assert "'--count'" in result.output
        assert "x>=1" in result.output

    def test_generate_invalid_json_custom_fields(self, runner):
        """Test generate command with invalid JSON custom fields."""
        result = runner.invoke(
            generate, ['--count', '100', '--custom-fields', 'invalid_json']
        )
        assert result.exit_code != 0
        assert "Invalid JSON" in result.output

    def test_generate_invalid_json_level_dist(self, runner):
        """Test generate command with invalid JSON level distribution."""
        result = runner.invoke(
            generate, ['--count', '100', '--level-dist', 'invalid_json']
        )
        assert result.exit_code != 0
        assert "Invalid JSON" in result.output


class TestBenchmarkCommand:
    """Test benchmark command."""

    def test_benchmark_basic(self, runner):
        """Test basic benchmark command."""
        result = runner.invoke(benchmark, ['--count', '1000', '--iterations', '1'])
        assert result.exit_code == 0, result.output
        assert "Benchmark Results" in flatten(result.output)
        assert "Average logs/second: 0" not in result.output

    def test_benchmark_with_options(self, runner, tmp_path):
        """Test benchmark command with options."""
        payload = tmp_path / "bench.json"
        result = runner.invoke(
            benchmark,
            [
                '--count',
                '1000',
                '--format',
                'json',
                '--iterations',
                '2',
                '--workers',
                '4',
                '--output',
                str(payload),
            ],
        )
        assert result.exit_code == 0, result.output

        results = json.loads(payload.read_text(encoding="utf-8"))
        assert results['iterations'] == 2
        assert len(results['detailed_results']) == 2
        for entry in results['detailed_results']:
            assert entry['total_logs_generated'] == 1000

    def test_benchmark_with_output_file(self, runner, tmp_path):
        """Test benchmark command with output file."""
        payload = tmp_path / "results.json"
        result = runner.invoke(
            benchmark,
            ['--count', '1000', '--iterations', '1', '--output', str(payload)],
        )
        assert result.exit_code == 0, result.output
        assert "results saved to" in result.output.lower()
        assert str(payload) in result.output

        saved_results = json.loads(payload.read_text(encoding="utf-8"))
        # A10: the persisted numbers are measured, so they cannot be zero.
        assert saved_results['avg_logs_per_second'] > 0
        assert saved_results['avg_duration'] > 0


class TestInitConfigCommand:
    """Test init-config command."""

    def test_init_config_basic(self, runner, tmp_path):
        """Test basic init-config command."""
        temp_path = tmp_path / "config.json"
        result = runner.invoke(init_config, ['--output', str(temp_path)])
        assert result.exit_code == 0, result.output
        assert "configuration written to" in result.output.lower()
        assert str(temp_path) in result.output
        assert temp_path.exists()

        config_data = json.loads(temp_path.read_text(encoding="utf-8"))
        assert config_data['total_logs'] == 1000
        assert config_data['output']['format'] == 'standard'

    def test_init_config_refuses_to_clobber(self, runner, tmp_path):
        """B6: writing over an existing file needs ``--force``."""
        temp_path = tmp_path / "config.json"
        temp_path.write_text("{}", encoding="utf-8")

        result = runner.invoke(init_config, ['--output', str(temp_path)])
        assert result.exit_code != 0
        assert "--force" in result.output
        assert temp_path.read_text(encoding="utf-8") == "{}"

        result = runner.invoke(init_config, ['--output', str(temp_path), '--force'])
        assert result.exit_code == 0, result.output
        assert json.loads(temp_path.read_text(encoding="utf-8"))['total_logs'] == 1000

    def test_init_config_with_options(self, runner, tmp_path):
        """Test init-config command with options."""
        temp_path = tmp_path / "config.json"
        result = runner.invoke(
            init_config,
            ['--output', str(temp_path), '--format', 'json', '--count', '5000'],
        )
        assert result.exit_code == 0, result.output

        config_data = json.loads(temp_path.read_text(encoding="utf-8"))
        assert config_data['total_logs'] == 5000
        assert config_data['output']['format'] == 'json'

    def test_init_config_output_round_trips(self, runner, tmp_path):
        """B6: a generated config file has to be loadable by ``generate``."""
        config_path = tmp_path / "config.json"
        runner.invoke(init_config, ['--output', str(config_path), '--count', '25'])

        target = tmp_path / "out.log"
        result = runner.invoke(
            generate,
            [
                '--config',
                str(config_path),
                '--output',
                str(target),
                '--force',
                '--no-progress',
            ],
        )
        assert result.exit_code == 0, result.output
        assert len(target.read_text(encoding="utf-8").splitlines()) == 25


class TestValidateConfigCommand:
    """Test validate-config command."""

    def _config_file(self, tmp_path, payload):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_validate_config_valid(self, runner, tmp_path):
        """Test validate-config command with valid config."""
        config_path = self._config_file(
            tmp_path, {"total_logs": 1000, "output": {"format": "json"}}
        )
        result = runner.invoke(validate_config, [str(config_path)])
        assert result.exit_code == 0
        assert "configuration is valid" in result.output.lower()

    def test_validate_config_shows_the_resolved_window(self, runner, tmp_path):
        """B4: validation prints what the run would actually do."""
        config_path = self._config_file(
            tmp_path,
            {
                "total_logs": 100,
                "time": {
                    "start_time": "2026-01-01T00:00:00+00:00",
                    "end_time": "2026-01-01T01:00:00+00:00",
                },
            },
        )
        result = runner.invoke(validate_config, [str(config_path)])
        assert result.exit_code == 0
        flat = flatten(result.output)
        assert "2026-01-01T00:00:00+00:00" in flat
        assert "100 logs" in flat

    def test_validate_config_with_warnings(self, runner, tmp_path):
        """A config that is valid but questionable still exits 0, with advice."""
        config_path = self._config_file(
            tmp_path, {"total_logs": 1000, "seed": 42, "output": {"format": "json"}}
        )
        result = runner.invoke(validate_config, [str(config_path)])
        assert result.exit_code == 0
        assert "configuration is valid" in result.output.lower()
        assert "warning" in result.output.lower()

    def test_validate_config_invalid_file(self, runner):
        """Test validate-config command with invalid file."""
        result = runner.invoke(validate_config, ['/non/existent/file.json'])
        assert result.exit_code == 2
        assert "Configuration file not found" in result.output

    def test_validate_config_invalid_json(self, runner, tmp_path):
        """Test validate-config command with invalid JSON."""
        config_path = tmp_path / "bad.json"
        config_path.write_text("invalid json", encoding="utf-8")

        result = runner.invoke(validate_config, [str(config_path)])
        assert result.exit_code == 2
        assert "Invalid JSON" in result.output

    def test_validate_config_rejects_removed_keys(self, runner, tmp_path):
        """A15: a config written for 1.0 fails loudly, with a migration hint."""
        config_path = self._config_file(
            tmp_path, {"total_logs": 100, "time": {"interval": 5.0}}
        )
        result = runner.invoke(validate_config, [str(config_path)])
        assert result.exit_code != 0
        assert "time.interval has been removed" in flatten(result.output)


class TestListFormatsCommand:
    """Test list-formats command."""

    def test_list_formats(self, runner):
        """Test list-formats command."""
        result = runner.invoke(list_formats)
        assert result.exit_code == 0
        flat = flatten(result.output)
        assert "Available log formats" in flat
        assert "standard" in flat
        assert "json" in flat
        assert "apache_common" in flat

    def test_list_formats_shows_descriptions(self, runner):
        """Test that list-formats shows descriptions."""
        result = runner.invoke(list_formats)
        assert result.exit_code == 0
        flat = flatten(result.output)
        assert "One JSON object per line" in flat
        assert "Apache Common Log Format" in flat

    def test_list_formats_covers_every_format(self, runner):
        """B2: the table is generated from the format registry, not hand-written."""
        from tests.conftest import ALL_FORMATS

        flat = flatten(runner.invoke(list_formats).output)
        for fmt in ALL_FORMATS:
            assert fmt in flat, fmt


class TestAnalyzeCommand:
    """#18 - ``analyze`` reports what it read, and nothing more."""

    def _file(self, tmp_path, lines, name="sample.log"):
        path = tmp_path / name
        path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        return path

    def test_analyze_reads_at_most_the_requested_lines(self, runner, tmp_path):
        path = self._file(tmp_path, [f"line {i}" for i in range(100)])
        result = runner.invoke(analyze, [str(path), '-n', '10'])
        assert result.exit_code == 0, result.output
        flat = flatten(result.output)
        assert "Lines read 10" in flat

    def test_analyze_does_not_pad_past_eof(self, runner, tmp_path):
        """The bug: a 3-line file used to report 10 lines, 7 of them invented."""
        path = self._file(tmp_path, ["aaa", "bbbbb", "ccccccc"])
        result = runner.invoke(analyze, [str(path), '-n', '50'])
        assert result.exit_code == 0, result.output
        flat = flatten(result.output)
        assert "Lines read 3" in flat
        assert "Blank lines 0" in flat
        assert "Average line length 5.0" in flat  # (3 + 5 + 7) / 3
        assert "Shortest / longest 3 / 7" in flat
        assert "First line aaa" in flat

    def test_analyze_counts_blank_lines_it_actually_read(self, runner, tmp_path):
        path = self._file(tmp_path, ["one", "", "   ", "four"])
        flat = flatten(runner.invoke(analyze, [str(path)]).output)
        assert "Lines read 4" in flat
        assert "Blank lines 2" in flat

    def test_analyze_says_so_when_the_file_is_empty(self, runner, tmp_path):
        path = self._file(tmp_path, [])
        result = runner.invoke(analyze, [str(path)])
        assert result.exit_code == 0, result.output
        assert "is empty" in flatten(result.output)

    def test_analyze_rejects_a_missing_file(self, runner, tmp_path):
        result = runner.invoke(analyze, [str(tmp_path / "nope.log")])
        assert result.exit_code != 0
        assert "does not exist" in flatten(result.output)


class TestAnomalyParameters:
    """Test CLI anomaly parameters."""

    def test_generate_with_seed(self, gen):
        """Test generate command with seed parameter."""
        _, config, _ = gen('--count', '10', '--seed', '42')
        assert config.seed == 42

    def test_generate_with_anomalies_enabled(self, gen):
        """Test generate command with anomalies enabled."""
        _, config, _ = gen('--count', '10', '--anomalies')
        assert config.anomaly_config.enabled is True

    def test_generate_with_anomaly_rate(self, gen):
        """Test generate command with custom anomaly rate."""
        _, config, _ = gen('--count', '10', '--anomalies', '--anomaly-rate', '0.2')
        assert config.anomaly_config.enabled is True
        assert config.anomaly_config.base_rate == 0.2

    def test_anomaly_rate_alone_does_not_enable_injection(self, gen):
        """Characterization: ``--anomaly-rate`` needs ``--anomalies`` to do anything.

        The rate lands in the config but injection stays off and nothing is
        said about it, so ``--anomaly-rate 1.0`` on its own is a silent no-op.
        Reported to the CLI cluster; this test pins today's behaviour so a fix
        (enable injection, or reject the lone flag) shows up here.
        """
        _, config, target = gen(
            '--count', '50', '--format', 'json', '--anomaly-rate', '1.0'
        )
        assert config.anomaly_config.base_rate == 1.0
        assert config.anomaly_config.enabled is False
        lines = target.read_text(encoding="utf-8").splitlines()
        assert all("anomaly" not in json.loads(line) for line in lines)

    def test_generate_with_anomaly_config_file(self, runner, tmp_path, gen):
        """Test generate command with anomaly config file."""
        anomaly_config_path = tmp_path / "anomalies.json"
        anomaly_config_path.write_text(
            json.dumps({"enabled": True, "base_rate": 0.15}), encoding="utf-8"
        )

        _, config, _ = gen(
            '--count', '10', '--anomaly-config', str(anomaly_config_path)
        )
        assert config.anomaly_config.enabled is True
        assert config.anomaly_config.base_rate == 0.15

    def test_invalid_anomaly_rate(self, runner):
        """Test generate command with invalid anomaly rate."""
        result = runner.invoke(
            generate,
            ['--count', '10', '--anomalies', '--anomaly-rate', '1.5', '--no-progress'],
        )
        assert result.exit_code == 2
        assert "'--anomaly-rate'" in result.output
        assert "0.0<=x<=1.0" in result.output

    def test_anomaly_config_file_not_found(self, runner):
        """Test generate command with missing anomaly config file."""
        result = runner.invoke(
            generate,
            [
                '--count',
                '10',
                '--anomaly-config',
                '/non/existent/file.json',
                '--no-progress',
            ],
        )
        assert result.exit_code == 2
        assert "/non/existent/file.json" in result.output

    def test_combined_anomaly_parameters(self, gen):
        """Test generate command with multiple anomaly parameters."""
        _, config, target = gen(
            '--count',
            '100',
            '--seed',
            '123',
            '--anomalies',
            '--anomaly-rate',
            '0.3',
            '--format',
            'json',
        )
        assert config.seed == 123
        assert config.anomaly_config.enabled is True
        assert config.anomaly_config.base_rate == 0.3
        assert config.output.format == "json"
        assert len(target.read_text(encoding="utf-8").splitlines()) == 100

    def test_seed_determinism_via_cli(self, runner, tmp_path):
        """A2: same seed and pinned window => byte-identical files."""
        from tests.conftest import PINNED_WINDOW

        paths = []
        for name in ("first.json", "second.json"):
            target = tmp_path / name
            result = runner.invoke(
                generate,
                [
                    '--count',
                    '200',
                    '--seed',
                    '42',
                    '--format',
                    'json',
                    *PINNED_WINDOW,
                    '--output',
                    str(target),
                    '--force',
                    '--no-progress',
                ],
            )
            assert result.exit_code == 0, result.output
            paths.append(target)

        assert paths[0].read_bytes() == paths[1].read_bytes()

    def test_generate_help_includes_anomaly_options(self, runner):
        """Test that generate help includes anomaly options."""
        result = runner.invoke(generate, ['--help'])
        assert result.exit_code == 0
        flat = flatten(result.output)
        assert "--seed" in flat
        assert "--anomalies" in flat
        assert "--anomaly-rate" in flat
        assert "--anomaly-config" in flat
        assert "--annotate" in flat
        assert "seed" in flat.lower()
