"""Out-of-band anomaly label sidecar writer (CR-5 / A5).

The label file is the ground truth for anomaly detection benchmarks: it lives
*beside* the log file so the logs themselves stay unlabelled (no leakage).

Only the generator knows which output line a record ended up on, so the
generator owns the writer and passes the 1-based line number in. A
:class:`LabelWriter` built from an :class:`~logforge.core.config.OutputConfig`
whose ``labels_path`` is ``None`` is a no-op, which keeps the generator's write
loop branch-free.
"""

from __future__ import annotations

import csv as csv_module
import io
import json
from datetime import datetime
from pathlib import Path
from stat import S_ISREG
from types import TracebackType
from typing import (
    Any,
    Dict,
    Mapping,
    Optional,
    Sequence,
    TextIO,
    Tuple,
    Type,
    Union,
    cast,
)

from logforge.core.config import IfExists, LabelsFormat, OutputConfig

#: Canonical label record fields, in order (C10).
LABEL_FIELDS: Tuple[str, ...] = (
    "line",
    "timestamp",
    "type",
    "severity",
    "correlation_id",
)


def _existing_regular_size(path: Path) -> Optional[int]:
    """Size of ``path`` if it is an existing regular file, else ``None``."""
    try:
        info = path.stat()
    except OSError:
        return None
    if not S_ISREG(info.st_mode):
        return None
    return info.st_size


def _csv_row(values: Sequence[Any]) -> str:
    buffer = io.StringIO()
    writer = csv_module.writer(
        buffer, quoting=csv_module.QUOTE_MINIMAL, lineterminator=""
    )
    writer.writerow(values)
    return buffer.getvalue()


def _label_value(value: Any) -> Any:
    """Normalize one label value for serialization."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


class LabelWriter:
    """Write anomaly labels to a sidecar file.

    Args:
        path: Sidecar path, or ``None`` to disable the writer entirely.
        labels_format: ``jsonl`` (one JSON object per line) or ``csv``
            (header row, same field order).
        if_exists: Same semantics as ``output.if_exists`` for the log file -
            ``error`` refuses a non-empty existing file, ``overwrite``
            truncates, ``append`` appends and suppresses the CSV header.

    Use it as a context manager; :meth:`write_event` is a no-op when disabled.
    """

    def __init__(
        self,
        path: Optional[Union[str, Path]] = None,
        *,
        labels_format: Union[LabelsFormat, str] = LabelsFormat.JSONL,
        if_exists: Union[IfExists, str] = IfExists.ERROR,
    ) -> None:
        self.path: Optional[Path] = Path(path) if path is not None else None
        self.labels_format = LabelsFormat(labels_format)
        self.if_exists = IfExists(if_exists)
        self.count = 0
        self._handle: Optional[TextIO] = None
        self._appending = False

    @classmethod
    def from_output_config(cls, output: OutputConfig) -> "LabelWriter":
        """Build a writer from ``config.output`` (disabled when unset)."""
        return cls(
            output.labels_path,
            labels_format=output.labels_format,
            if_exists=output.if_exists,
        )

    @property
    def enabled(self) -> bool:
        """True when a sidecar path was configured."""
        return self.path is not None

    def open(self) -> "LabelWriter":
        """Open the sidecar (no-op when disabled or already open)."""
        if self.path is None or self._handle is not None:
            return self

        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing = _existing_regular_size(self.path)

        if existing:
            if self.if_exists is IfExists.ERROR:
                raise FileExistsError(
                    f"Label file '{self.path}' already exists. Pass --force to "
                    "overwrite it, --append to append to it, or set "
                    "output.if_exists."
                )
            mode = "a" if self.if_exists is IfExists.APPEND else "w"
        else:
            mode = "w"

        self._appending = mode == "a"
        handle = cast(TextIO, open(self.path, mode, encoding="utf-8", newline=""))
        self._handle = handle

        if self.labels_format is LabelsFormat.CSV and not self._appending:
            handle.write(_csv_row(LABEL_FIELDS) + "\n")

        return self

    def write(self, record: Mapping[str, Any]) -> None:
        """Write one label record (no-op when disabled)."""
        if self.path is None:
            return
        if self._handle is None:
            raise RuntimeError(
                "LabelWriter is not open; use it as a context manager or call "
                "open() first."
            )

        row: Dict[str, Any] = {
            name: _label_value(record.get(name)) for name in LABEL_FIELDS
        }

        if self.labels_format is LabelsFormat.CSV:
            self._handle.write(_csv_row([row[name] for name in LABEL_FIELDS]) + "\n")
        else:
            extras = {
                key: _label_value(value)
                for key, value in record.items()
                if key not in row
            }
            row.update(extras)
            self._handle.write(json.dumps(row, default=str) + "\n")

        self.count += 1

    def write_event(self, line: int, event: Any) -> None:
        """Write the label for ``event`` at 1-based output ``line``."""
        if self.path is None:
            return
        self.write(event.to_label_record(line))

    def flush(self) -> None:
        if self._handle is not None:
            self._handle.flush()

    def close(self) -> None:
        """Close the sidecar, if this writer opened one."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> "LabelWriter":
        return self.open()

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.close()


__all__ = ["LABEL_FIELDS", "LabelWriter"]
