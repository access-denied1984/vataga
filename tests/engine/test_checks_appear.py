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



def settled(monkeypatch, outcome):
    """`Daemon.settle` of `outcome` for a task, with what it reads of the repository and the journal left out."""
    from vataga.engine import daemon
    given = object.__new__(daemon.Daemon)
    given.known, given.flying, given.log = {"r#1": daemon.Known(ref=SimpleNamespace(repository="r"))}, {}, lambda *_: None
    given.engine, given.journal = lambda _: None, lambda *_: SimpleNamespace(read=lambda: [])
    given.member_settled, given.ran = lambda *_: None, {"r#1": None}
    monkeypatch.setattr(daemon.run, "workflow_of", lambda *_: SimpleNamespace(tags=None))
    monkeypatch.setattr(daemon, "head_in", lambda _: None)
    monkeypatch.setattr(daemon, "agents_running", lambda *_: 0)
    monkeypatch.setattr(daemon.problems, "stepped", lambda *_: None)
    given.moment = lambda: PUSHED
    given.ran = {"r#1": SimpleNamespace(intake=None)}
    given.settle("r#1", outcome)
    return given.known["r#1"]


def test_a_wait_that_is_due_at_a_time_is_tried_again_then(monkeypatch):
    known = settled(monkeypatch, run.Outcome(run.Wait("checks"), None, "no checks yet", retry_at=99.0))
    assert (known.retry, known.retry_at) == (True, 99.0)


def test_a_wait_without_a_time_is_tried_again_at_the_poll(monkeypatch):
    known = settled(monkeypatch, run.Outcome(run.Wait("checks"), None, "no checks yet"))
    assert (known.retry, known.retry_at) == (True, None)


def test_a_step_that_ends_a_task_takes_it_off_the_problem_it_waited_for(monkeypatch, tmp_path):
    from vataga.engine import daemon
    problems.wait(tmp_path, "service:github", "service", "github", "502", "r#1", PUSHED, 600)
    given = object.__new__(daemon.Daemon)
    given.known, given.log = {"r#1": daemon.Known(ref=SimpleNamespace(repository="r"))}, lambda *_: None
    given.engine = lambda _: None
    given.ran, given.member_settled = {"r#1": SimpleNamespace(state=tmp_path, intake=None)}, lambda *_: None
    given.moment = lambda: PUSHED
    monkeypatch.setattr(daemon.run, "workflow_of", lambda *_: SimpleNamespace(tags=None))

    given.settle("r#1", run.Outcome(run.End("closed"), None, "the task is closed"))

    assert problems.open_problems(tmp_path) == []


def test_a_task_met_already_ended_waits_for_no_service(monkeypatch, tmp_path):
    from vataga.engine import daemon
    problems.wait(tmp_path, "service:github", "service", "github", "502", "r#1", PUSHED, 600)
    given = object.__new__(daemon.Daemon)
    given.fleet, given.woken, given.moment = SimpleNamespace(here=lambda _: True), {}, lambda: PUSHED
    given.journal, given.add = lambda *_: SimpleNamespace(read=lambda: []), lambda *_: SimpleNamespace()
    monkeypatch.setattr(daemon.run, "runs_something", lambda *_: True)
    monkeypatch.setattr(daemon.run, "workflow_of", lambda *_: SimpleNamespace(on_end=lambda: None, tags=None))
    monkeypatch.setattr(daemon, "journal_class", lambda *_: "ended")
    monkeypatch.setattr(daemon, "head_in", lambda _: None)

    given.add_begun(SimpleNamespace(state=tmp_path), SimpleNamespace(text=lambda: "r#1"))

    assert problems.open_problems(tmp_path) == []
