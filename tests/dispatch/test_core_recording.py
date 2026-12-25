"""At a start the core records the finished runs before it reads the queue (`Core.find_unrecorded`, `Core.end_recording`)."""
from types import SimpleNamespace

import pytest

from tests.dispatch.test_core_duties import a_core
from vataga.dispatch.application.leases import take_ready
from vataga.dispatch.application.ready import record_event, records_over
from vataga.dispatch.domain.lease import Executor
from vataga.engine.journal import Journal


@pytest.mark.parametrize("now, reading, running, over", [
    (99, False, True, False),       # a step still records
    (99, True, False, False),       # a read a step waits for is still under way
    (99, False, False, True),       # nothing left to wait for
    (100, True, True, True),        # the time has passed
])
def test_the_records_of_a_start_are_over_when_nothing_is_left_or_their_time_has_passed(now, reading, running, over):
    assert records_over(now, 100, reading, running) is over


def test_a_hung_step_does_not_hold_the_records_of_a_start(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.record_until, core.flights = 100, {"a#1": SimpleNamespace(hung=False)}
    core.end_recording(99)
    assert core.record_until == 100
    core.flights["a#1"].hung = True
    core.end_recording(99)
    assert core.record_until is None


def test_no_queue_is_read_while_the_records_of_a_start_go_on(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.start()
    core.record_until = 100
    core.run_passes(99)
    assert core.passing == {}
    core.run_passes(100)
    assert core.passing


def unrecorded(core, executor=None):
    """Task a#1 with a step its journal does not end; `executor` holds its lease, or nobody does."""
    Journal("a", 1, core.state).append({"started": "worker"})
    if executor is not None:
        record_event(core.store, "hook", "a", "a#1", {}, 0)
        take_ready(core.store, executor, {"a": 1}, 0)


def ready(core):
    return [item.reference for item in core.store.ready()]


def test_a_task_with_an_unrecorded_run_and_no_lease_is_ready_and_holds_the_queue(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.start()
    unrecorded(core)
    core.find_unrecorded(50)
    assert ready(core) == ["a#1"] and core.record_until == 50 + core.value("daemon.start_record_wait")


def test_an_unrecorded_run_of_another_machine_is_not_recorded(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.start()
    unrecorded(core, Executor("elsewhere", 1))
    core.find_unrecorded(50)
    assert ready(core) == [] and core.record_until is None
