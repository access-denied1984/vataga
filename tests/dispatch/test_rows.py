"""What the API shows of a pulled repository's tasks, and what the front door writes for the core (`docs/adr/0015-work-is-pulled-under-a-lease.md`)."""
from datetime import datetime

import pytest

from tests.dispatch.test_ready import CORE, lease_of
from vataga.dispatch.adapters import front
from vataga.dispatch.adapters.store import Store
from vataga.dispatch.application.ready import found, hang, record_event, sweep
from vataga.dispatch.application.rows import holds, rows
from vataga.dispatch.domain.lease import Executor

AT = datetime(2026, 12, 4, 12, 30).timestamp()
TEXT = "12:30"


@pytest.fixture
def store(tmp_path):
    made = Store(tmp_path / "core.db", ttl=120, keep=100)
    yield made
    made.close()


def hold_of(store, reference="app#1", machine="here"):
    return next(row for row in rows(store, "app", AT, machine) if row.reference == reference).hold


def test_a_ready_task_no_executor_took_says_it_waits_for_a_slot(store):
    record_event(store, "hook", "app", "app#1", {}, AT)
    assert hold_of(store) == f"ready since {TEXT}: no free slot"


def test_a_task_due_later_has_no_hold(store):
    record_event(store, "retry", "app", "app#1", {"due": AT + 60}, AT)
    assert hold_of(store) == ""


def test_a_task_the_core_itself_steps_has_no_hold_and_another_machines_lease_names_it(store):
    lease_of(store, 1, AT)
    assert hold_of(store, machine=CORE.machine) == ""
    assert hold_of(store, machine="other").startswith(f"leased to {CORE.machine} until ")


def test_a_hung_step_says_since_when(store):
    lease = lease_of(store, 1, AT)
    hang(store, lease, "worker", AT)
    assert hold_of(store) == f"step worker hung since {TEXT}"


def test_the_title_is_the_one_the_pass_found_it_with_and_a_task_of_another_repository_is_no_row(store):
    found(store, "app", [("app#1", "task", False)], AT, {"app#1": "Fix it"})
    found(store, "other", [("other#1", "task", False)], AT, {"other#1": "No"})
    assert [(row.reference, row.title) for row in rows(store, "app", AT)] == [("app#1", "Fix it")]
    assert holds(rows(store, "app", AT)) == {"app#1": f"ready since {TEXT}: no free slot"}


def test_the_sweep_makes_ready_the_begun_tasks_of_the_repository_only(store):
    found(store, "app", [("app#1", "task", False), ("app#2", "task", False)], AT)
    found(store, "other", [("other#1", "task", False)], AT)
    store.connection().execute("DELETE FROM ready")
    assert sweep(store, "app", lambda reference: reference == "app#2", AT + 5) == ["app#2"]
    assert [(item.reference, item.reason, item.due) for item in store.ready()] == [("app#2", "retry", AT + 5)]


# ---- the front door

class Loaded:
    def __init__(self, pulled):
        self.pulled = pulled

    def value(self, key, default=None):
        return {"repositories.app.engine": "new", "repositories.app.core": "pull" if self.pulled else None, "lease.ttl": 120,
                "core.events_keep": 100}.get(key, default)


def test_a_pulled_repositorys_answer_is_an_event_due_at_once_and_no_wake_file(tmp_path):
    assert front.tell(tmp_path, Loaded(True), "answered", "app#1", now=AT)
    store = Store(front.core_file(tmp_path), ttl=120, keep=100)
    try:
        assert [(e[2], e[3]) for e in store.events()] == [("answered", "app#1")]
        assert [(item.reference, item.reason, item.due) for item in store.ready(0.0)] == [("app#1", "answered", front.NOW)]
    finally:
        store.close()


def test_a_repository_the_daemon_serves_is_told_nothing(tmp_path):
    assert front.tell(tmp_path, Loaded(False), "answered", "app#1") is False
    assert not front.core_file(tmp_path).exists()


def test_holds_of_a_machine_whose_core_never_ran_is_empty(tmp_path):
    assert front.holds(tmp_path, Loaded(True), ["app"], AT) == {}
