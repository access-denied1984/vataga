"""A read of the facts that fails is counted like a step that raised (ADR 0021, decision 8)."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from vataga.dispatch.adapters import serve
from vataga.dispatch.application import failures
from vataga.engine import refs, run
from vataga.engine.journal import Journal, ReadOnly
from vataga.engine.daemon import Daemon
from vataga.engine.writes import gate
from tests.engine.test_daemon import REPOSITORY
from tests.product.world import build


class Unanswered(Exception):
    """A transient error of the code host."""
    reason, write = "transient", False


class Refused(Exception):
    rate_limited_until = 100.0


class LoggedOut(Exception):
    """A refused login of the code host."""
    reason, write = "login", False


def world_of(tmp_path, monkeypatch, error):
    """An engine whose tracker raises `error` for the task while `broken` is not empty."""
    _world, engine = build(tmp_path)
    answered, broken = engine.tracker.task, [error]

    def task(number):
        if broken:
            raise broken[0]
        return answered(number)
    monkeypatch.setattr(engine.tracker, "task", task)
    return engine, run.refs.of_name(engine.loaded, engine.repository, "1"), broken


def entries_of(engine):
    return Journal(engine.repository, "1", engine.state).read()


def test_the_third_failed_read_holds_the_task_and_a_good_read_after_an_hour_ends_it(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    outcomes = [run.step(engine, ref) for _ in range(4)]
    assert [outcome.decision.step for outcome in outcomes] == ["facts cannot be read"] * 2 + ["wait for repair"] * 2
    entries = entries_of(engine)
    assert sum(entry.get("error") == "facts" for entry in entries) == 3 and sum("repair" in entry for entry in entries) == 1

    broken.clear()
    start = engine.now()
    engine.now = lambda: start + timedelta(hours=2)
    run.step(engine, ref)
    entries = entries_of(engine)
    assert sum(entry.get("read") == "facts" for entry in entries) == 1 and not failures.unread(entries)
    assert any(entry.get("step") == "take task" for entry in entries), entries


@pytest.mark.parametrize("error", [Unanswered("502"), Refused("slow down"), LoggedOut("401")])
def test_a_failure_of_a_service_is_not_counted(tmp_path, monkeypatch, error):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, error)
    with pytest.raises(type(error)):
        run.step(engine, ref)
    assert not any("error" in entry for entry in entries_of(engine))


def test_reads_that_work_leave_no_entry(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    broken.clear()
    run.step(engine, ref)
    assert not any("read" in entry for entry in entries_of(engine))


def test_a_replica_journal_is_not_written_and_the_error_of_the_read_is_kept(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    replica = ReadOnly(engine.repository, "1", engine.state)
    with pytest.raises(LookupError):
        run.read_counted(engine, ref, replica, [])
    assert replica.read() == []


def giving(engine, ref, monkeypatch, holder=None, dropped=None):
    """A core of stubbed collaborators whose pass could not read what the task of `ref` waits for; `holder`: the machine with its lease."""
    monkeypatch.setattr(serve.events, "record_event", lambda *args: None)
    lease = SimpleNamespace(executor=SimpleNamespace(machine=holder)) if holder else None
    intake = SimpleNamespace(unread=[(ref.text(), object(), LookupError("404"))],
                             store=SimpleNamespace(drop_wanted=([] if dropped is None else dropped).append))
    return SimpleNamespace(intake=intake, pulled={ref.repository}, engine=lambda repository: engine, state=engine.state,
                           store=SimpleNamespace(lease=lambda reference: lease), machine="alpha")


def test_the_failed_read_the_core_gives_to_a_task_not_begun_leaves_the_workflow_first(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    dropped = []
    core = giving(engine, ref, monkeypatch, dropped=dropped)
    serve.Core.give_unread(core, 0.0)
    entries = entries_of(engine)
    assert refs.recorded(entries) == ref.workflow and failures.unread(entries), entries
    assert len(dropped) == 1


def test_a_hub_writes_no_failed_read_of_a_task_another_machine_holds(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    core = giving(engine, ref, monkeypatch, holder="beta")
    serve.Core.give_unread(core, 0.0)
    assert entries_of(engine) == []


def polling(error, woken=None):
    """A daemon of stubbed collaborators that polls tasks 1 and 2: the read of task 1 raises `error`."""
    d = object.__new__(Daemon)
    d.known = {f"{REPOSITORY}#{number}": SimpleNamespace(repository=REPOSITORY, ref=number, ended=False, read_at=0.0, confirmed_at=0.0, facts=None,
                                                         held=False, quiet=False, rested=False, retry=False, retry_at=None) for number in (1, 2)}
    d.looks, d.busy, d.flying, d.woken = None, set(), set(), {f"{REPOSITORY}#1": woken} if woken else {}
    d.clock, d.value, d.log = lambda: 1000.0, lambda name: 60, lambda text: None
    d.journal = lambda engine, ref: SimpleNamespace(read=lambda: [])
    d.waits_in_tree = lambda repository, engine, known: False
    d.retried = []
    d.retry_later = d.retried.append

    def changed(engine, known):
        if known.ref == 1:
            raise error
        return True
    d.changed = changed
    return d


def test_the_poll_retries_a_task_that_cannot_be_read_and_goes_on_to_the_next():
    d = polling(LookupError("404"), woken="changed on the host")
    d.read_known(REPOSITORY, None, {}, set())
    first = d.known[f"{REPOSITORY}#1"]
    assert d.retried == [first] and first.read_at == 1000.0
    assert d.woken == {f"{REPOSITORY}#2": "changed on the host"}


def test_a_failed_read_of_the_poll_keeps_the_owners_answer_woken():
    d = polling(LookupError("404"))
    known = d.known[f"{REPOSITORY}#1"]
    d.woken[f"{REPOSITORY}#1"] = "inbox answer"
    d.read_failed(f"{REPOSITORY}#1", known, LookupError("404"))
    assert d.woken == {f"{REPOSITORY}#1": "inbox answer"} and d.retried == [known]


@pytest.mark.parametrize("error", [gate.WriteHeld("held", ()), gate.WriteRefused("refused")])
def test_the_poll_does_not_take_a_write_gate_exception_for_a_failed_read(error):
    d = polling(error)
    with pytest.raises(type(error)):
        d.read_known(REPOSITORY, None, {}, set())
    assert not d.retried


@pytest.mark.parametrize("error", [gate.WriteHeld("held", ()), gate.WriteRefused("refused")])
def test_write_gate_exceptions_are_not_recorded_as_failed_reads(tmp_path, monkeypatch, error):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, error)
    journal = Journal(engine.repository, ref.name(), engine.state)
    monkeypatch.setattr(run, "read", lambda *args: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        run.read_counted(engine, ref, journal, [])
    assert not any(entry.get("error") == "facts" for entry in journal.read())


def test_the_poll_wakes_a_task_with_a_failed_read_that_waits_with_no_due_time(monkeypatch):
    d = polling(LookupError("404"))
    monkeypatch.setattr("vataga.engine.daemon.failed_steps.unread", lambda entries: True)
    waiting, due = d.known[f"{REPOSITORY}#1"], d.known[f"{REPOSITORY}#2"]
    waiting.retry = due.retry = True      # `waiting`: a busy lock, which `try_again` never wakes
    due.retry_at = 2000.0
    d.read_known(REPOSITORY, None, {}, set())
    assert d.woken == {f"{REPOSITORY}#1": "facts not read"}
