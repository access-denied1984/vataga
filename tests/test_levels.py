"""The plugin of the test levels (`tests/levels.py`): the cases the examples of `product/architecture/test-levels.feature` do not show."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tests import levels

ROOT = Path(__file__).resolve().parents[1]
HEAD = "import subprocess, sys, threading, time, warnings\nimport pytest\n\nGIT = ['git', '--version']\n\n"


@pytest.mark.parametrize("nodeid, marks, level", [
    ("tests/test_a.py::test_a", [], "unit"),
    ("tests/test_a.py::test_a", [("integration", ("git",))], "integration"),
    ("tests/test_a.py::test_listed", [], "integration"),
    ("tests/test_a.py::test_listed[one-two]", [], "integration"),
    ("tests/test_a.py::test_listed", [("unit", ())], "unit"),
    ("tests/contract/test_a.py::test_a", [("integration", ("git",))], "contract"),
    ("tests/live/test_a.py::test_a", [], "live"),
    ("tests/bugs/test_a.py::test_a", [], "integration"),
    ("tests/product/test_features.py::test_a", [("feature_example", ())], "integration"),
    ("tests/product/test_world.py::test_a", [], "unit"),
])
def test_a_test_has_one_level(nodeid, marks, level):
    given = {name: pytest.Mark(name, args, {}, _ispytest=True) for name, args in marks}
    assert levels.level_of(nodeid, given.get, {"tests/test_a.py::test_listed"}) == level


@pytest.mark.parametrize("program, thing", [
    ("git", "git"), ("/usr/bin/git", "git"), (b"/usr/bin/git", "git"), (Path("/usr/bin/git"), "git"),
    ("/bin/sh", "process"), ("gitk", "process"),
])
def test_a_program_named_git_is_git_and_any_other_is_a_process(program, thing):
    assert levels.thing_of("subprocess.Popen", (program, [], None, None)) == thing


@pytest.mark.parametrize("event, args, thing", [
    ("os.posix_spawn", ("/usr/bin/git", [], {}), "git"),
    ("os.exec", ("/usr/bin/env", [], None), "process"),
    ("os.fork", (), "process"),
    ("os.forkpty", (), "process"),
    ("os.system", (b"git status",), "process"),
    ("socket.connect", (None, ("127.0.0.1", 9)), "network"),
    ("socket.bind", (None, ("127.0.0.1", 0)), "network"),
    ("socket.getaddrinfo", ("localhost", 80, 0, 0, 0), "network"),
    ("time.sleep", (0.5,), "sleep"),
    ("time.sleep", (0,), None),
    ("open", ("a", "r", 0), None),
])
def test_what_an_event_reaches_for(event, args, thing):
    assert levels.thing_of(event, args) == thing


def run(project, body, plugin=("-p", "no:xdist", "-p", "tests.levels"), path=ROOT):
    """The outcomes `{name: outcome}` of a run of `body` as a project's test file, and what it printed. `plugin`: how the run gets the
    plugin, and `path`: where it imports from."""
    (project / "tests").mkdir(exist_ok=True)
    (project / "tests" / "test_it.py").write_text(HEAD + body)
    (project / "pytest.ini").write_text("[pytest]\n")
    clean = {name: value for name, value in os.environ.items() if not name.startswith(("PYTEST_", "COV_"))}
    ended = subprocess.run([sys.executable, "-m", "pytest", "-rA", "-p", "no:cacheprovider", *plugin, f"--rootdir={project}", "tests"],
                           cwd=project, env={**clean, "PYTHONPATH": str(path)}, capture_output=True, text=True, timeout=20)
    text = ended.stdout + ended.stderr
    outcomes = {}
    for word, name in re.findall(r"^(?:\[gw\d+\] \[[ \d]+%\] )?(PASSED|FAILED|ERROR|XFAIL|SKIPPED) \S*?::test_(\w+)", text, re.M):
        if outcomes.get(name, "PASSED") == "PASSED":
            outcomes[name] = word
    return outcomes, text


def marked(**marks):
    """The `marker` of a test with these marks: `name=args`."""
    return {name: pytest.Mark(name, args, {}, _ispytest=True) for name, args in marks.items()}.get


@pytest.mark.parametrize("args", [("disk",), (), ("git", "network")])
def test_a_wrong_word_of_integration_is_refused_and_says_the_words(args):
    for marks in ({"integration": args}, {"integration": args, "unit": ()}):
        assert levels.refusal("a::b", marked(**marks)) == "a::b: integration(<thing>) takes one of: git, process, network"


@pytest.mark.parametrize("marks", [{}, {"integration": ("git",)}, {"unit": ()}])
def test_a_right_mark_or_none_is_not_refused(marks):
    assert levels.refusal("a::b", marked(**marks)) is None


def report(when, outcome="passed"):
    return pytest.TestReport("a::b", ("a", 0, "b"), {}, outcome, None if outcome == "passed" else ("a", 0, outcome), when)


@pytest.mark.parametrize("when, outcome", [("call", "passed"), ("call", "skipped"), ("setup", "skipped"), ("setup", "failed")])
def test_a_refused_mark_fails_the_test_however_it_ended(when, outcome):
    ended = report(when, outcome)
    ended.wasxfail = "expected"
    levels.settle(ended, levels.Test("a::b", "integration", None), "the words")
    assert ended.failed and ended.longreprtext.startswith("the words") and not hasattr(ended, "wasxfail")


@pytest.mark.parametrize("when, outcome", [("setup", "passed"), ("teardown", "passed")])
def test_a_refused_mark_is_told_once_with_the_test(when, outcome):
    ended = report(when, outcome)
    levels.settle(ended, levels.Test("a::b", "integration", None), "the words")
    assert ended.passed


@pytest.mark.parametrize("when, outcome", [("call", "passed"), ("call", "skipped"), ("teardown", "passed")])
def test_what_was_reached_fails_the_report_even_when_the_code_hid_it(when, outcome):
    test, ended = levels.Test("a::b", "unit", set()), report(when, outcome)
    test.reached.append("git")
    ended.wasxfail = "expected"
    levels.settle(ended, test, None)
    assert ended.failed and "a::b: a unit test may not use: git" in ended.longreprtext and not hasattr(ended, "wasxfail")
    again = report("teardown")
    levels.settle(again, test, None)
    assert again.passed


def test_what_a_shared_fixture_needed_is_told_once_its_setup_is_over():
    test, setup, inner = levels.Test("a::b", "integration", {"git", "sleep"}), levels.Setup(), levels.Setup()
    setup.reached, inner.reached = ["git"], ["network"]
    setup.shared.add(inner)
    test.shared.add(setup)
    before, after = report("setup"), report("call")
    levels.settle(before, test, None)
    levels.settle(after, test, None)
    assert before.passed and after.failed
    assert "may not use: network" in after.longreprtext and "may not use: git" not in after.longreprtext


def test_what_a_shared_fixture_needed_is_told_with_a_setup_that_failed():
    test, setup = levels.Test("a::b", "unit", set()), levels.Setup()
    setup.reached = ["git"]
    test.shared.add(setup)
    ended = report("setup", "failed")
    levels.settle(ended, test, None)
    assert "a::b: a unit test may not use: git" in ended.longreprtext


# The fixtures below give the scope their setup ran in: what a user of them has to hold in `shared`. This file runs under the plugin,
# so the ways pytest itself leads to a fixture are the ones tried.
SETUPS = {}      # of `by_param`, by the parameter it was set up with


@pytest.fixture(scope="module", params=["one", "other"])
def by_param(request):
    SETUPS[request.param] = levels.local.scope
    return request.param


@pytest.fixture(scope="module")
def inner():
    return levels.local.scope


@pytest.fixture(scope="module")
def outer(request):
    return levels.local.scope, request.getfixturevalue("inner")


@pytest.fixture(scope="module")
def outer_of_a_held_one(request, inner):
    return levels.local.scope, request.getfixturevalue("inner")


@pytest.fixture(scope="module")
def broken():
    raise ValueError(levels.local.scope)


def used_by(request):
    return request.node.stash[levels.test_key].shared


def test_a_test_holds_the_setup_of_the_parameter_it_uses_and_of_no_other(request, by_param):
    others = {setup for name, setup in SETUPS.items() if name != by_param}
    assert SETUPS[by_param] in used_by(request) and not used_by(request) & others


@pytest.mark.parametrize("time_of_use", ["first", "cached"])
def test_a_shared_fixture_asked_for_in_the_test_counts_for_it(request, time_of_use):
    setup = request.getfixturevalue("inner")
    assert setup in used_by(request)


@pytest.mark.parametrize("name", ["outer", "outer_of_a_held_one"])
def test_what_a_shared_setup_asks_for_counts_through_it(request, name):
    outer_setup, inner_setup = request.getfixturevalue(name)
    assert outer_setup in used_by(request) and inner_setup in outer_setup.shared


@pytest.mark.parametrize("time_of_use", ["first", "cached"])
def test_a_shared_fixture_whose_setup_failed_counts_for_each_user(request, time_of_use):
    with pytest.raises(ValueError) as failed:
        request.getfixturevalue("broken")
    assert failed.value.args[0] in used_by(request)


GIT_STARTS = ("subprocess.Popen", ("git", [], None, None))


@pytest.fixture
def as_scope(monkeypatch):
    """The running thread belongs to the given scope until the test ends."""
    return lambda scope: monkeypatch.setattr(levels.local, "scope", scope, raising=False)


def test_a_reach_of_a_test_is_refused_at_once_while_it_runs_and_fails_nobody_after(as_scope):
    test = levels.Test("a::b", "unit", set())
    as_scope(test)
    with pytest.raises(levels.LevelError, match="a::b: a unit test may not use: git"):
        levels.watch(*GIT_STARTS)
    test.live = False
    levels.watch(*GIT_STARTS)
    assert test.reached == ["git"]


def test_what_a_shared_setup_reaches_is_noted_and_the_taking_down_is_nobodys(as_scope):
    setup = levels.Setup()
    as_scope(setup)
    levels.watch(*GIT_STARTS)
    as_scope(levels.NOBODY)
    levels.watch(*GIT_STARTS)
    assert setup.reached == ["git"]


def test_a_thread_of_a_thread_belongs_to_the_test(as_scope):
    test, seen = levels.Test("a::b", "unit", set()), []
    as_scope(test)

    def work():
        inner = threading.Thread(target=lambda: seen.append(levels.local.scope))
        inner.start()
        inner.join()
    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    assert seen == [test]


def test_a_thread_of_a_shared_setup_is_nobodys(as_scope):
    as_scope(levels.Setup())
    body = levels.handed_on(lambda: levels.local.scope)
    assert body() is levels.NOBODY


@pytest.mark.integration("process")
def test_the_tests_of_vataga_are_held_to_their_levels(tmp_path):
    """A test under `tests/` needs no option to be held: the `conftest.py` there loads the plugin and reads the list."""
    for name in ("tests/conftest.py", "tests/levels.py", "tests/timeout_stacks.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "product" / "architecture").mkdir(parents=True)
    (tmp_path / levels.LIST).write_text("tests/test_it.py::test_old\n")
    outcomes, text = run(tmp_path, """
def test_new():
    subprocess.run(GIT)

def test_old():
    subprocess.run(GIT)
""", plugin=("-p", "no:xdist"), path=ROOT)
    assert outcomes == {"new": "FAILED", "old": "PASSED"}, text
    assert "test_new: a unit test may not use: git" in text, text
    suite = json.loads((ROOT / "tools" / "test-affected.json").read_text())["suites"]["contract"]
    for command in (suite["cmd"], suite["partial"]["cmd"]):     # its own ini keeps `tests/conftest.py` out
        assert "tests.levels" in command, command


@pytest.mark.integration("process")
def test_an_unknown_thing_fails_the_test_under_xdist_too(tmp_path):
    outcomes, text = run(tmp_path, """
@pytest.mark.integration("disk")
def test_wrong(): pass

def test_right(): pass
""", plugin=("-n", "2", "-v", "-p", "tests.levels"))
    assert outcomes == {"wrong": "FAILED", "right": "PASSED"}, text
    assert "integration(<thing>) takes one of: git, process, network" in text, text


def test_below_313_the_plugin_tells_of_a_sleep_itself(monkeypatch):
    told, slept = [], []
    monkeypatch.setattr(sys, "version_info", (3, 12, 0))
    monkeypatch.setattr(sys, "audit", lambda *event: told.append(event))
    monkeypatch.setattr(levels.time, "sleep", slept.append)
    levels.tell_of_sleep()
    levels.time.sleep(2)
    assert told == [("time.sleep", 2)] and slept == [2]
