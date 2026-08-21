"""A3 - CI must be able to fail.

These live as tests rather than workflow steps so they also protect local runs
and cannot be disabled by editing the very thing they guard.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
README = REPO_ROOT / "README.md"

FORBIDDEN_IN_RUN_BLOCKS = ("|| true", "--exit-zero", "set +e", "; true", "|| exit 0")

# Anything that would silently shrink the test set.
PYTEST_FILTERS = ("-k ", "-m ", "--deselect", "--ignore", "tests/test_", "::")


def workflow_files():
    return sorted(WORKFLOW_DIR.glob("*.yml")) + sorted(WORKFLOW_DIR.glob("*.yaml"))


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def iter_steps(document):
    for job in (document.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            yield job, step


def run_blocks(document):
    for _job, step in iter_steps(document):
        run = step.get("run")
        if isinstance(run, str):
            yield step.get("name") or "<unnamed>", run


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_no_escape_hatch_in_run_blocks(path):
    document = load(path)
    for name, run in run_blocks(document):
        for token in FORBIDDEN_IN_RUN_BLOCKS:
            assert token not in run, f"{path.name}: step {name!r} contains {token!r}"


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_no_continue_on_error(path):
    document = load(path)
    for job_name, job in (document.get("jobs") or {}).items():
        assert job.get("continue-on-error") is not True, f"{path.name}: job {job_name}"
        for step in job.get("steps") or []:
            assert (
                step.get("continue-on-error") is not True
            ), f"{path.name}: step {step.get('name')!r}"


def test_exactly_one_unfiltered_pytest_invocation():
    document = load(WORKFLOW_DIR / "test.yml")
    pytest_steps = [
        (name, run) for name, run in run_blocks(document) if "pytest" in run
    ]
    assert len(pytest_steps) == 1, f"expected 1 pytest step, got {pytest_steps}"
    name, run = pytest_steps[0]
    # Only the arguments *after* `pytest` matter; `python -m pytest` is the
    # invocation form, not a marker filter.
    args = run.split("pytest", 1)[1]
    for token in PYTEST_FILTERS:
        assert (
            token not in args
        ), f"pytest step {name!r} filters the suite with {token!r}"


def test_whole_suite_is_reachable():
    """No workflow may name individual test files."""
    for path in workflow_files():
        text = path.read_text(encoding="utf-8")
        assert "test_formats.py" not in text
        assert "test_generator.py" not in text
        assert "problematic" not in text.lower()


def test_bandit_runs_from_config_and_not_as_json():
    document = load(WORKFLOW_DIR / "code-quality.yml")
    bandit_steps = [run for _name, run in run_blocks(document) if "bandit " in run]
    assert bandit_steps, "code-quality.yml no longer runs bandit"
    for run in bandit_steps:
        assert "-c pyproject.toml" in run
        assert "-f json" not in run


def test_mypy_has_no_ignore_missing_imports():
    for path in workflow_files():
        for name, run in run_blocks(load(path)):
            if "mypy" in run:
                assert (
                    "--ignore-missing-imports" not in run
                ), f"{path.name}: step {name!r} re-adds a global stub escape hatch"


def test_linters_take_no_inline_overrides():
    """Rule 3: every linter runs from its config file."""
    document = load(WORKFLOW_DIR / "code-quality.yml")
    for name, run in run_blocks(document):
        if re.search(r"\bflake8\b", run):
            assert "--max-line-length" not in run, name
            assert "--extend-ignore" not in run, name
            assert "--select" not in run, name


def test_matrix_covers_supported_pythons():
    document = load(WORKFLOW_DIR / "test.yml")
    matrix = document["jobs"]["test"]["strategy"]["matrix"]
    versions = {str(v) for v in matrix["python-version"]}
    versions.update(
        str(entry["python-version"])
        for entry in matrix.get("include", [])
        if "python-version" in entry
    )
    assert {"3.12", "3.13", "3.14"} <= versions


def test_readme_badges_match_workflow_names():
    text = README.read_text(encoding="utf-8")
    referenced = re.findall(r"actions/workflows/([A-Za-z0-9_.-]+\.ya?ml)", text)
    assert referenced, "README no longer advertises any workflow badge"
    for filename in set(referenced):
        path = WORKFLOW_DIR / filename
        assert path.exists(), f"README badge points at missing {filename}"

    # The badge label must be the workflow's own name, otherwise the badge
    # renders a permanently grey/green image for a workflow nobody runs.
    for label, filename in re.findall(
        r"!\[([^\]]+)\]\([^)]*actions/workflows/([A-Za-z0-9_.-]+\.ya?ml)[^)]*\)", text
    ):
        declared = load(WORKFLOW_DIR / filename).get("name")
        assert declared, f"{filename} declares no name:"
        assert (
            label.strip().lower() == declared.strip().lower()
        ), f"README badge {label!r} does not match {filename} name {declared!r}"


def test_flake8_config_is_the_single_source_of_truth():
    text = (REPO_ROOT / ".flake8").read_text(encoding="utf-8")
    assert "max-line-length = 88" in text
    assert "extend-ignore" in text
    # `ignore =` replaces flake8's default select set; extend-ignore adds to it.
    assert not re.search(r"^ignore\s*=", text, re.MULTILINE)


def test_pytest_config_has_no_warning_escape_hatch():
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "--disable-warnings" not in text
    assert "--strict-config" in text
    assert "--strict-markers" in text
