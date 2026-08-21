#!/usr/bin/env python3
"""Generate the real sample output embedded in the docs, and keep the README
performance block in sync with ``docs/_includes/perf.md``.

Every code sample in ``docs/`` and ``README.md`` must be output this tool
actually produced. Hand-written examples are how ``[19/Aug/2026:11:32:22 ]``
once shipped in the code while the README advertised ``+0000``.

Usage::

    python scripts/gen_docs_samples.py            # (re)write the files
    python scripts/gen_docs_samples.py --check     # fail if anything drifted

``--check`` is what CI runs; it prints a unified diff and exits non-zero.
"""

from __future__ import annotations

import argparse
import difflib
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = REPO_ROOT / "docs" / "_samples"
PERF_INCLUDE = REPO_ROOT / "docs" / "_includes" / "perf.md"
README = REPO_ROOT / "README.md"

PERF_BEGIN = "<!-- perf:begin -->"
PERF_END = "<!-- perf:end -->"

# Pinned so the samples are byte-stable across runs and machines.
SEED = 20260820
START = "2026-03-01T09:00:00+00:00"
END = "2026-03-01T09:00:12+00:00"
COUNT = 12
ANOMALY_RATE = 0.35

FORMATS: List[str] = [
    "standard",
    "json",
    "apache_common",
    "apache_combined",
    "nginx",
    "syslog",
    "csv",
    "logfmt",
    "gelf",
    "cef",
    "custom",
]

# ``custom`` has a required option, so it needs a template to render at all.
EXTRA_ARGS: Dict[str, List[str]] = {
    "custom": ["--template", "{timestamp} [{level}] {message}"],
}


def _run(args: List[str]) -> str:
    proc = subprocess.run(
        [sys.executable, "-m", "logforge.cli", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    if proc.returncode != 0:
        raise SystemExit(
            f"logforge {' '.join(args)} failed with {proc.returncode}:\n{proc.stderr}"
        )
    return proc.stdout


def render(fmt: str, anomalies: bool) -> str:
    """Return the sample text for one format, with or without anomalies."""
    if anomalies:
        args = [
            "generate",
            "-f",
            fmt,
            "-c",
            str(COUNT),
            "--seed",
            str(SEED),
            "--start-time",
            START,
            "--end-time",
            END,
            "--anomalies",
            "--anomaly-rate",
            str(ANOMALY_RATE),
            "--quiet",
        ]
    else:
        args = [
            "preview",
            "-f",
            fmt,
            "-c",
            str(COUNT),
            "--seed",
            str(SEED),
            "--start-time",
            START,
            "--end-time",
            END,
        ]
    args.extend(EXTRA_ARGS.get(fmt, ()))
    text = _run(args)
    if not text.endswith("\n"):
        text += "\n"
    return text


def expected_samples() -> Dict[Path, str]:
    out: Dict[Path, str] = {}
    for fmt in FORMATS:
        out[SAMPLES_DIR / f"{fmt}.txt"] = render(fmt, anomalies=False)
        out[SAMPLES_DIR / f"{fmt}-anomalies.txt"] = render(fmt, anomalies=True)
    return out


def expected_readme() -> str:
    """README text with its perf block replaced by ``docs/_includes/perf.md``.

    ``docs/_includes/perf.md`` is the canonical copy and carries the markers
    itself, so the whole marked region -- markers included -- is swapped out.
    """
    current = README.read_text(encoding="utf-8")
    block = PERF_INCLUDE.read_text(encoding="utf-8").strip("\n")
    start = current.find(PERF_BEGIN)
    end = current.find(PERF_END)
    if start == -1 or end == -1 or end < start:
        raise SystemExit(
            f"README.md is missing the {PERF_BEGIN} / {PERF_END} markers; "
            "the performance block cannot be synced."
        )
    if not block.startswith(PERF_BEGIN) or not block.endswith(PERF_END):
        raise SystemExit(
            f"docs/_includes/perf.md must start with {PERF_BEGIN} and end with "
            f"{PERF_END}."
        )
    return current[:start] + block + current[end + len(PERF_END) :]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not write; exit non-zero with a diff if anything is stale",
    )
    args = parser.parse_args()

    wanted = expected_samples()
    wanted[README] = expected_readme()

    if args.check:
        stale: List[str] = []
        for path, text in sorted(wanted.items()):
            actual = path.read_text(encoding="utf-8") if path.exists() else ""
            if actual != text:
                rel = path.relative_to(REPO_ROOT)
                stale.append(rel.as_posix())
                sys.stdout.writelines(
                    difflib.unified_diff(
                        actual.splitlines(keepends=True),
                        text.splitlines(keepends=True),
                        fromfile=f"a/{rel.as_posix()}",
                        tofile=f"b/{rel.as_posix()}",
                    )
                )
        if stale:
            print(
                "\nStale generated docs: "
                + ", ".join(stale)
                + "\nRegenerate with: python scripts/gen_docs_samples.py",
                file=sys.stderr,
            )
            return 1
        print(f"{len(wanted)} generated doc files are up to date.")
        return 0

    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in sorted(wanted.items()):
        path.write_text(text, encoding="utf-8")
    print(f"Wrote {len(wanted)} generated doc files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
