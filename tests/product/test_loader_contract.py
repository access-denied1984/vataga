"""C2: the loader of the `.feature` files. Each test runs pytest on a temporary copy of the loader with its own features."""
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

BOUND = '''
from pytest_bdd import given

@given("a bound step")
def _bound():
    pass
'''

GOOD = """Feature: sample
  Scenario: usual
    Given a bound step
"""


@pytest.fixture
def loader(pytester):
    """A temporary project: the real loader and conftest in tests/product, the features in product/."""
    pytester.makeini("[pytest]\naddopts = -p no:cacheprovider\n")
    tests = pytester.path / "tests" / "product"
    tests.mkdir(parents=True)
    (tests / "conftest.py").write_text((HERE / "conftest.py").read_text() + BOUND)
    (tests / "test_features.py").write_text((HERE / "test_features.py").read_text())
    (pytester.path / "product").mkdir()

    def feature(name, text):
        path = pytester.path / "product" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run(*args):
        return pytester.runpytest_subprocess("tests/product", "-p", "no:xdist", "-rA", *args)

    pytester.feature, pytester.run_loader = feature, run
    return pytester


def test_unbound_step_fails(loader):
    loader.feature("a.feature", GOOD.replace("a bound step", "a step nobody defined"))
    result = loader.run_loader()
    result.assert_outcomes(failed=1)
    assert "a step nobody defined" in result.stdout.str()


def test_target_has_to_fail(loader):
    """A `@target` example that passes, or that has a step without code, fails the suite."""
    path = loader.path / "tests" / "product" / "conftest.py"
    path.write_text(path.read_text() + '\n@given("a step of what is not built")\ndef _not_built():\n    assert False\n')
    loader.feature("t.feature", "Feature: t\n" + "".join(f"  @target @task-1\n  Scenario: {name}\n    Given {step}\n" for name, step in (
        ("not built", "a step of what is not built"), ("built", "a bound step"), ("no code", "a step nobody defined"),
        ("no code later", "a step of what is not built\n    And a step nobody defined"))))
    result = loader.run_loader()
    result.assert_outcomes(xfailed=1, failed=3)
    assert "XPASS(strict)" in result.stdout.str() and "a @target example has a step without code" in result.stdout.str()


def test_live_doc_skipped(loader):
    body = "Feature: tagged\n"
    for tag in ("@live", "@doc"):
        body += f"  {tag}\n  Scenario: {tag.split()[0][1:]} one\n    Given a step nobody defined\n"
    body += "  Scenario: kept\n    Given a bound step\n"
    loader.feature("t.feature", body)
    result = loader.run_loader()
    result.assert_outcomes(passed=1, deselected=2)


def test_rule_without_examples_accepted(loader):
    loader.feature("r.feature", "Feature: rules\n  Rule: nothing yet\n\n  Rule: something\n    Scenario: one\n      Given a bound step\n")
    result = loader.run_loader()
    result.assert_outcomes(passed=1)


def test_new_feature_file_found_without_registration(loader):
    loader.feature("one.feature", GOOD)
    loader.feature("deep/er/two.feature", GOOD)
    result = loader.run_loader()
    result.assert_outcomes(passed=2)


def test_target_without_task_tag_fails(loader):
    loader.feature("n.feature", "Feature: x\n  @target\n  Scenario: orphan\n    Given a bound step\n")
    result = loader.run_loader()
    assert result.ret != 0
    assert "task-" in result.stdout.str()
    result.assert_outcomes(errors=1)


def outline(scenario_tags, examples_tags):
    return (f"Feature: o\n  {scenario_tags}\n  Scenario Outline: rows\n    Given a bound step\n"
            f"  {examples_tags}\n    Examples:\n      | n |\n      | 1 |\n"
            "    Examples:\n      | n |\n      | 2 |\n")


def test_target_examples_block_without_task_tag_fails(loader):
    loader.feature("n.feature", outline("", "@target"))
    result = loader.run_loader()
    result.assert_outcomes(errors=1)
    assert "@task-<n>" in result.stdout.str()


@pytest.mark.parametrize("scenario_tags, examples_tags, passed, target", [
    ("", "@target @task-1", 1, 1),
    ("@target", "@task-1", 0, None),            # the second block has no task: the collection fails
    ("@task-1", "@target", 1, 1),
])
def test_target_and_task_tags_are_read_per_row(loader, scenario_tags, examples_tags, passed, target):
    """The row a `@target` tag is on passes here, which such a row may not: it is counted as failed."""
    loader.feature("n.feature", outline(scenario_tags, examples_tags))
    result = loader.run_loader()
    if target is None:
        result.assert_outcomes(errors=1)
    else:
        result.assert_outcomes(passed=passed, failed=target)


def test_task_tag_on_every_examples_block_serves_a_target_scenario(loader):
    loader.feature("n.feature", outline("@target", "@task-1").replace("    Examples:\n      | n |\n      | 2 |", "  @task-2\n    Examples:\n      | n |\n      | 2 |"))
    result = loader.run_loader()
    result.assert_outcomes(failed=2)


def test_explicit_marker_expression_keeps_the_deselection(loader):
    loader.feature("m.feature", "Feature: m\n  @live\n  Scenario: outside\n    Given a bound step\n"
                                "  @mine\n  Scenario: chosen\n    Given a bound step\n"
                                "  Scenario: other\n    Given a bound step\n")
    loader.run_loader("-m", "mine or live").assert_outcomes(passed=1, deselected=2)


@pytest.mark.parametrize("first", ["  Rule: first\n", ""], ids=["two rules", "feature and rule"])
def test_repeated_scenario_name_fails(loader, first):
    """pytest-bdd keeps one scenario per name in a file: the earlier example would vanish without a word."""
    loader.feature("d.feature", f"Feature: d\n{first}  Scenario: refused\n    Given a step nobody defined\n"
                                "  Rule: second\n    Scenario: refused\n      Given a bound step\n")
    result = loader.run_loader()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*d.feature*repeated scenario name*refused*"])


def test_task_tags_are_known_marks(loader):
    loader.feature("deep/k.feature", "@task-3\n" + GOOD + "  @target @task-12\n  Scenario: later\n    Given a bound step\n")
    result = loader.run_loader("-W", "error::pytest.PytestUnknownMarkWarning")
    result.assert_outcomes(passed=1, failed=1)


@pytest.mark.parametrize("args", [(), ("-m", "live or doc or target")], ids=["normal", "explicit -m"])
def test_only_feature_examples_are_deselected_by_tag(loader, args):
    (loader.path / "tests" / "product" / "test_other.py").write_text(
        "import pytest\n\n@pytest.mark.live\ndef test_marked_elsewhere():\n    pass\n")
    loader.feature("l.feature", "Feature: l\n  @live\n  Scenario: outside\n    Given a bound step\n")
    loader.run_loader(*args).assert_outcomes(passed=1, deselected=1)


def test_target_mark_outside_the_features_needs_no_task(loader):
    (loader.path / "tests" / "product" / "test_other.py").write_text(
        "import pytest\n\n@pytest.mark.target\ndef test_marked_elsewhere():\n    pass\n")
    loader.run_loader().assert_outcomes(passed=1)


def test_deselection_holds_when_the_run_starts_above_the_folder(loader):
    """The normal command names no folder: `testpaths = ["tests"]`, so the conftest loads during the collection."""
    loader.makeini("[pytest]\naddopts = -p no:cacheprovider\ntestpaths = tests\n")
    loader.feature("l.feature", GOOD + "  @live\n  Scenario: outside\n    Given a bound step\n")
    loader.runpytest_subprocess("-p", "no:xdist").assert_outcomes(passed=1, deselected=1)


def test_loader_imports_in_a_plain_python_process_with_a_tagged_feature(loader):
    """tests/test_without_extras.py executes every module under tests/ without a pytest run."""
    loader.feature("p.feature", "@task-1\n" + GOOD + "  @live\n  Scenario: outside\n    Given a bound step\n")
    done = subprocess.run([sys.executable, "-c", "import runpy, sys; runpy.run_path(sys.argv[1])",
                           str(loader.path / "tests" / "product" / "test_features.py")], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_run_without_the_bdd_plugin_fails(loader):
    """The loader binds nothing without the plugin, so the examples must not vanish from a green run."""
    loader.feature("a.feature", GOOD)
    result = loader.run_loader("-p", "no:pytest-bdd")
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*pytest-bdd plugin is not loaded*"])


def test_loader_runs_in_normal_command():
    paths = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]["testpaths"]
    assert any(p == "tests" or p == "tests/product" for p in paths)
    assert (ROOT / "product").is_dir()
    assert (HERE / "test_features.py").is_file()
