"""The pull-request workflow runs the lowest Python the code declares, from one source (SP-1000)."""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def lowest_declared():
    spec = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    return re.fullmatch(r"\s*>=\s*(\d+\.\d+)(?:\.0)?\s*(?:,.*)?", spec).group(1)


def test_the_version_file_is_the_lowest_python_requires_python_allows():
    assert (ROOT / ".python-version").read_text().strip() == lowest_declared()


def test_the_pr_workflow_reads_its_python_from_the_version_file():
    text = (ROOT / ".github" / "workflows" / "pr.yml").read_text()
    setups = re.findall(r"uses: actions/setup-python@.*\n((?:\s+.*\n)+?)(?=\s*- |\Z)", text)
    assert setups, "pr.yml has no setup-python step"
    for step in setups:
        assert re.search(r"python-version-file:\s*\.python-version\s*$", step, re.M), step
        assert not re.search(r"^\s*python-version:", step, re.M), "a second literal of the Python version"
