"""What the journal says of a planned task (`engine/plan_steps.py`): the tries of the current step, the uncounted visits of the worker, what a step run
is told, and the result `step` in the checks of a scheme and in the PR's body."""
import pytest

from vataga.engine import plan_steps, pr_body, scheme_check
from vataga.plan.domain import Step, plan_of
from tests.product.world import LOADED, REPOSITORY
from vataga.engine.run import flow_of_settings

PLAN, _ = plan_of("## Steps\n1. One\n   Green: t.py::one\n2. Two\n   Files: a.py, b.py\n   Green: t.py::two\n")


def start(number, handle, key=PLAN.key):
    return {"started": "worker", "handle": handle, "runs": "agent", "role": "worker", "plan_step": number, "plan": key, "steps": 2}


def ended(result, **more):
    return {"step": "worker", "result": result, "role": "worker", "source": "worker", **more}


def checked(number, result, key=PLAN.key, **data):
    return {"step": "step tests", "result": result, "source": "engine", "data": {"plan_step": number, "plan": key, "commit": "c", **data}}


def test_every_run_given_the_step_that_ended_is_a_try():
    entries = [start(1, "a"), ended("step"), checked(1, "failed"), start(1, "b"), ended("failed")]
    assert plan_steps.tries(entries, PLAN.key, 1) == 2


def test_a_lost_run_is_no_try():
    entries = [start(1, "a"), {"aborted": "worker", "handle": "a", "cause": "lost"}, start(1, "b"), ended("step")]
    assert plan_steps.tries(entries, PLAN.key, 1) == 1


def test_the_run_after_a_not_committed_is_no_try():
    entries = [start(1, "a"), ended("not committed"), start(1, "b"), ended("step", uncounted=True)]
    assert plan_steps.tries(entries, PLAN.key, 1) == 1


def test_the_tries_count_the_current_step_of_this_plan_since_its_last_pass():
    entries = [start(1, "a"), ended("step"), checked(1, "passed"), start(2, "b"), ended("step"), start(1, "c"), ended("step"),
               start(1, "d", key="other"), ended("step")]
    assert plan_steps.tries(entries, PLAN.key, 1) == 1
    assert plan_steps.tries(entries, PLAN.key, 2) == 1


def test_the_uncounted_visits_leave_out_the_runs_after_a_not_committed():
    entries = [ended("step"), ended("step", uncounted=True), ended("not committed", uncounted=True), ended("step", uncounted=True),
               ended("step", uncounted=True)]
    assert plan_steps.uncounted_visits(entries) == 3


def test_the_passed_checks_are_those_of_the_plan():
    entries = [checked(1, "passed"), checked(2, "failed"), checked(2, "passed", key="other")]
    assert plan_steps.passed_of(entries, PLAN.key) == [(1, "c")]


def test_the_step_part_names_the_step_its_tests_and_trailer_and_what_is_done():
    text = plan_steps.prompt_part(PLAN, PLAN.steps[1], (1,), [], "@target")
    for wanted in ("step 2 of 2", "Goal: Two", "a.py, b.py", "t.py::two", "Step: 2/2", "1. One", "@target"):
        assert wanted in text
    assert "failed" not in text.lower()


def test_the_step_part_of_another_try_names_the_failed_tests_and_their_output():
    entries = [start(1, "a"), ended("step"), checked(1, "failed", tests={"t.py::one": "failed", "t.py::ok": "passed"}, tail="boom")]
    text = plan_steps.prompt_part(PLAN, PLAN.steps[0], (), entries, "@target")
    assert "t.py::one: FAILED" in text and "t.py::ok" not in text and "boom" in text


def test_the_pr_summary_joins_the_step_summaries_and_the_last_done_in_order():
    flow = flow_of_settings(LOADED, "task")
    said = lambda result, text: ended(result, data={"summary": text})
    entries = [said("done", "old round"), {"restart": True, "source": "owner"}, said("step", "one"), said("step", "two"), said("done", "fix")]
    assert pr_body.summary_of(flow, entries) == "one\n\ntwo\n\nfix"
    assert pr_body.summary_of(flow, [said("done", "first"), said("done", "last")]) == "last"
    assert pr_body.summary_of(flow, []) == "none"


@pytest.mark.parametrize("workflow", ["task", "task local"])
def test_the_shipped_task_workflows_route_the_result_step_and_hold_no_problem(workflow):
    scheme = LOADED.scheme(REPOSITORY, workflow)
    assert any(e.from_ == "worker" and e.to == "step tests" for e in scheme.edges)
    live = __import__("vataga.engine.settings", fromlist=["x"]).SettingsLive(LOADED, REPOSITORY)
    assert [p for p in scheme_check.check_graph(scheme, live) + scheme_check.check_semantic(scheme, live) if p.level == "error"] == []


def test_the_shipped_setting_gives_a_step_two_tries():
    assert LOADED.repository_value(REPOSITORY, "steps.tries") == 2
