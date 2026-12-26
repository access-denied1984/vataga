"""An event makes a task ready once, and a step's outcome decides what comes next."""
from types import SimpleNamespace

import pytest

from vataga.dispatch.application.ready import with_repairs
from vataga.dispatch.adapters.store import Store
from vataga.dispatch.application.leases import take_ready
from vataga.dispatch.application.ready import found, hang, record_event, release, run_ended, settle
from vataga.dispatch.application.ready import pause_notices, tell_again
from vataga.dispatch.application.restore import restore
from vataga.dispatch.domain.lease import Executor, Ready
from vataga.dispatch.domain.ready import After, Read, after, base_moved, blockers_moved, ended, order, unlisted_to_read, yields_to_a_read
from vataga.engine.decisions import Ask, End, Step, Wait
from vataga.engine.run import Outcome

CORE = Executor("alpha", 1)


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "core.db", ttl=120, keep=100)
    yield found
    found.close()


def lease_of(store, number=1, now=10.0):
    record_event(store, "hook", "app", f"app#{number}", {}, now)
    [lease] = take_ready(store, CORE, {"app": 1}, now)
    return lease


def test_events_before_the_task_is_taken_are_one_ready_row(store):
    for at in (1.0, 2.0, 3.0):
        record_event(store, "hook", "app", "app#1", {"delivery": at}, at)
    [row] = store.ready()
    assert (row.reference, row.reason, row.since, row.due) == ("app#1", "hook", 1.0, 1.0)
    assert len(store.events(reference="app#1")) == 3


def test_an_unknown_kind_of_event_is_refused(store):
    with pytest.raises(ValueError, match="bogus"):
        record_event(store, "bogus", "app", "app#1", {}, 1.0)


def test_an_event_with_a_due_time_makes_the_task_ready_then(store):
    record_event(store, "retry", "app", "app#1", {"due": 50.0}, 1.0)
    assert store.ready(49.0) == [] and [row.reference for row in store.ready(50.0)] == ["app#1"]


def test_an_event_of_a_ready_task_keeps_the_earliest_due(store):
    record_event(store, "retry", "app", "app#1", {"due": 50.0}, 1.0)
    record_event(store, "hook", "app", "app#1", {}, 2.0)
    assert [row.reference for row in store.ready(2.0)] == ["app#1"]


def test_the_events_kept_are_the_newest(store):
    for at in range(150):
        record_event(store, "hook", "app", f"app#{at}", {}, float(at))
    kept = store.events()
    assert len(kept) == 100 and kept[0][1] == 50.0 and kept[-1][1] == 149.0


def test_a_settings_event_makes_every_task_of_the_repository_ready(store):
    restore(store, [("app#1", [{"workflow": "task"}]), ("app#2", [{"workflow": "task"}, {"ended": "x"}, {"step": "cleanup", "result": "ok"}]),
                    ("other#1", [{"workflow": "task"}])], False, 1.0)
    store.connection().execute("DELETE FROM ready")
    record_event(store, "settings", "app", None, {}, 5.0)
    assert [row.reference for row in store.ready(5.0)] == ["app#1"]


def test_a_step_that_waits_for_a_time_is_ready_at_that_time(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Wait("worker"), None, "busy", retry_at=130.0), 10.0)
    assert store.ready(129.0) == [] and [row.reference for row in store.ready(130.0)] == ["app#1"]
    assert store.lease("app#1") is None


def test_a_step_that_is_followed_by_a_step_is_ready_at_once(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Step("worker"), "ok"), 11.0)
    [row] = store.ready(11.0)
    assert (row.reference, row.reason) == ("app#1", "step ended") and store.lease("app#1") is None


def test_an_end_releases_the_lease_and_ends_the_reference(store):
    restore(store, [("app#1", [{"workflow": "task"}])], False, 1.0)
    lease = lease_of(store)
    settle(store, lease, Outcome(End("delivered"), "ok"), 11.0)
    assert store.lease("app#1") is None and store.ready() == [] and store.refs("app") == [("app#1", "app", "task", True)]


def test_a_question_waits_for_its_answer(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Ask("approve", {}), None), 11.0)
    assert store.ready() == [] and store.lease("app#1") is None


def test_a_run_that_goes_on_keeps_the_lease(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Wait("worker"), "started", "agent runs"), 11.0, running=1)
    assert store.ready() == [] and store.lease("app#1") == lease


def test_a_wait_the_next_read_may_end_is_ready_at_the_next_pass(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Wait("merge"), None, "checks pending"), 11.0, next_pass=70.0)
    assert store.ready(69.0) == [] and [row.reference for row in store.ready(70.0)] == ["app#1"]


def test_a_wait_with_no_note_waits_for_an_event(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Wait("merge"), None, ""), 11.0, next_pass=70.0)
    assert store.ready() == []


def test_the_outcome_of_a_hung_step_closes_its_hold(store):
    lease = lease_of(store)
    hang(store, lease, "worker", 2000.0)
    assert store.hung() == {"app#1": ("worker", 2000.0)} and store.lease("app#1") == lease
    settle(store, lease, Outcome(Step("worker"), "ok"), 2100.0)
    assert store.hung() == {}


def test_release_takes_a_repository_back(store):
    lease_of(store, 1)
    record_event(store, "hook", "app", "app#2", {}, 1.0)
    record_event(store, "hook", "other", "other#1", {}, 1.0)
    restore(store, [("app#3", [{"workflow": "task"}])], False, 1.0)
    release(store, "app")
    assert store.leases() == [] and [row.reference for row in store.ready()] == ["other#1"] and store.refs("app") == []


def test_a_store_made_again_readies_the_journals_whose_round_has_not_ended(store):
    count = restore(store, [("app#1", [{"workflow": "task"}, {"started": "worker", "handle": "h"}]),
                            ("app#2", [{"workflow": "task"}, {"step": "merge", "result": "ok"}, {"ended": "delivered"}, {"step": "cleanup", "result": "ok"}])],
                    False, 5.0)
    assert count == 1 and [row.reference for row in store.ready()] == ["app#1"]
    assert store.refs("app") == [("app#1", "app", "task", False), ("app#2", "app", "task", True)]
    assert store.meta("grants_after") is None


def test_a_hub_whose_store_was_made_again_grants_no_lease_for_the_ttl(store):
    restore(store, [("app#1", [{"workflow": "task"}])], True, 100.0)
    assert take_ready(store, CORE, {"app": 1}, 219.0) == []
    assert [item.reference for item in take_ready(store, CORE, {"app": 1}, 220.0)] == ["app#1"]


def test_the_ended_round_needs_its_closing_step():
    assert not ended([{"workflow": "task"}, {"ended": "delivered"}])
    assert ended([{"workflow": "task"}, {"ended": "delivered"}, {"step": "cleanup", "result": "ok"}])
    assert not ended([{"workflow": "task"}, {"started": "worker"}])


def test_what_follows_a_step():
    assert after("end", "ok", False, None, True, "", 5.0, 0, 9.0) == After(True, False, None, "")
    assert after("wait", None, False, 50.0, True, "", 5.0, 0, 9.0) == After(False, False, 50.0, "retry")
    assert after("step", None, False, None, True, "", 5.0, 0, 9.0) == After(False, False, 9.0, "retry")
    assert after("step", "started", True, None, True, "", 5.0, 1, 9.0) == After(False, True, 5.0, "step ended")


def test_the_ready_tasks_are_ordered_by_class_then_key_then_time():
    rows = [Ready(f"app#{n}", "app", "hook", since, due) for n, since, due in ((1, 1.0, 1.0), (2, 2.0, 2.0), (3, 3.0, 3.0), (4, 0.0, 0.0))]
    classes, keys = {"app#1": 1, "app#2": 0, "app#3": 0, "app#4": 3}, {"app#3": (0,), "app#2": (1,), "app#1": (0,), "app#4": (0,)}
    assert [row.reference for row in order(rows, classes.get, keys.get)] == ["app#3", "app#2", "app#1", "app#4"]


def test_a_pass_makes_ready_the_references_it_finds_new_or_changed(store):
    assert found(store, "app", [("app#1", "task", False), ("app#2", "task", False)], 1.0) == ["app#1", "app#2"]
    assert [row.reason for row in store.ready()] == ["read", "read"]
    store.connection().execute("DELETE FROM ready")
    assert found(store, "app", [("app#1", "task", False), ("app#2", "task", True), ("app#3", "task", False)], 2.0) == ["app#2", "app#3"]
    assert [row.reference for row in store.ready()] == ["app#2", "app#3"]


def test_a_reference_found_changed_after_its_end_is_a_new_round(store):
    restore(store, [("app#1", [{"workflow": "task"}, {"ended": "x"}, {"step": "cleanup", "result": "ok"}])], False, 1.0)
    store.connection().execute("DELETE FROM ready")
    found(store, "app", [("app#1", "task", True)], 2.0)
    assert store.refs("app") == [("app#1", "app", "task", False)] and [row.reference for row in store.ready()] == ["app#1"]


def test_the_end_of_a_run_lets_go_of_the_lease_and_readies_the_task(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Wait("worker"), "started", "runs"), 11.0, running=1)
    run_ended(store, "app#1", 20.0)
    assert store.lease("app#1") is None and [(row.reference, row.reason) for row in store.ready(20.0)] == [("app#1", "run ended")]
    assert [item.reference for item in take_ready(store, CORE, {"app": 1}, 20.0)] == ["app#1"]


@pytest.mark.parametrize("place, found", [
    ("first", ["r#7", "r#8", "r#1", "r#2"]),
    ("last", ["r#1", "r#2", "r#7", "r#8"]),
    ("none", ["r#1", "r#2"]),
])
def test_the_tasks_of_a_repair_join_the_owners_order_where_the_setting_says(place, found):
    assert with_repairs(["r#1", "r#2"], ["r#7", "r#8"], place) == found


@pytest.mark.parametrize("place", ["first", "last"])
def test_a_task_the_owner_named_keeps_his_place(place):
    assert with_repairs(["r#1", "r#7", "r#2"], ["r#7"], place) == ["r#1", "r#7", "r#2"]


@pytest.mark.parametrize("kind, result, more, branches, due", [
    ("step", "started", True, 2, 5.0),     # another branch stays launchable
    ("step", "go", False, 2, 5.0),         # a branch recorded its result: its next node is to be started
    ("step", None, True, 2, 5.0),          # a lost run is run again
    ("step", "go", False, 1, None),        # one agent: the step would only wait for it
    ("step", "started", False, 2, None),
    ("wait", None, True, 2, None),         # a branch that cannot start now is not tried over and over
])
def test_a_task_whose_agent_runs_goes_on_only_to_another_branch(kind, result, more, branches, due):
    assert after(kind, result, more, None, True, "", 5.0, 1, 9.0, branches) == After(False, True, due, "step ended" if due else "")


def test_the_executor_takes_again_its_own_task_that_has_another_branch_to_start(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Step("a"), "started", more=True, tokens=2), 11.0, running=1)
    [again] = take_ready(store, CORE, {"app": 1}, 11.0)
    assert (again.reference, again.generation, again.executor) == ("app#1", lease.generation, CORE)
    assert take_ready(store, CORE, {"app": 1}, 11.0) == []


def test_an_event_of_a_task_whose_agent_runs_does_not_take_it_again(store):
    lease = lease_of(store)
    settle(store, lease, Outcome(Step("a"), "started"), 11.0, running=1)
    record_event(store, "hook", "app", "app#1", {}, 12.0)
    assert take_ready(store, CORE, {"app": 1}, 12.0) == []


def ready_in(store, *references):
    for reference in references:
        record_event(store, "hook", reference.rpartition("#")[0], reference, {}, 1.0)


def test_the_slots_of_the_machine_are_shared_by_the_repositories(store):
    ready_in(store, "app#1", "app#2", "lib#1", "lib#2")
    taken = take_ready(store, CORE, {"app": 2, "lib": 2}, 2.0, total=3)
    assert len(taken) == 3


def test_a_task_that_takes_no_slot_is_taken_with_every_slot_busy(store):
    ready_in(store, "app#1", "app#2", "other#1")
    taken = take_ready(store, CORE, {"app": 0}, 2.0, total=0, takes_slot=lambda reference: reference != "app#2")
    assert [lease.reference for lease in taken] == ["app#2"]       # and nothing of a repository that is not asked for


HOLD = 60


def read(rank, key=1, since=0.0, startable=True, reference="app#1"):
    """A task whose step waits for the facts it asked for, `key` its place in the order."""
    return Read(reference, rank, (key,), since, startable)


def yields(rank, free, reads, key=2, taken=(), now=1.0, room=None):
    """`room`: the free slots of each repository; unless given, no repository is short of them."""
    return yields_to_a_read(rank, (key,), free, {"app": 9, "lib": 9} if room is None else room, reads, list(taken), now, HOLD)


@pytest.mark.parametrize("rank,free,reading,expected", [
    (2, 1, 1, True), (3, 1, 1, True),      # the one slot is for the task whose step is in the middle of a read
    (3, 2, 1, False), (3, 1, 0, False),
    (0, 1, 1, False), (1, 1, 1, False)])   # a task with work takes it
def test_a_task_without_work_leaves_the_slot_to_a_task_that_waits_for_a_read(rank, free, reading, expected):
    assert yields(rank, free, [read(1)] * reading) is expected


@pytest.mark.parametrize("rank,free,reads,expected", [
    (3, 1, [read(3)], True), (3, 2, [read(3), read(1)], True),      # not begun: the slots are for the tasks higher in the order too
    (3, 2, [read(3)], False),
    (3, 1, [read(3, key=3)], False),                                 # a task lower in the order keeps nothing from a higher one
    (3, 1, [read(3, startable=False)], False),                       # nor does one that may not be begun now
    (2, 1, [read(3)], False), (1, 1, [read(3)], False), (0, 1, [read(3)], False),      # only a task not begun waits behind one not begun
    (3, 1, [read(2)], False)])                                       # one that waits for the owner keeps no slot
def test_a_task_not_begun_leaves_the_slot_to_one_higher_in_the_order_that_waits_for_a_read(rank, free, reads, expected):
    assert yields(rank, free, reads) is expected


@pytest.mark.parametrize("rank", [1, 3])
@pytest.mark.parametrize("now,expected", [(HOLD - 1, True), (HOLD, False)])
def test_a_source_that_does_not_answer_keeps_a_slot_no_longer_than_the_hold(rank, now, expected):
    assert yields(3, 1, [read(rank)], now=now) is expected


@pytest.mark.parametrize("rank", [1, 3])
def test_a_task_that_has_taken_its_slot_keeps_no_second_one(rank):
    assert not yields(3, 1, [read(rank, reference="app#3")], taken=["app#3"])


@pytest.mark.parametrize("rank", [1, 3])
@pytest.mark.parametrize("room,taken,expected", [
    ({"app": 0, "lib": 1}, [], False),              # the repository of the waiting task is at its cap
    ({"lib": 1}, [], False),
    ({"app": 1, "lib": 1}, [], True),
    ({"app": 1, "lib": 1}, ["app#7"], False)])      # a task taken now used the last slot of that repository
def test_a_slot_is_kept_only_while_the_repository_of_the_waiting_task_has_one(rank, room, taken, expected):
    assert yields(3, 1, [read(rank)], room=room, taken=taken) is expected


def test_the_tasks_of_one_repository_keep_no_more_slots_than_it_has():
    reads = [read(3), read(3, reference="app#4")]
    assert not yields(3, 2, reads, room={"app": 1})
    assert yields(3, 2, reads + [read(3, reference="lib#1")], room={"app": 1, "lib": 1})


def test_the_tasks_blocked_by_a_task_that_went_on_are_named():
    blocked = {"app#2": ["app#1"], "app#3": ["app#1", "app#4"], "app#5": ["app#6"]}
    assert blockers_moved(blocked, {"app#1": 0, "app#4": 2}, {"app#1": 1, "app#4": 2, "app#6": 3}) == ["app#2", "app#3"]     # one seen first has not moved


def test_the_waiting_tasks_of_a_base_that_moved_are_named():
    waiting = {"app#1": "main", "app#2": "epic", "app#3": "new"}
    assert base_moved(waiting, {"main": "a", "epic": "c"}, {"main": "b", "epic": "c", "new": "d"}) == ["app#1"]   # a base seen first has not moved
    assert base_moved(waiting, {"main": "a"}, {"main": None}) == []                                               # a head that is not read


def test_a_pass_reads_of_the_tasks_it_did_not_list_only_those_not_known_closed():
    assert unlisted_to_read(["app#1", "app#2", "app#3"], listed={"app#1"}, closed={"app#2"}) == ["app#3"]


def test_one_repository_of_an_account_tells_of_its_paused_reads():
    reserve = SimpleNamespace(reset=2000.0)
    assert pause_notices([("a", ("acc", reserve)), ("b", ("acc", reserve)), ("c", ("other", reserve)), ("d", None)]) == {
        "a": reserve, "b": None, "c": reserve, "d": None}


@pytest.mark.parametrize("told, reset, again", [
    ({}, None, True),                   # the first look: the notice an earlier daemon left is closed
    ({"a": None}, None, False),
    ({"a": None}, 2000.0, True),
    ({"a": 2000.0}, 2000.0, False),
    ({"a": 2000.0}, 5600.0, True),      # the reset moved
    ({"a": 2000.0}, None, True),        # the reads go on
])
def test_a_pause_notice_is_asked_again_when_what_it_tells_has_changed(told, reset, again):
    assert tell_again(told, "a", None if reset is None else SimpleNamespace(reset=reset)) is again
