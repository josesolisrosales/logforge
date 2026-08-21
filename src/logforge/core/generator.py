"""High-performance log generator core.

Design points that are contractual, not incidental:

* **The output stream is never closed unless we opened it** (A1).
  :meth:`LogGenerator._get_output_file` returns a :class:`ManagedOutput`
  context manager; for stdout its ``__exit__`` flushes and returns.
* **Determinism does not depend on batching** (A2). Every random draw for
  record ``i`` comes from ``(config.seed, i)`` via :func:`record_seed`, so
  ``--batch-size 500`` and ``--batch-size 5000`` produce byte-identical
  output. One :class:`random.Random` and one :class:`faker.Faker` are reused
  and re-seeded per record.
* **The time window is resolved once** (C3). ``config.resolve_time()`` is
  called exactly once, in ``__init__``, and the resulting
  :class:`~logforge.core.timeutil.ResolvedTime` is threaded everywhere -
  including into :class:`~logforge.generators.anomalies.AnomalyInjector`.
  Nothing else in the generation path reads the clock.
* **The generator counts its own output** (A10):
  ``performance_monitor.total_logs_generated`` is incremented in the write
  loop, not only from the optional progress callback.
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import multiprocessing as mp
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from stat import S_ISREG
from types import TracebackType
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    TextIO,
    Tuple,
    Type,
    Union,
    cast,
)

import numpy as np
from faker import Faker

from logforge.core.config import Compression, IfExists, LogConfig
from logforge.core.formats import DEFAULT_CSV_FIELDS, FormatterFactory, LogFormat
from logforge.core.labels import LabelWriter
from logforge.core.timeutil import ResolvedTime, TimeDistribution
from logforge.generators.anomalies import (
    ANNOTATION_FIELDS,
    AnomalyEvent,
    AnomalyInjector,
)
from logforge.generators.data import DataGenerator
from logforge.utils.performance import PerformanceMonitor

#: ``(fraction_complete, logs_completed)`` -> ``None``. A bare ``Callable`` here
#: is a mypy ``type-arg`` error and hides the arity from callers.
ProgressCallback = Callable[[float, int], None]

#: Formats whose records carry the CR-1 web/access vocabulary.
WEB_FORMATS = frozenset(
    {LogFormat.APACHE_COMMON, LogFormat.APACHE_COMBINED, LogFormat.NGINX}
)

#: Above this many logs ``generate()`` fans out to worker processes.
#: Re-measuring this threshold is Phase 2 (A11), not a number to trust blindly.
PARALLEL_THRESHOLD = 100_000

#: Records timed by :meth:`LogGenerator.estimate_generation_time`.
ESTIMATE_SAMPLE_SIZE = 200

#: Stream separator for the anomaly RNG, so anomaly rolls for record ``i`` are
#: not the same sequence the record's own content draws already consumed (A2).
ANOMALY_STREAM_SALT = 0x5DEECE66D

_MASK64 = (1 << 64) - 1


def _mix64(value: int) -> int:
    """SplitMix64 finalizer - avalanches adjacent inputs."""
    value = (value + 0x9E3779B97F4A7C15) & _MASK64
    value ^= value >> 30
    value = (value * 0xBF58476D1CE4E5B9) & _MASK64
    value ^= value >> 27
    value = (value * 0x94D049BB133111EB) & _MASK64
    return value ^ (value >> 31)


def record_seed(seed: int, index: int) -> int:
    """Per-record seed: a pure, well-mixed function of ``(seed, index)``.

    ``seed + index`` (the old scheme) made record ``i`` depend on where its
    batch started, so output changed with ``--batch-size``. This does not, and
    unlike :func:`hash` it is stable across interpreters and platforms.
    """
    return _mix64((_mix64(seed & _MASK64) ^ (index + 1)) & _MASK64)


def _existing_regular_size(path: Path) -> Optional[int]:
    """Size of ``path`` if it is an existing regular file, else ``None``.

    Character devices (``/dev/null``, ``/dev/stdout``) deliberately report
    ``None``: they always "exist" and clobbering them is meaningless.
    """
    try:
        info = path.stat()
    except OSError:
        return None
    if not S_ISREG(info.st_mode):
        return None
    return info.st_size


def _rotate_files(path: Path, keep: int) -> None:
    """Shift ``path.1`` .. ``path.N`` up by one and drop the oldest (A12)."""
    oldest = path.with_name(f"{path.name}.{keep}")
    if oldest.exists():
        oldest.unlink()
    for index in range(keep - 1, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        if source.exists():
            source.replace(path.with_name(f"{path.name}.{index + 1}"))
    if path.exists():
        path.replace(path.with_name(f"{path.name}.1"))


class ManagedOutput:
    """Context manager around one output stream.

    ``__exit__`` closes the underlying handle **only** when this object opened
    it (``owned=True``). Handing it ``sys.stdout`` therefore flushes but never
    closes - the A1 fix.

    When ``max_bytes`` is set the handle also does size accounting and rotates
    at line boundaries (A12). For compressed output the accounting is over
    *uncompressed* bytes written, since the compressed size is not known until
    the stream is flushed.
    """

    def __init__(
        self,
        stream: TextIO,
        *,
        owned: bool,
        path: Optional[Path] = None,
        opener: Optional[Callable[[str], TextIO]] = None,
        max_bytes: Optional[int] = None,
        rotation_count: int = 1,
        initial_size: int = 0,
        appending: bool = False,
    ) -> None:
        self._stream = stream
        self._owned = owned
        self._path = path
        self._opener = opener
        self._max_bytes = max_bytes
        self._rotation_count = max(1, rotation_count)
        self._size = initial_size
        self.appending = appending
        self.rotations = 0

    @property
    def stream(self) -> TextIO:
        """The underlying text stream."""
        return self._stream

    @property
    def owned(self) -> bool:
        """True when :meth:`close` will close the underlying stream."""
        return self._owned

    @property
    def size(self) -> int:
        """Bytes written to the current file (only tracked when rotating)."""
        return self._size

    def write(self, text: str) -> int:
        written = self._stream.write(text)
        if self._max_bytes is not None:
            self._size += len(text.encode("utf-8", "surrogatepass"))
            if self._size >= self._max_bytes:
                self._rotate()
        return written

    def flush(self) -> None:
        self._stream.flush()

    def close(self) -> None:
        """Flush always; close only what we opened."""
        try:
            self._stream.flush()
        except ValueError:  # already closed
            return
        if self._owned:
            self._stream.close()

    def _rotate(self) -> None:
        if self._path is None or self._opener is None:
            return
        self._stream.flush()
        self._stream.close()
        _rotate_files(self._path, self._rotation_count)
        self._stream = self._opener("w")
        self._size = 0
        self.appending = False
        self.rotations += 1

    def __getattr__(self, name: str) -> Any:
        # Delegate the rest of the file protocol (``name``, ``encoding``, ...).
        return getattr(self._stream, name)

    def __enter__(self) -> "ManagedOutput":
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.close()


class LogGenerator:
    """High-performance log generator."""

    def __init__(self, config: LogConfig):
        self.config = config

        # C3: the one and only window resolution for this run.
        self.resolved_time: ResolvedTime = config.resolve_time()

        # A8/#5/#6: formatter options come from the config, not defaults.
        self.formatter = FormatterFactory.create_formatter(
            config.output.format, **self._formatter_options()
        )

        # A2/A7: instance RNGs only - no global ``random.seed`` / ``np.random.seed``.
        self._rng = random.Random(config.seed)
        self.fake = Faker()
        if config.seed is not None:
            self.fake.seed_instance(config.seed)

        self.data_generator = DataGenerator(config, rng=self._rng, fake=self.fake)
        self.performance_monitor = PerformanceMonitor()

        #: B9: anomalies actually applied, counted where they are applied.
        self.anomalies_injected = 0

        # C3: the injector receives the resolved window instead of re-deriving it.
        self.anomaly_injector = AnomalyInjector(
            config, config.output.format, self.resolved_time
        )

        self._precompute_data()

    def _formatter_options(self) -> Dict[str, Any]:
        """Config format options, widened so ``--annotate`` is never a no-op.

        CSV renders a fixed column list, so the flat annotation scalars the
        injector adds (:data:`~logforge.generators.anomalies.ANNOTATION_FIELDS`)
        would be dropped on the floor and ``--annotate`` would silently do
        nothing - the same class of bug as #6. An explicit ``fields`` option
        always wins: if the caller named the columns, they own them.
        """
        options: Dict[str, Any] = dict(self.config.output.format_options)
        annotating = (
            self.config.output.annotate_anomalies and self.config.anomaly_config.enabled
        )
        if (
            annotating
            and self.config.output.format is LogFormat.CSV
            and "fields" not in options
        ):
            options["fields"] = [*DEFAULT_CSV_FIELDS, *ANNOTATION_FIELDS]
        return options

    # ------------------------------------------------------------------ #
    # Pre-computation
    # ------------------------------------------------------------------ #

    def _precompute_data(self) -> None:
        """Pre-compute level weights and the timestamp series."""
        levels = self.config.level_distribution.levels
        self.log_levels: List[str] = list(levels)
        self.log_level_weights: List[float] = [levels[name] for name in self.log_levels]
        self.timestamps: np.ndarray = self._generate_timestamps()

    def _generate_timestamps(self) -> np.ndarray:
        """Timestamps for the whole run, sorted, timezone-aware (CR-2)."""
        resolved = self.resolved_time
        count = self.config.total_logs
        span = (resolved.end - resolved.start).total_seconds()
        rng = np.random.default_rng(self.config.seed)

        if span <= 0 or count <= 0:
            offsets = np.zeros(max(count, 0), dtype=float)
        elif resolved.distribution is TimeDistribution.UNIFORM:
            offsets = rng.uniform(0.0, span, count)
        elif resolved.distribution is TimeDistribution.EXPONENTIAL:
            # Exponential *inter-arrival* gaps, rescaled to fit the window.
            offsets = np.cumsum(rng.exponential(span / count, count))
            peak = float(offsets[-1])
            if peak > span and peak > 0:
                offsets *= span / peak
        elif resolved.distribution is TimeDistribution.NORMAL:
            params = resolved.distribution_params
            center = params.get("center", 0.5) * span
            sigma = params.get("sigma", 1.0 / 6.0) * span
            if sigma > 0:
                offsets = rng.normal(center, sigma, count)
            else:
                offsets = np.full(count, center, dtype=float)
            np.clip(offsets, 0.0, span, out=offsets)
        else:  # even spacing, optionally jittered
            step = span / count
            offsets = np.arange(count, dtype=float) * step
            if resolved.jitter > 0:
                jitter = step * resolved.jitter
                offsets += rng.uniform(-jitter, jitter, count)
                np.clip(offsets, 0.0, span, out=offsets)

        offsets.sort()
        start = resolved.start
        return np.array(
            [start + timedelta(seconds=float(offset)) for offset in offsets],
            dtype=object,
        )

    def _timestamp_for(self, index: int) -> datetime:
        """Timestamp for record ``index`` (clamped to the window's end)."""
        if 0 <= index < len(self.timestamps):
            return cast(datetime, self.timestamps[index])
        return self.resolved_time.end

    # ------------------------------------------------------------------ #
    # Record generation
    # ------------------------------------------------------------------ #

    def _seed_record(self, index: int) -> None:
        """Re-seed the shared RNGs from ``(seed, index)`` (A2)."""
        if self.config.seed is None:
            return
        seed = record_seed(self.config.seed, index)
        self._rng.seed(seed)
        self.fake.seed_instance(seed)
        # A2 covers the anomaly stream too. Salted so the anomaly rolls are not
        # the same sequence the record content already consumed.
        self.anomaly_injector.reseed(
            record_seed(self.config.seed ^ ANOMALY_STREAM_SALT, index)
        )

    def _compose_record(
        self, timestamp: datetime, level: Optional[str] = None
    ) -> Dict[str, Any]:
        """Build one record. No anomaly injection, no clock access."""
        if level is None:
            level = self._rng.choices(self.log_levels, weights=self.log_level_weights)[
                0
            ]

        record: Dict[str, Any] = {
            "timestamp": timestamp,
            "level": level,
            "message": self.data_generator.generate_message(level),
        }

        log_format = self.config.output.format
        if log_format in WEB_FORMATS:
            record.update(self.data_generator.generate_web_log_fields())
        elif log_format is LogFormat.SYSLOG:
            record.update(self.data_generator.generate_syslog_fields())

        record.update(self.config.custom_fields)
        record.update(self.data_generator.generate_additional_fields())
        return record

    def _inject_anomaly(
        self, record: Dict[str, Any]
    ) -> Tuple[Dict[str, Any], Optional[AnomalyEvent]]:
        """Apply anomaly injection, returning the record and the event (if any)."""
        event = self.anomaly_injector.generate_anomaly(record["timestamp"], record)
        if event is None:
            return record, None
        self.anomalies_injected += 1
        return self.anomaly_injector.apply_anomaly_to_log(record, event), event

    def generate_single_log(
        self, timestamp: Optional[datetime] = None, level: Optional[str] = None
    ) -> Dict[str, Any]:
        """Generate a single log entry.

        ``timestamp`` defaults to the end of the resolved window - never
        ``datetime.now()`` (C3).
        """
        if timestamp is None:
            timestamp = self.resolved_time.end
        record, _ = self._inject_anomaly(self._compose_record(timestamp, level))
        return record

    def _generate_records(
        self, count: int, start_idx: int = 0
    ) -> Iterator[Tuple[Dict[str, Any], Optional[AnomalyEvent]]]:
        """Yield ``(record, anomaly_event)`` for ``count`` records."""
        for offset in range(count):
            index = start_idx + offset
            self._seed_record(index)
            record = self._compose_record(self._timestamp_for(index))
            yield self._inject_anomaly(record)

    def generate_batch(
        self, batch_size: int, start_idx: int = 0
    ) -> Iterator[Dict[str, Any]]:
        """Generate a batch of log entries.

        Record ``start_idx + n`` is identical no matter how batches are cut
        (A2).
        """
        for record, _ in self._generate_records(batch_size, start_idx):
            yield record

    def _format_batch(self, batch: List[Dict[str, Any]]) -> List[str]:
        """Format a batch of log entries."""
        return [self.formatter.format(entry) for entry in batch]

    def _write_batch(
        self, formatted_logs: List[str], output_file: ManagedOutput
    ) -> None:
        """Write a batch of formatted logs."""
        for log_line in formatted_logs:
            output_file.write(log_line + "\n")

    # ------------------------------------------------------------------ #
    # Output
    # ------------------------------------------------------------------ #

    def _make_opener(self, path: Path) -> Callable[[str], TextIO]:
        """Return a callable that (re-)opens ``path`` in text mode."""
        compression = self.config.output.compression
        buffer_size = self.config.output.buffer_size

        def opener(mode: str) -> TextIO:
            if compression is Compression.GZIP:
                return cast(TextIO, gzip.open(path, mode + "t", encoding="utf-8"))
            if compression is Compression.BZ2:
                return cast(TextIO, bz2.open(path, mode + "t", encoding="utf-8"))
            if compression is Compression.LZMA:
                return cast(TextIO, lzma.open(path, mode + "t", encoding="utf-8"))
            return cast(
                TextIO, open(path, mode, encoding="utf-8", buffering=buffer_size)
            )

        return opener

    def _resolve_write_mode(self, path: Path) -> Tuple[str, int]:
        """Apply ``output.if_exists`` and return ``(mode, initial_size)`` (B8)."""
        existing = _existing_regular_size(path)
        if not existing:
            return "w", 0

        if_exists = self.config.output.if_exists
        if if_exists is IfExists.ERROR:
            raise FileExistsError(
                f"Output file '{path}' already exists. Pass --force to "
                "overwrite it, --append to append to it, or set "
                "output.if_exists."
            )
        if if_exists is IfExists.OVERWRITE:
            return "w", 0
        return "a", existing

    def _get_output_file(
        self, file_path: Optional[Union[str, Path]] = None
    ) -> ManagedOutput:
        """Open the output stream as a context manager.

        Returns a :class:`ManagedOutput`; for ``file_path=None`` it wraps
        ``sys.stdout`` and will *not* close it (A1).
        """
        if file_path is None:
            # Looked up at call time so a redirected sys.stdout is honored.
            return ManagedOutput(sys.stdout, owned=False)

        path = Path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        mode, initial_size = self._resolve_write_mode(path)
        opener = self._make_opener(path)
        max_file_size = self.config.output.max_file_size

        return ManagedOutput(
            opener(mode),
            owned=True,
            path=path,
            opener=opener,
            max_bytes=int(max_file_size) if max_file_size else None,
            rotation_count=self.config.output.rotation_count,
            initial_size=initial_size,
            appending=mode == "a",
        )

    def _emit_headers(self, output_file: ManagedOutput) -> int:
        """Write the format header if appropriate. Returns lines written (B8)."""
        if output_file.appending:
            return 0
        headers = self.formatter.get_headers()
        if not headers:
            return 0
        output_file.write(headers + "\n")
        return 1

    # ------------------------------------------------------------------ #
    # Generation drivers
    # ------------------------------------------------------------------ #

    def generate_sequential(
        self, progress_callback: Optional[ProgressCallback] = None
    ) -> None:
        """Generate logs sequentially (single-threaded)."""
        self.performance_monitor.start_generation()

        try:
            with (
                self._get_output_file(self.config.output.file_path) as output_file,
                LabelWriter.from_output_config(self.config.output) as labels,
            ):
                line_number = self._emit_headers(output_file)

                batch_size = self.config.performance.batch_size
                total_logs = self.config.total_logs

                for batch_start in range(0, total_logs, batch_size):
                    current_batch_size = min(batch_size, total_logs - batch_start)

                    batch: List[Dict[str, Any]] = []
                    events: List[Tuple[int, AnomalyEvent]] = []
                    for offset, (record, event) in enumerate(
                        self._generate_records(current_batch_size, batch_start)
                    ):
                        batch.append(record)
                        if event is not None and labels.enabled:
                            events.append((line_number + offset + 1, event))

                    self._write_batch(self._format_batch(batch), output_file)
                    line_number += len(batch)

                    for line, event in events:
                        labels.write_event(line, event)

                    # A10: the generator owns the counter.
                    self.performance_monitor.record_logs(len(batch))

                    if progress_callback:
                        completed = batch_start + current_batch_size
                        progress_callback(completed / total_logs, completed)

                    if batch_start % (batch_size * 10) == 0:
                        output_file.flush()

        finally:
            self.performance_monitor.end_generation()

    def _worker_payload(self) -> Dict[str, Any]:
        """JSON-safe config mapping for worker processes.

        The resolved window is pinned into the mapping so every worker rebuilds
        the *same* window instead of re-resolving ``now`` (C3), and output is
        stripped because the parent process owns the file.
        """
        payload = self.config.to_mapping()
        payload["time"] = dict(payload.get("time") or {})
        payload["time"]["start_time"] = self.resolved_time.start.isoformat()
        payload["time"]["end_time"] = self.resolved_time.end.isoformat()
        payload["output"] = dict(payload.get("output") or {})
        payload["output"]["file_path"] = None
        payload["output"]["labels_path"] = None
        payload["output"]["compression"] = None
        payload["output"]["max_file_size"] = None
        return payload

    def generate_parallel(
        self, progress_callback: Optional[ProgressCallback] = None
    ) -> None:
        """Generate logs in parallel using multiple processes.

        Structurally unchanged pending the Phase 2 rework (A11). Two known
        limits: anomaly label sidecars are not written from workers (so
        :meth:`generate` stays sequential when ``labels_path`` is set), and
        each worker runs its own anomaly RNG stream.
        """
        self.performance_monitor.start_generation()

        try:
            workers = self.config.performance.workers
            if workers is None:
                workers = min(mp.cpu_count(), 8)  # Cap at 8 for memory reasons

            batch_size = self.config.performance.batch_size
            total_logs = self.config.total_logs

            payload = self._worker_payload()

            work_batches = []
            for batch_start in range(0, total_logs, batch_size):
                current_batch_size = min(batch_size, total_logs - batch_start)
                work_batches.append((current_batch_size, batch_start, payload))

            with self._get_output_file(self.config.output.file_path) as output_file:
                self._emit_headers(output_file)

                with ProcessPoolExecutor(max_workers=workers) as executor:
                    completed_logs = 0

                    for formatted_batch in executor.map(
                        _generate_worker_batch, work_batches
                    ):
                        self._write_batch(formatted_batch, output_file)

                        completed_logs += len(formatted_batch)
                        self.performance_monitor.record_logs(len(formatted_batch))

                        if progress_callback:
                            progress_callback(
                                completed_logs / total_logs, completed_logs
                            )

                        if completed_logs % (batch_size * 10) == 0:
                            output_file.flush()

        finally:
            self.performance_monitor.end_generation()

    def generate(self, progress_callback: Optional[ProgressCallback] = None) -> None:
        """Generate logs (automatically choose sequential or parallel)."""
        if (
            self.config.total_logs > PARALLEL_THRESHOLD
            and self.config.performance.workers != 1
            and self.config.output.labels_path is None
        ):
            self.generate_parallel(progress_callback)
        else:
            self.generate_sequential(progress_callback)

    # ------------------------------------------------------------------ #
    # Reporting
    # ------------------------------------------------------------------ #

    def get_performance_stats(self) -> Dict[str, Any]:
        """Get performance statistics."""
        return self.performance_monitor.get_stats()

    def estimate_generation_time(
        self, sample_size: int = ESTIMATE_SAMPLE_SIZE
    ) -> float:
        """Estimate total generation time in seconds, from a measurement.

        Times a small sample of generate+format work on this machine, with this
        config, and extrapolates. There is no hardcoded per-log constant and no
        invented throughput target (A10). Anomaly injection is excluded so the
        measurement cannot disturb the anomaly RNG stream of a later run.
        """
        total_logs = self.config.total_logs
        sample = max(1, min(sample_size, total_logs))

        started = time.perf_counter()
        for index in range(sample):
            self._seed_record(index)
            self.formatter.format(self._compose_record(self._timestamp_for(index)))
        elapsed = time.perf_counter() - started

        if elapsed <= 0:
            return 0.0

        estimate = (elapsed / sample) * total_logs

        workers = self.config.performance.workers
        if total_logs > PARALLEL_THRESHOLD and workers != 1:
            if workers is None:
                workers = min(mp.cpu_count(), 8)
            estimate /= max(1, min(workers, mp.cpu_count()))

        return estimate

    def validate_config(self) -> List[str]:
        """Config advisories plus generator-specific estimates (C8)."""
        warnings: List[str] = list(self.config.config_warnings())

        if (
            self.config.total_logs > 1_000_000
            and self.config.performance.batch_size < 10_000
        ):
            warnings.append(
                "Small batch size may impact performance for large log counts"
            )

        if self.config.total_logs > 500_000:
            workers = self.config.performance.workers or 1
            # batch_size * workers * ~2KB per buffered record.
            estimated_memory_mb = (
                self.config.performance.batch_size * workers * 2
            ) / 1024
            if estimated_memory_mb > 512:
                warnings.append(
                    f"High memory usage expected (~{estimated_memory_mb:.0f}MB) "
                    "- consider reducing batch size or workers"
                )

        if self.config.output.file_path:
            estimated_size = self.config.total_logs * 200  # ~200 bytes per record
            if estimated_size > 10 * 1024 * 1024 * 1024:  # 10GB
                warnings.append(
                    "Large output file expected - consider enabling compression"
                )

        return warnings


def _generate_worker_batch(args: Tuple[int, int, Dict[str, Any]]) -> List[str]:
    """Worker entry point for parallel generation."""
    batch_size, start_idx, payload = args

    config = LogConfig.from_mapping(payload)
    generator = LogGenerator(config)

    batch = list(generator.generate_batch(batch_size, start_idx))
    return generator._format_batch(batch)


__all__ = [
    "ANOMALY_STREAM_SALT",
    "ESTIMATE_SAMPLE_SIZE",
    "PARALLEL_THRESHOLD",
    "WEB_FORMATS",
    "LogGenerator",
    "ManagedOutput",
    "record_seed",
]
