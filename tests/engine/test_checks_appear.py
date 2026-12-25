"""A head the engine just pushed waits for its checks to appear."""
from datetime import datetime, timezone
from types import SimpleNamespace

from vataga.engine import problems, run
from vataga.engine.run import APPEAR_WAIT, Done, Pending

PUSHED = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
HEAD = "a" * 40


def context(monkeypatch, shown, now, head=HEAD, pushes=None):
    pushes = [{"step": "push", "result": "ok", "head": HEAD, "at": PUSHED.isoformat()}] if pushes is None else pushes
    monkeypatch.setattr(run, "checks_from", lambda *_: "codehost")
    monkeypatch.setattr(run.flow_module, "tagged", lambda flow, entries, tag, result=None: pushes)
    return SimpleNamespace(facts=SimpleNamespace(head=head), host=SimpleNamespace(checks=lambda _: shown), entries=[], flow=SimpleNamespace(name="f"), loaded=SimpleNamespace(
        value=lambda key: 30), engine=SimpleNamespace(repository="r", now=lambda: PUSHED.timestamp() + now))


def test_no_checks_right_after_the_push_wait_until_the_poll(monkeypatch):
    found = run.host_checks(context(monkeypatch, "none", 5), "checks")
    assert isinstance(found, Pending) and found.retry_at == PUSHED.timestamp() + 35


def test_the_wait_is_due_no_later_than_the_end_of_the_allowance(monkeypatch):
    found = run.host_checks(context(monkeypatch, "none", APPEAR_WAIT - 10), "checks")
    assert found.retry_at == PUSHED.timestamp() + APPEAR_WAIT


def test_no_checks_after_the_allowance_is_a_result(monkeypatch):
    assert run.host_checks(context(monkeypatch, "none", APPEAR_WAIT), "checks") == Done("none", None, head=HEAD)


def test_no_checks_of_a_head_the_engine_did_not_push_is_a_result(monkeypatch):
    assert isinstance(run.host_checks(context(monkeypatch, "none", 5, pushes=[]), "checks"), Done)


def test_checks_that_appeared_are_taken_at_once(monkeypatch):
    assert run.host_checks(context(monkeypatch, "passed", 5), "checks").result == "passed"



def test_a_step_that_ends_a_task_takes_it_off_the_problem_it_waited_for(tmp_path):
    problems.wait(tmp_path, "service:github", "service", "github", "502", "r#1", PUSHED, 600)

    problems.stepped(SimpleNamespace(state=tmp_path), None, "r#1", run.Outcome(run.End("closed"), None, "the task is closed"), PUSHED)

    assert problems.open_problems(tmp_path) == []
