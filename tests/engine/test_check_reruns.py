"""The reruns of a failed check (vataga/engine/check_reruns.py, docs/adr/0012): the rules called with a fake runner, the whole task over the fake world."""
import shlex
import time
from dataclasses import replace

from types import SimpleNamespace

from vataga.engine import application, check_reruns, checks, findings
from vataga.engine.run import Pending
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from tests.product.steps.workflow_steps import REPOSITORY, journal, serve

# Each test steps a whole task through the shipped workflow on the fake world (about twenty journalled steps), so it takes about a second.
ID = "tests/a.py::t1"


def settle(ctx, ref="demo#1", limit=60):
    """Steps the task until a step adds nothing; a real process is waited for on the condition, with a bound."""
    quiet = 0
    for _ in range(limit * 20):
        quiet = 0 if application.step_task(ctx, ref)["entries"] else quiet + 1
        if quiet == 3:
            return
        time.sleep(0.01)
    raise AssertionError(f"{ref} did not settle")


def checks_of(ctx, number=1):
    return [e for e in journal(ctx, number).read() if e.get("step") == "checks" and "result" in e]


class Loaded:
    """The settings the rules read: `repository_value(repository, key)` and `value(path)` over a dict."""
    def __init__(self, **values):
        self.values = {"checks.rerun_max": 20, "checks.rerun_timeout": 5, "checks.failures_from": r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$",
                       "checks.failed_count_from": [r"(\d+) failed"], "checks.outcome_from": r"^(PASSED|FAILED|ERROR) (\S+?)(?: - .*)?$", **values}

    def repository_value(self, repository, key):
        return self.values.get(key)

    def value(self, path):
        return self.values.get(path.split(".", 2)[2])


class Runner:
    """A command runner that holds one finished run, or one still going with an `age`."""
    def __init__(self, text="", age=0, exit=1, timeout=False):
        self.text, self.age_of, self.exit, self.timeout, self.killed = text, age, exit, timeout, []

    def result(self, handle):
        return {"exit": self.exit, "head": "", "tail": self.text[-10:], **({"timeout": True} if self.timeout else {})}

    def output(self, handle):
        return self.text

    def age(self, handle):
        return self.age_of

    def kill(self, handle):
        self.killed.append(handle)

    def stop(self, handle, force=False):
        return "gone"


def scene(**values):
    git = SimpleNamespace(changed_paths=lambda base, head: [], fork_point=lambda ref, head: "c0")
    facts = SimpleNamespace(base="main", target="main", in_epic_branch=False, head="h1")
    return SimpleNamespace(loaded=Loaded(rerun="run {tests}", **values), engine=SimpleNamespace(repository="demo", state=None), facts=facts, git=git,
                           journal=SimpleNamespace(append=lambda entry: None), branch="b", entries=[], source=lambda: ("main", None))


def test_the_ids_of_the_rerun_are_quoted_for_the_shell(monkeypatch):
    odd = "tests/a.py::t[$x'y]"
    started = []
    monkeypatch.setattr(check_reruns, "start", lambda ctx, step, purpose, folder, command, tests, info, **more: started.append((purpose, command, tests)))
    check_reruns.begin(scene(), "checks", {"handle": "h", "folder": "/f"}, Runner(f"FAILED {odd} - boom\n1 failed\n"), None)
    [(purpose, command, tests)] = started
    assert (purpose, tests) == ("rerun head", [odd])
    assert shlex.split(command) == ["run", odd]


def test_the_output_of_a_run_is_read_whole_not_as_its_kept_tail(tmp_path):
    home = tmp_path / "h1"
    home.mkdir()
    (home / "out.txt").write_text("FAILED a::t - boom\n" + "\n".join(str(n) for n in range(3000)) + "\n1 failed\n")
    runner = CommandCheck(state=tmp_path)
    assert "FAILED a::t" not in runner.result("h1")["tail"]
    assert checks.failed_ids(runner.output("h1"), r"^FAILED (\S+?)(?: - .*)?$") == ["a::t"]
    assert runner.output("none") == ""


def test_a_rerun_that_runs_past_its_timeout_is_killed(monkeypatch):
    runner = Runner(age=6)
    monkeypatch.setattr(check_reruns, "command_check", lambda ctx: runner)
    found = check_reruns.recover(scene(), "checks", [], {"handle": "r1", "purpose": "rerun head"}, "running")
    assert runner.killed == ["r1"] and isinstance(found, Pending)


def test_a_rerun_that_runs_within_its_timeout_is_left_alone(monkeypatch):
    runner = Runner(age=4)
    monkeypatch.setattr(check_reruns, "command_check", lambda ctx: runner)
    assert isinstance(check_reruns.recover(scene(), "checks", [], {"handle": "r1", "purpose": "rerun head"}, "running"), Pending)
    assert runner.killed == []


def test_a_rerun_that_was_killed_leaves_its_tests_the_tasks(monkeypatch):
    runner = Runner(exit=None, timeout=True)
    monkeypatch.setattr(check_reruns, "command_check", lambda ctx: runner)
    check = {"handle": "c0", "head": "h1", "folder": "/f"}
    first = {"purpose": "rerun head", "handle": "r1", "tests": [ID], "head": "h1", "folder": "/f"}
    done = check_reruns.recover(scene(), "checks", [check, first], first, "finished")
    assert done.result == "failed" and done.data["tests"]["task"] == [ID] and "rerun head" in done.data["note"]


def test_the_base_is_set_up_with_the_repositorys_setup_before_its_rerun(tmp_path):
    ctx = serve(tmp_path / "scene", extra='checks_from = "command"\ncheck = "make check"\nrerun = "make rerun {tests}"\nsetup = "make setup"\n')
    world = ctx.world
    world.command_run = lambda folder, command: (1, f"FAILED {ID} - boom\n1 failed\n") if command == "make check" else (
        (1, f"FAILED {ID} - boom\n") if command.endswith(f"make rerun {ID})") or command.startswith("make rerun") else (0, ""))
    settle(ctx)
    base = [command for folder, command in world.command_log if folder.endswith("-base")]
    assert base == [f"(make setup) && (make rerun {ID})"]
    assert [entry["data"]["tests"]["base"] for entry in checks_of(ctx)] == [[ID]]
    assert any(branch is None and folder.endswith("-base") for branch, folder in world.removed)      # removed after the reruns


def test_a_wait_for_the_blockers_branch_ends_with_base_moved_when_the_blocker_is_delivered(tmp_path):
    ctx = serve(tmp_path / "scene", extra='checks_from = "command"\ncheck = "make check"\nrerun = "make rerun {tests}"\n')
    world, blocker = ctx.world, "feat/sp-1/task-1"
    world.prs[blocker] = Pr(1, "open", "head-1", "main", blocker, "")
    world.remote[blocker] = "head-1"
    failing = [True]

    def run(folder, command):
        if command == "make check":
            return (1, f"FAILED {ID} - boom\n1 failed\n") if failing[0] else (0, "")
        return (1, f"FAILED {ID} - boom\n")           # on the head and on the base: the blocker's
    world.command_run = run
    settle(ctx, "demo#2")
    assert not checks_of(ctx, 2) and world.removed          # it waits: no result, and the base worktree is gone
    world.prs[blocker] = replace(world.prs[blocker], state="merged")
    world.states[1], failing[0] = "closed", False
    settle(ctx, "demo#2")
    results = [(e["result"], e["data"].get("moved")) for e in checks_of(ctx, 2)]
    assert results == [("base moved", ["base"]), ("passed", None)]


def test_a_flaky_test_is_entered_again_when_its_finding_is_done(tmp_path):
    ctx = serve(tmp_path / "scene", extra='checks_from = "command"\ncheck = "make check"\nrerun = "make rerun {tests}"\n')
    ctx.world.command_run = lambda folder, command: (1, f"FAILED {ID} - boom\n1 failed\n") if command == "make check" else (0, f"PASSED {ID}\n")
    settle(ctx)
    [(ref, version)] = findings.of_command(ctx.engine, "finding", "")
    assert version == "1"
    Journal(REPOSITORY, ref.name(), ctx.engine.state).append({"ended": "done", "source": "engine"})      # the finding was dealt with
    ctx.world.states[2] = "open"
    ctx.world.blockers[2] = []
    settle(ctx, "demo#2")
    assert findings.of_command(ctx.engine, "finding", "") == [(ref, "2")]
