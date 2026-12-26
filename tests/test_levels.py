"""The plugin of the test levels (`tests/levels.py`): the cases the examples of `product/architecture/test-levels.feature` do not show."""
import json
import os
import re
import shutil
import subprocess
import sys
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


@pytest.mark.integration("process")
def test_a_wrong_word_of_integration_fails_the_test_and_says_the_words(tmp_path):
    outcomes, text = run(tmp_path, """
@pytest.mark.integration("disk")
def test_wrong(): pass

@pytest.mark.integration
def test_none(): pass

@pytest.mark.integration("git", "network")
def test_two(): pass
""")
    assert outcomes == {"wrong": "FAILED", "none": "FAILED", "two": "FAILED"}, text
    assert text.count("integration(<thing>) takes one of: git, process, network") >= 3, text


@pytest.mark.integration("process")
def test_what_a_fixture_needed_counts_however_it_is_used(tmp_path):
    outcomes, text = run(tmp_path, """
@pytest.fixture(scope="module", params=["quiet", "git"])
def by_param(request):
    if request.param == "git":
        subprocess.run(GIT)

def test_param(by_param): pass

@pytest.fixture(scope="module")
def runs_git():
    subprocess.run(GIT)

@pytest.fixture(scope="module")
def asks(request, runs_git_late):
    pass

@pytest.fixture(scope="module")
def runs_git_late(request):
    request.getfixturevalue("runs_git")

def test_direct(runs_git): pass

def test_through_another(asks): pass

def test_asked_for_in_the_test(request):
    request.getfixturevalue("asks")

@pytest.fixture(scope="module")
def broken():
    subprocess.run(GIT)
    raise ValueError("broken")

def test_first_of_broken(broken): pass

def test_second_of_broken(broken): pass
""")
    assert outcomes.pop("param") != "PASSED" and "test_param[git]: a unit test may not use: git" in text, text
    assert "PASSED tests/test_it.py::test_param[quiet]" in text, text
    for name in ("direct", "through_another", "asked_for_in_the_test", "first_of_broken", "second_of_broken"):
        assert outcomes.get(name) in ("FAILED", "ERROR"), (name, text)
        assert f"test_{name}: a unit test may not use: git" in text, (name, text)


@pytest.mark.integration("process")
def test_a_function_fixture_and_a_thread_count_as_the_test(tmp_path):
    outcomes, text = run(tmp_path, """
@pytest.fixture
def runs_git_after():
    yield
    subprocess.run(GIT)

def test_taken_down(runs_git_after): pass

def test_in_a_thread():
    def work():
        inner = threading.Thread(target=subprocess.run, args=(GIT,))
        inner.start()
        inner.join()
    thread = threading.Thread(target=work)
    thread.start()
    thread.join()

@pytest.mark.xfail
def test_expected_to_fail():
    subprocess.run(GIT)

def test_skips_after():
    try:
        subprocess.run(GIT)
    except BaseException:
        pytest.skip("hidden")

@pytest.fixture(scope="module")
def thread_of_the_file():
    thread = threading.Thread(target=subprocess.run, args=(GIT,))
    thread.start()
    thread.join()

def test_shared_thread(thread_of_the_file): pass
""")
    assert {name: outcomes[name] for name in ("taken_down", "in_a_thread", "expected_to_fail", "skips_after")} == {
        "taken_down": "ERROR", "in_a_thread": "FAILED", "expected_to_fail": "FAILED", "skips_after": "FAILED"}, text
    assert outcomes["shared_thread"] == "PASSED", text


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
