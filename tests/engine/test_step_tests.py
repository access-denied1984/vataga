"""The action `step tests` over the shared fake world (ADR 0013, decision 3): the seams the feature examples do not reach. The task is stepped until
the first result of `step tests`, with a rerun command the test answers for."""
from types import SimpleNamespace

from vataga.engine import application, run
from vataga.questions.application import history_of
from tests.product.steps import stepwise_steps as stepwise
from tests.product.steps.workflow_steps import REFERENCE, journal, serve
from tests.product.world import LOADED

COMMANDS = 'checks_from = "command"\ncheck = "make check"\nrerun = "make rerun {tests}"\n'


def first_check(tmp_path, report, during=None):
    """The first `step tests` result of task 1: `report` is the rerun's output, `during(world)` runs as the rerun does."""
    ctx = serve(tmp_path, extra=COMMANDS)
    ctx.world.task_bodies[1] = stepwise.body_of(2)

    def command(folder, text):
        if not text.startswith("make rerun"):
            return 0, ""
        if during:
            during(ctx.world)
        return 0, report
    ctx.world.command_run = command
    for _ in range(40):
        application.step_task(ctx, REFERENCE)
        if found := [e for e in journal(ctx).read() if e.get("step") == "step tests" and "result" in e]:
            return found[0]
    raise AssertionError("step tests did not run")


def test_a_reported_pass_of_every_test_is_passed(tmp_path):
    entry = first_check(tmp_path, f"PASSED {stepwise.test_of(1)}\n")
    assert entry["result"] == "passed" and entry["data"]["tests"] == {stepwise.test_of(1): "passed"} and entry["data"]["plan_step"] == 1


def test_a_test_reported_nowhere_failed_whatever_the_command_exits_with(tmp_path):
    entry = first_check(tmp_path, "PASSED tests/test_other.py::test_x\n")
    assert entry["result"] == "failed" and entry["data"]["tests"] == {stepwise.test_of(1): "not reported"}


def test_a_worktree_that_moved_under_the_tests_is_changed_not_passed(tmp_path):
    entry = first_check(tmp_path, f"PASSED {stepwise.test_of(1)}\n", during=lambda world: world.local.update({"feat/sp-1/task-1": "moved"}))
    assert entry["result"] == "changed"


def test_a_lost_run_of_the_tests_is_no_result(tmp_path):
    ctx = SimpleNamespace(entries=[], engine=SimpleNamespace(state=tmp_path), journal=None)
    runner = SimpleNamespace(poll=lambda handle: "finished", result=lambda handle: {"exit": None, "lost": "process gone"},
                             stop=lambda handle, force=False: "gone")
    ctx.engine.command = runner
    ctx.agent = SimpleNamespace()
    found = run.step_tests_recover(ctx, "step tests", [{"started": "step tests", "handle": "h"}])
    assert isinstance(found, run.Aborted)


def test_a_step_result_is_a_hand_over_of_the_worker():
    entries = [(0, {"step": "step tests", "result": "failed", "source": "engine", "data": {"tail": "old"}}),
               (1, {"step": "worker", "result": "step", "role": "worker", "source": "worker", "data": {"summary": "s"}}),
               (2, {"step": "step tests", "result": "failed", "source": "engine", "data": {"tail": "new"}})]
    told = history_of(entries, "worker", LOADED, "demo")
    assert len(told.since_hand_over) == 1 and "new" in told.since_hand_over[0]
