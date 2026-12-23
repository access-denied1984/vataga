"""A read of the facts that fails is counted like a step that raised (ADR 0021, decision 8)."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from vataga.dispatch.adapters import serve
from vataga.dispatch.application import failures
from vataga.engine import refs, run
from vataga.engine.journal import Journal, ReadOnly
from vataga.engine.writes import gate
from tests.engine.test_daemon import REPOSITORY, machine  # noqa: F401  (a fixture)
from tests.product.world import build


class Unanswered(Exception):
    """A transient error of the code host."""
    reason, write = "transient", False


class Refused(Exception):
    rate_limited_until = 100.0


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


@pytest.mark.parametrize("error", [Unanswered("502"), Refused("slow down")])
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


def test_the_failed_read_the_core_gives_to_a_task_not_begun_leaves_the_workflow_first(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    monkeypatch.setattr(serve.events, "record_event", lambda *args: None)
    dropped, key = [], object()
    core = SimpleNamespace(intake=SimpleNamespace(unread=[(ref.text(), key, LookupError("404"))], store=SimpleNamespace(drop_wanted=dropped.append)),
                           pulled={ref.repository},
                           engine=lambda repository: engine, state=engine.state, store=None)
    serve.Core.give_unread(core, 0.0)
    entries = entries_of(engine)
    assert refs.recorded(entries) == ref.workflow and failures.unread(entries), entries
    assert dropped == [key]


def polled_with_task_2_unreadable(machine, monkeypatch, woken=None):
    """A daemon that knows tasks 1 (begun) and 2 (not begun), after a poll in which task 2 cannot be read."""
    machine.tracker.add(1)
    machine.tracker.add(2)
    d = machine.daemon()
    d.tick()
    answered = machine.tracker.task

    def task(number):
        if number == 2:
            raise LookupError("404")
        return answered(number)
    monkeypatch.setattr(machine.tracker, "task", task)
    d.woken.clear()
    if woken:
        d.woken[f"{REPOSITORY}#2"] = woken
    machine.time += 10 ** 6
    d.read_known(REPOSITORY, d.engine(REPOSITORY), {}, set())
    return d


def test_the_daemons_poll_records_a_failed_read_and_goes_on(machine, monkeypatch):
    d = polled_with_task_2_unreadable(machine, monkeypatch)
    entries = machine.journal(2).read()
    assert refs.recorded(entries) == "task" and failures.unread(entries), entries
    assert d.known[f"{REPOSITORY}#2"].retry and f"{REPOSITORY}#2" not in d.woken


def test_a_failed_read_of_the_poll_keeps_the_owners_answer_woken(machine, monkeypatch):
    d = polled_with_task_2_unreadable(machine, monkeypatch, woken="inbox answer")
    assert d.woken[f"{REPOSITORY}#2"] == "inbox answer"


@pytest.mark.parametrize("error", [gate.WriteHeld("held", ()), gate.WriteRefused("refused")])
def test_write_gate_exceptions_are_not_recorded_as_failed_reads(tmp_path, monkeypatch, error):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, error)
    journal = Journal(engine.repository, ref.name(), engine.state)
    monkeypatch.setattr(run, "read", lambda *args: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        run.read_counted(engine, ref, journal, [])
    assert not any(entry.get("error") == "facts" for entry in journal.read())
