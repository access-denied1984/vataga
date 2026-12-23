"""A read of the facts that fails is counted like a step that raised (ADR 0021, decision 8)."""
from datetime import timedelta

import pytest

from vataga.dispatch.application import failures
from vataga.engine import run
from vataga.engine.journal import Journal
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
