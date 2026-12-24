"""Steps of the examples of untracked files: the worktree of the fake world is a real git repository with a first commit holding `README.md`, the
check command is a fake runner over it, and an agent or the command writes or edits files there. `scene` comes from conftest."""
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, then

from tests.product.steps.workflow_steps import ctx_of, journal, settings_of

COMMAND = 'checks_from = "command"\ncheck = "make check"\n'


def folder_of(scene):
    return Path(ctx_of(scene).engine.git.folder(1))


def git(scene, *args):
    return subprocess.run(["git", "-C", str(folder_of(scene)), *args], check=True, capture_output=True, text=True).stdout


def write(path, text="x\n"):
    def act(folder, run):
        (Path(folder) / path).parent.mkdir(parents=True, exist_ok=True)
        (Path(folder) / path).write_text(text)
    return act


def edit(path, only_first):
    def act(folder, run):
        if not only_first or run == 0:
            with (Path(folder) / path).open("a") as out:
                out.write(f"edited in run {run}\n")
    return act


def entries_of(scene, step, key="result"):
    return [entry for entry in journal(scene.ctx).read() if entry.get("step") == step and key in entry]


def cleaned(scene, step, when):
    """The paths the last result of `step` says were removed `when` (before | after) it."""
    [*_, last] = entries_of(scene, step)
    found = last["data"]["cleaned"]
    return found.get(when, []) if isinstance(found, dict) else found


@given("the checks of the repository run its check command")
def _command(scene):
    settings_of(ctx_of(scene), COMMAND)


@given(parsers.parse('the repository ignores "{path}"'))
def _ignores(scene, path):
    ctx_of(scene).world.ignored.append(path)


@given(parsers.re(r'the (?P<role>worker|reviewer) of task 1 leaves the (?P<kind>untracked )?file "(?P<path>[^"]+)"'))
def _leaves(scene, role, kind, path):
    ctx_of(scene).engine.agent.acts.setdefault((role, 1), []).append(write(path))


@given(parsers.parse('the check command writes the untracked file "{path}"'))
def _command_writes(scene, path):
    ctx_of(scene).world.command_effects.append(write(path))


@given(parsers.re(r'the check command edits the tracked file "(?P<path>[^"]+)" in (?P<when>its first run only|every run)'))
def _command_edits(scene, path, when):
    ctx_of(scene).world.command_effects.append(edit(path, when == "its first run only"))


@given(parsers.re(r'the worker of task 1 undoes the edit of "(?P<path>[^"]+)" in (?P<when>its second run|every run)'))
def _undoes(scene, path, when):
    def act(folder, run):
        if run == 1 or when == "every run":
            subprocess.run(["git", "-C", str(folder), "checkout", "--", path], check=True)
    ctx_of(scene).engine.agent.acts.setdefault(("worker", 1), []).append(act)


@then("the checks of task 1 passed")
def _passed(scene):
    assert entries_of(scene, "checks")[-1]["result"] == "passed"


@then("the checks of task 1 were changed once")
def _changed_once(scene):
    assert [entry["result"] for entry in entries_of(scene, "checks")].count("changed") == 1


@then(parsers.parse('the journal of task 1 names "{path}" as removed before the checks'))
def _before(scene, path):
    assert path in cleaned(scene, "checks", "before")


@then(parsers.parse('the journal of task 1 names "{path}" as removed after the checks'))
def _after(scene, path):
    assert path in cleaned(scene, "checks", "after")


@then(parsers.parse('the journal of task 1 names "{path}" as removed after the reviewer'))
def _after_reviewer(scene, path):
    assert path in cleaned(scene, "reviewer", "after")


@then("the worktree of task 1 holds no untracked file")
def _none(scene):
    assert git(scene, "ls-files", "--others", "--exclude-standard") == ""


@then(parsers.parse('the worktree of task 1 still holds "{first}" and "{second}"'))
def _holds(scene, first, second):
    assert (folder_of(scene) / first).is_file() and (folder_of(scene) / second).is_dir()
