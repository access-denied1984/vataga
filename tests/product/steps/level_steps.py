"""Steps of the levels of the tests: a small project with tests of its own, run by a pytest of its own with the plugin `tests.levels`."""
import os
import re
import subprocess
import sys
from pathlib import Path

from pytest_bdd import given, parsers, then, when

ROOT = Path(__file__).resolve().parents[3]
LISTED = "product/architecture/not-unit-yet.txt"
FILE = "tests/test_levels_of_a_project.py"
LEVELS = {"unit": FILE, "integration": FILE, "contract": "tests/contract/test_promise.py", "live": "tests/live/test_outside.py"}
BODIES = {
    "starts a process": "subprocess.run([sys.executable, '-c', ''], check=True)",
    "runs git": "subprocess.run(['git', '--version'], check=True)",
    "runs git and goes on after any error": "try:\n        subprocess.run(['git', '--version'])\n    except BaseException:\n        pass",
    "leaves a thread that starts threads that sleep": "threading.Thread(target=lambda: [(threading.Thread(target=time.sleep, args=(0.001,)).start(), "
                                                      "sum(range(3000))) for _ in range(500)], daemon=True).start()",
    "uses the fixture": "assert shared",
    "connects to a port": "socket.socket().connect_ex(('127.0.0.1', 9))",
    "sleeps": "time.sleep(0.001)",
    "leaves a thread that sleeps": "threading.Thread(target=lambda: [time.sleep(0.001) for _ in range(500)], daemon=True).start()",
    "writes a file in a folder of its own": "(tmp_path / 'a').write_text('a')\n    [sum(range(1000)) for _ in range(2000)]",
}


def add(scene, name, does, file=FILE, mark=""):
    tests = vars(scene).setdefault("level_tests", {})
    tests.setdefault(file, []).append(f"{mark}def test_{name}(tmp_path{', shared' if does == 'uses the fixture' else ''}):\n    {BODIES[does]}\n")


def run(scene, *args):
    """The outcomes `{name: outcome}` of a run of the project's tests, and what it printed."""
    project = scene.tmp / "project"
    for file, tests in scene.level_tests.items():
        path = project / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("import socket\nimport subprocess\nimport sys\nimport threading\nimport time\n\nimport pytest\n\n\n" + "\n\n".join(tests))
    (project / "pytest.ini").write_text("[pytest]\n")
    listed = project / LISTED
    listed.parent.mkdir(parents=True, exist_ok=True)
    listed.write_text("".join(f"{FILE}::test_{name}\n" for name in vars(scene).get("level_listed", [])))
    clean = {name: value for name, value in os.environ.items() if not name.startswith(("PYTEST_", "COV_"))}
    ended = subprocess.run([sys.executable, "-m", "pytest", "-rA", "-p", "no:cacheprovider", "-p", "no:xdist", "-p", "tests.levels", f"--rootdir={project}", *args, "tests"],
                           cwd=project, env={**clean, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=60)
    text = ended.stdout + ended.stderr
    outcomes = {}
    for word, name in re.findall(r"^(PASSED|FAILED|ERROR) \S+::test_(\w+)", text, re.M):
        if outcomes.get(name, "PASSED") == "PASSED":        # a test that passed and then failed at its end has failed
            outcomes[name] = word
    return outcomes, text


@given(parsers.re(r'a test "(?P<name>\w+)" that (?P<does>.+)'))
def _test(scene, name, does):
    add(scene, name, does)


@given(parsers.re(r'a test "(?P<name>\w+)" marked as an integration test of "(?P<thing>\w+)" that (?P<does>.+)'))
def _integration(scene, name, thing, does):
    add(scene, name, does, mark=f"@pytest.mark.integration({thing!r})\n")


@given(parsers.parse('a test "{name}" on the list that sleeps'))
def _listed(scene, name):
    vars(scene).setdefault("level_listed", []).append(name)
    add(scene, name, "sleeps")


@given(parsers.parse('a test "{name}" on the list that is marked as a unit test and sleeps'))
def _listed_unit(scene, name):
    vars(scene).setdefault("level_listed", []).append(name)
    add(scene, name, "sleeps", mark="@pytest.mark.unit\n")


@given("a fixture of the whole file that runs git")
def _shared(scene):
    vars(scene).setdefault("level_tests", {}).setdefault(FILE, []).append(
        f"@pytest.fixture(scope='module')\ndef shared():\n    {BODIES['runs git']}\n    return True\n")


@given("a fixture of the whole file that runs git when it is taken down")
def _shared_down(scene):
    vars(scene).setdefault("level_tests", {}).setdefault(FILE, []).append(
        f"@pytest.fixture(scope='module')\ndef shared():\n    yield True\n    {BODIES['runs git']}\n")


@given("a test of each level")
def _each(scene):
    for level, file in LEVELS.items():
        add(scene, level, "writes a file in a folder of its own", file, "@pytest.mark.integration('git')\n" if level == "integration" else "")


@when("the tests are run")
def _run(scene):
    scene.level_run = run(scene)


@when(parsers.parse('the tests of the level "{level}" are run'))
def _run_level(scene, level):
    scene.level_run = run(scene, "--level", level)


@then(parsers.parse('the test "{name}" passes'))
def _passes(scene, name):
    outcomes, text = scene.level_run
    assert outcomes.get(name) == "PASSED", text


@then(parsers.parse('the test "{name}" fails with "{words}"'))
def _fails(scene, name, words):
    outcomes, text = scene.level_run
    assert outcomes.get(name) in ("FAILED", "ERROR") and re.search(rf"test_{name}: {re.escape(words)}", text), text


@then(parsers.parse('only the test of the level "{level}" was run'))
def _only(scene, level):
    outcomes, text = scene.level_run
    assert outcomes == {level: "PASSED"}, text


@then(parsers.parse('the test "{name}" is not run with the level "{level}"'))
def _not_with(scene, name, level):
    outcomes, text = run(scene, "--level", level)
    assert outcomes and name not in outcomes, text
