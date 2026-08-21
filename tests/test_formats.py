"""Tests for log format module."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from logforge.core.formats import (
    ApacheCombinedFormatter,
    ApacheCommonFormatter,
    CEFFormatter,
    CSVFormatter,
    CustomFormatter,
    FormatterFactory,
    GELFFormatter,
    JSONFormatter,
    LogfmtFormatter,
    LogFormat,
    NginxFormatter,
    StandardFormatter,
    SyslogFormatter,
)


class TestStandardFormatter:
    """Test StandardFormatter class."""

    def test_basic_format(self):
        """Test basic formatting."""
        formatter = StandardFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "2023-01-01 12:00:00" in result
        assert "INFO" in result
        assert "Test message" in result

    def test_custom_timestamp_format(self):
        """Test custom timestamp format."""
        formatter = StandardFormatter(timestamp_format="%Y-%m-%d")
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "2023-01-01" in result
        assert "12:00:00" not in result

    def test_no_headers(self):
        """Test that standard formatter has no headers."""
        formatter = StandardFormatter()
        assert formatter.get_headers() is None

    def test_string_timestamp(self):
        """Test formatting with string timestamp."""
        formatter = StandardFormatter()
        log_entry = {
            "timestamp": "2023-01-01 12:00:00",  # String instead of datetime
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "2023-01-01 12:00:00" in result
        assert "INFO" in result
        assert "Test message" in result


class TestJSONFormatter:
    """Test JSONFormatter class."""

    def test_basic_format(self):
        """Test basic JSON formatting."""
        formatter = JSONFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        parsed = json.loads(result)

        assert parsed["timestamp"] == "2023-01-01T12:00:00"
        assert parsed["level"] == "INFO"
        assert parsed["message"] == "Test message"

    def test_pretty_format(self):
        """Test pretty JSON formatting."""
        formatter = JSONFormatter(pretty=True)
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "\n" in result  # Pretty format should have newlines
        assert "  " in result  # Pretty format should have indentation

    def test_complex_data(self):
        """Test formatting complex data structures."""
        formatter = JSONFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
            "data": {"key": "value", "number": 42},
            "list": [1, 2, 3],
        }

        result = formatter.format(log_entry)
        parsed = json.loads(result)

        assert parsed["data"]["key"] == "value"
        assert parsed["data"]["number"] == 42
        assert parsed["list"] == [1, 2, 3]


class TestApacheCommonFormatter:
    """Test ApacheCommonFormatter class."""

    def test_basic_format(self):
        """Test basic Apache Common Log format."""
        formatter = ApacheCommonFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "host": "192.168.1.1",
            "request": "GET /index.html HTTP/1.1",
            "status": 200,
            "size": 1024,
        }

        result = formatter.format(log_entry)
        assert "192.168.1.1" in result
        assert "GET /index.html HTTP/1.1" in result
        assert "200" in result
        assert "1024" in result

    def test_default_values(self):
        """Test default values for missing fields."""
        formatter = ApacheCommonFormatter()
        log_entry = {"timestamp": datetime(2023, 1, 1, 12, 0, 0)}

        result = formatter.format(log_entry)
        assert "127.0.0.1" in result  # default host
        assert "GET / HTTP/1.1" in result  # default request
        assert "200" in result  # default status
        assert result.endswith(" 200 0")  # default size, not an invented 1024

    def test_missing_timestamp_is_an_error(self):
        """CR-2: a formatter never invents a timestamp."""
        with pytest.raises(ValueError, match="no 'timestamp' field"):
            ApacheCommonFormatter().format({"host": "127.0.0.1"})

    def test_request_is_rebuilt_from_canonical_parts(self):
        """CR-1: ``method``/``path``/``protocol`` compose the request line."""
        formatter = ApacheCommonFormatter()
        result = formatter.format(
            {
                "timestamp": datetime(2023, 1, 1, 12, 0, 0),
                "method": "POST",
                "path": "/submit",
                "protocol": "HTTP/1.1",
            }
        )
        assert '"POST /submit HTTP/1.1"' in result

    def test_aware_timestamp_renders_a_real_offset(self):
        """finding #7: ``%z`` on a naive datetime used to render as nothing."""
        formatter = ApacheCommonFormatter()
        result = formatter.format(
            {
                "timestamp": datetime(
                    2023,
                    1,
                    1,
                    12,
                    0,
                    0,
                    tzinfo=timezone(timedelta(hours=5, minutes=30)),
                ),
            }
        )
        assert "[01/Jan/2023:12:00:00 +0530]" in result
        assert " ]" not in result

    def test_string_timestamp(self):
        """Test Apache Common format with string timestamp."""
        formatter = ApacheCommonFormatter()
        log_entry = {
            "timestamp": "2023-01-01 12:00:00",  # String instead of datetime
            "host": "192.168.1.1",
        }

        result = formatter.format(log_entry)
        assert "192.168.1.1" in result
        assert "[2023-01-01 12:00:00]" in result


class TestApacheCombinedFormatter:
    """Test ApacheCombinedFormatter class."""

    def test_basic_format(self):
        """Test basic Apache Combined Log format."""
        formatter = ApacheCombinedFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "host": "192.168.1.1",
            "request": "GET /index.html HTTP/1.1",
            "status": 200,
            "size": 1024,
            "referer": "http://example.com",
            "user_agent": "Mozilla/5.0",
        }

        result = formatter.format(log_entry)
        assert "192.168.1.1" in result
        assert "GET /index.html HTTP/1.1" in result
        assert "200" in result
        assert "1024" in result
        assert "http://example.com" in result
        assert "Mozilla/5.0" in result


class TestNginxFormatter:
    """Test NginxFormatter class."""

    def test_basic_format(self):
        """CR-1: nginx reads ``host``/``size``, not ``remote_addr``/
        ``body_bytes_sent``.
        """
        formatter = NginxFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "host": "192.168.1.1",
            "request": "GET /index.html HTTP/1.1",
            "status": 200,
            "size": 1024,
            "referer": "-",
            "user_agent": "curl/8",
        }

        result = formatter.format(log_entry)
        assert "192.168.1.1" in result
        assert "GET /index.html HTTP/1.1" in result
        assert "200" in result
        assert "1024" in result
        assert result.endswith('"-" "curl/8"')

    def test_pre_canonical_field_names_are_not_read(self):
        """The old vocabulary must not silently produce a plausible line (#8)."""
        formatter = NginxFormatter()
        result = formatter.format(
            {
                "timestamp": datetime(2023, 1, 1, 12, 0, 0),
                "remote_addr": "192.168.1.1",
                "body_bytes_sent": 1024,
            }
        )
        assert "192.168.1.1" not in result
        assert result.startswith("127.0.0.1 - - ")

    def test_string_timestamp(self):
        """Test Nginx format with string timestamp."""
        formatter = NginxFormatter()
        log_entry = {
            "timestamp": "2023-01-01 12:00:00",  # String instead of datetime
            "host": "192.168.1.1",
        }

        result = formatter.format(log_entry)
        assert "192.168.1.1" in result
        assert "[2023-01-01 12:00:00]" in result


class TestSyslogFormatter:
    """Test SyslogFormatter class."""

    def test_basic_format(self):
        """Test basic syslog format."""
        formatter = SyslogFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        # CR-2: RFC3164 uses a space-padded day, never a zero-padded one.
        assert "Jan  1 12:00:00" in result
        assert "localhost" in result
        assert "Test message" in result
        assert result.startswith("<134>")

    def test_record_fields_win_when_no_option_was_given(self):
        """CR-1/finding #15: the default must never override a record value."""
        formatter = SyslogFormatter()
        base = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }
        with_record = base | {
            "hostname": "db-9",
            "facility": 1,
            "process": "cron",
            "pid": 77,
        }
        result = formatter.format(with_record)
        assert result.startswith("<14>")  # facility 1 * 8 + severity 6
        assert " db-9 cron[77]: Test message" in result

    def test_explicit_options_pin_every_line(self):
        """An advertised option that a record can override does nothing (#5/#6)."""
        formatter = SyslogFormatter(facility=4, hostname="web-01")
        entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
            "hostname": "db-9",
            "facility": 1,
            "process": "cron",
            "pid": 77,
        }
        result = formatter.format(entry)
        assert result.startswith("<38>")  # facility 4 * 8 + severity 6
        # `process`/`pid` have no option, so they still come from the record.
        assert " web-01 cron[77]: Test message" in result

    def test_out_of_range_record_facility_falls_back(self):
        formatter = SyslogFormatter()
        result = formatter.format(
            {
                "timestamp": datetime(2023, 1, 1, 12, 0, 0),
                "level": "INFO",
                "message": "m",
                "facility": 99,
            }
        )
        assert result.startswith("<134>")

    def test_hostname_and_tag_stay_single_tokens(self):
        formatter = SyslogFormatter()
        result = formatter.format(
            {
                "timestamp": datetime(2023, 1, 1, 12, 0, 0),
                "level": "INFO",
                "message": "m",
                "hostname": "two words",
                "process": "my proc[1]",
            }
        )
        assert " two-words my-proc1[1]: m" in result

    def test_custom_facility(self):
        """Test custom facility."""
        formatter = SyslogFormatter(facility=24)
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        # Priority = facility * 8 + severity
        # INFO severity = 6, so priority = 24 * 8 + 6 = 198
        assert "<198>" in result

    def test_string_timestamp(self):
        """Test Syslog format with string timestamp."""
        formatter = SyslogFormatter()
        log_entry = {
            "timestamp": "2023-01-01 12:00:00",  # String instead of datetime
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "localhost" in result
        assert "Test message" in result
        assert "2023-01-01 12:00:00" in result


class TestCSVFormatter:
    """Test CSVFormatter class."""

    def test_basic_format(self):
        """Test basic CSV format."""
        formatter = CSVFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "2023-01-01T12:00:00" in result
        assert "INFO" in result
        assert "Test message" in result
        assert "," in result

    def test_custom_fields(self):
        """Test custom fields."""
        formatter = CSVFormatter(fields=["level", "message"])
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert result == "INFO,Test message"

    def test_headers(self):
        """Test CSV headers."""
        formatter = CSVFormatter(fields=["timestamp", "level", "message"])
        headers = formatter.get_headers()
        assert headers == "timestamp,level,message"

    def test_escaping(self):
        """Test CSV escaping."""
        formatter = CSVFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test, message with comma",
        }

        result = formatter.format(log_entry)
        assert '"Test, message with comma"' in result


class TestLogfmtFormatter:
    """Test LogfmtFormatter class."""

    def test_basic_format(self):
        """Test basic logfmt format."""
        formatter = LogfmtFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "timestamp=2023-01-01T12:00:00" in result
        assert "level=INFO" in result
        assert "message=\"Test message\"" in result

    def test_value_quoting(self):
        """Test value quoting for spaces."""
        formatter = LogfmtFormatter()
        log_entry = {"key1": "value with spaces", "key2": "simple_value"}

        result = formatter.format(log_entry)
        assert 'key1="value with spaces"' in result
        assert 'key2=simple_value' in result


class TestGELFFormatter:
    """Test GELFFormatter class."""

    def test_basic_format(self):
        """Test basic GELF format."""
        formatter = GELFFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        parsed = json.loads(result)

        assert parsed["version"] == "1.1"
        assert parsed["host"] == "localhost"
        assert parsed["level"] == 6  # INFO severity
        assert parsed["short_message"] == "Test message"
        assert isinstance(parsed["timestamp"], (int, float))

    def test_custom_fields(self):
        """Test custom fields with underscore prefix."""
        formatter = GELFFormatter()
        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
            "custom_field": "custom_value",
        }

        result = formatter.format(log_entry)
        parsed = json.loads(result)

        assert parsed["_custom_field"] == "custom_value"


class TestCEFFormatter:
    """Test CEFFormatter class."""

    TIMESTAMP = datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    def test_basic_format(self):
        """Test basic CEF format."""
        formatter = CEFFormatter()
        log_entry = {
            "timestamp": self.TIMESTAMP,
            "level": "INFO",
            "message": "Test event",
        }

        result = formatter.format(log_entry)
        assert result.startswith("CEF:0|LogForge|LogGenerator|1.0|0|")
        # finding #16: Name is a short signature label, not the whole message.
        assert "|LogGenerator Event 0|" in result
        assert "msg=Test event" in result

    def test_missing_timestamp_is_an_error(self):
        with pytest.raises(ValueError, match="no 'timestamp' field"):
            CEFFormatter().format({"level": "INFO", "message": "Test"})

    def test_severity_mapping(self):
        """Test severity mapping."""
        formatter = CEFFormatter()

        # Test different levels
        for level, expected_severity in [
            ("DEBUG", 1),
            ("INFO", 3),
            ("WARNING", 6),
            ("ERROR", 8),
            ("CRITICAL", 10),
        ]:
            log_entry = {
                "timestamp": self.TIMESTAMP,
                "level": level,
                "message": "Test",
            }
            result = formatter.format(log_entry)
            assert f"|{expected_severity}|" in result

    def test_extension_fields_use_the_cef_dictionary(self):
        """Canonical record fields map onto dictionary keys; the rest is dropped."""
        formatter = CEFFormatter()
        log_entry = {
            "timestamp": self.TIMESTAMP,
            "level": "INFO",
            "message": "Test event",
            "host": "192.168.1.1",
            "authuser": "alice",
            "method": "GET",
            "path": "/index.html",
            "status": 404,
            "response_time": 12.5,
            "not_in_the_dictionary": "dropped",
        }

        result = formatter.format(log_entry)
        assert f"rt={int(self.TIMESTAMP.timestamp() * 1000)}" in result
        assert "src=192.168.1.1" in result
        assert "suser=alice" in result
        assert "requestMethod=GET" in result
        assert "request=/index.html" in result
        assert "cn1=404 cn1Label=httpStatus" in result
        assert "cn2=12.5 cn2Label=responseTimeMs" in result
        assert "not_in_the_dictionary" not in result

    def test_header_and_extension_escaping(self):
        formatter = CEFFormatter(device_vendor="A|C\\ME")
        result = formatter.format(
            {
                "timestamp": self.TIMESTAMP,
                "level": "INFO",
                "message": "a=b\nsecond line",
            }
        )
        assert "|A\\|C\\\\ME|" in result
        assert "msg=a\\=b\\nsecond line" in result
        assert "\n" not in result


class TestCustomFormatter:
    """Test CustomFormatter class."""

    def test_basic_format(self):
        """Test basic custom format."""
        template = "{timestamp} [{level}] {message}"
        formatter = CustomFormatter(template)

        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        result = formatter.format(log_entry)
        assert "2023-01-01T12:00:00" in result
        assert "[INFO]" in result
        assert "Test message" in result

    def test_missing_fields(self):
        """Test handling of missing fields."""
        template = "{timestamp} [{level}] {message} {missing_field}"
        formatter = CustomFormatter(template)

        log_entry = {
            "timestamp": datetime(2023, 1, 1, 12, 0, 0),
            "level": "INFO",
            "message": "Test message",
        }

        # Should not raise an error and should handle missing field gracefully
        result = formatter.format(log_entry)
        assert "2023-01-01T12:00:00" in result
        assert "[INFO]" in result
        assert "Test message" in result
        assert "<missing:missing_field>" in result


class TestFormatterFactory:
    """Test FormatterFactory class."""

    def test_create_standard_formatter(self):
        """Test creating standard formatter."""
        formatter = FormatterFactory.create_formatter(LogFormat.STANDARD)
        assert isinstance(formatter, StandardFormatter)

    def test_create_json_formatter(self):
        """Test creating JSON formatter."""
        formatter = FormatterFactory.create_formatter(LogFormat.JSON)
        assert isinstance(formatter, JSONFormatter)

    def test_create_with_string(self):
        """Test creating formatter with string."""
        formatter = FormatterFactory.create_formatter("json")
        assert isinstance(formatter, JSONFormatter)

    def test_create_custom_formatter(self):
        """Test creating custom formatter."""
        formatter = FormatterFactory.create_formatter(
            LogFormat.CUSTOM, template="{timestamp} {message}"
        )
        assert isinstance(formatter, CustomFormatter)

    def test_create_custom_without_template(self):
        """A8: the error names the exact config key and shows an example."""
        with pytest.raises(
            ValueError, match=r"requires output\.format_options\.template"
        ):
            FormatterFactory.create_formatter(LogFormat.CUSTOM)

    def test_unknown_format_option_is_rejected(self):
        """A8: format_options reach the formatter, so typos must not be silent."""
        with pytest.raises(ValueError, match="Unknown output.format_options key"):
            FormatterFactory.create_formatter(LogFormat.JSON, nonsense=True)

    def test_option_values_are_validated(self):
        with pytest.raises(ValueError):
            FormatterFactory.create_formatter(LogFormat.SYSLOG, facility=99)
        with pytest.raises(ValueError):
            FormatterFactory.create_formatter(LogFormat.CSV, delimiter="||")

    def test_unsupported_format(self):
        """Test unsupported format."""
        with pytest.raises(ValueError, match="not a valid LogFormat"):
            # Creating a formatter for a non-existent format must raise.
            FormatterFactory.create_formatter("non_existent_format")

    def test_get_available_formats(self):
        """Test getting available formats."""
        formats = FormatterFactory.get_available_formats()
        assert isinstance(formats, list)
        assert "standard" in formats
        assert "json" in formats
        assert "apache_common" in formats
        assert len(formats) > 5  # Should have multiple formats

    def test_create_with_kwargs(self):
        """Test creating formatter with keyword arguments."""
        formatter = FormatterFactory.create_formatter(LogFormat.JSON, pretty=True)
        assert isinstance(formatter, JSONFormatter)
        assert formatter.pretty is True

    def test_missing_formatter_class(self):
        """Test error when formatter class is missing from factory."""
        # Temporarily remove a formatter to test error case
        original_formatter = FormatterFactory._formatters.pop(LogFormat.STANDARD)

        try:
            with pytest.raises(ValueError, match="Unsupported format"):
                FormatterFactory.create_formatter(LogFormat.STANDARD)
        finally:
            # Restore the formatter
            FormatterFactory._formatters[LogFormat.STANDARD] = original_formatter
