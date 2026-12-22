"""The reruns of a failed check (vataga/engine/check_reruns.py, docs/adr/0012): real command runs where the process matters, the fake world elsewhere."""
import json
import shlex
import sys
import time
from dataclasses import replace

from vataga.engine import application, findings
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from tests.product.steps.workflow_steps import REPOSITORY, journal, serve

# Each test steps a whole task through the shipped workflow on the fake world (about twenty journalled steps), so it takes about a second.
ID = "tests/a.py::t1"
PYTHON = shlex.quote(sys.executable)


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


def real(tmp_path, check, rerun, extra="", clock=time.time):
    ctx = serve(tmp_path, extra=f'checks_from = "command"\ncheck = {json.dumps(check)}\nrerun = {json.dumps(rerun)}\n{extra}')
    ctx.engine.command = CommandCheck(state=tmp_path / "commands", clock=clock)
    return ctx


def test_the_ids_are_read_from_the_whole_output_and_quoted_for_the_shell(tmp_path):
    odd = "tests/a.py::t[$x'y]"
    script = tmp_path / "check.py"
    script.write_text(f"print({('FAILED ' + odd + ' - boom')!r})\nprint(*range(3000), sep='\\n')\nprint('1 failed')\nraise SystemExit(1)\n")
    check = f"{PYTHON} {shlex.quote(str(script))}"
    rerun = f"{PYTHON} -c 'import sys; open(\"../argv.txt\", \"w\").write(repr(sys.argv[1:])); [print(\"PASSED\", a) for a in sys.argv[1:]]' {{tests}}"
    ctx = real(tmp_path / "scene", check, rerun)
    settle(ctx)
    [entry] = checks_of(ctx)
    assert (entry["result"], entry["data"]["tests"]) == ("passed", {"task": [], "flaky": [odd], "base": []})
    assert eval((tmp_path / "scene" / "argv.txt").read_text()) == [odd]
    assert "FAILED" not in entry["data"]["tail"]        # the id was not in the kept tail: the whole output was read


def test_a_rerun_that_runs_past_its_timeout_is_killed_and_leaves_its_tests_the_tasks(tmp_path):
    now = [1000.0]
    ctx = real(tmp_path / "scene", f"echo 'FAILED {ID} - boom'; echo '1 failed'; exit 1", "sleep 30; echo {tests}", extra="[repositories.demo.checks]\nrerun_timeout = 5\n",
               clock=lambda: now[0])
    for _ in range(40):
        application.step_task(ctx, "demo#1")
        if [e for e in journal(ctx).read() if e.get("purpose") == "rerun head"]:
            break
        time.sleep(0.01)
    now[0] += 100                   # the rerun has run longer than `checks.rerun_timeout`
    settle(ctx)
    first = checks_of(ctx)[0]
    assert first["result"] == "failed" and first["data"]["tests"]["task"] == [ID] and "rerun head" in first["data"]["note"]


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
