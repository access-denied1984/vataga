"""The pull-request workflow runs the lowest Python the code declares, from one source (SP-1000), in its job `lowest-python`; the
whole suite runs through tools/test-affected on a Python whose sys.monitoring its coverage collector needs."""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def lowest_declared():
    spec = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    return re.fullmatch(r"\s*>=\s*(\d+\.\d+)(?:\.0)?\s*(?:,.*)?", spec).group(1)


def test_the_version_file_is_the_lowest_python_requires_python_allows():
    assert (ROOT / ".python-version").read_text().strip() == lowest_declared()


def setups_of(job):
    text = (ROOT / ".github" / "workflows" / "pr.yml").read_text()
    body = re.search(rf"^  {re.escape(job)}:\n((?:    .*\n|\s*\n)+)", text, re.M)
    assert body, f"pr.yml has no job {job}"
    return re.findall(r"uses: actions/setup-python@.*\n((?:\s+.*\n)+?)(?=\s*- |\Z)", body.group(1))


def test_the_lowest_python_job_reads_its_python_from_the_version_file():
    setups = setups_of("lowest-python")
    assert len(setups) == 1, setups
    assert re.search(r"python-version-file:\s*\.python-version\s*$", setups[0], re.M), setups[0]
    assert not re.search(r"^\s*python-version:", setups[0], re.M), "a second literal of the Python version"


def test_the_tests_job_runs_a_python_with_sys_monitoring():
    setups = setups_of("tests")
    assert len(setups) == 1, setups
    found = re.search(r'^\s*python-version:\s*"(\d+)\.(\d+)"', setups[0], re.M)
    assert found and (int(found.group(1)), int(found.group(2))) >= (3, 12), setups[0]
