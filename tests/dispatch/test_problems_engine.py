"""The problem of a cause tasks wait for repair: who waits for it is said by their journals alone."""
from datetime import datetime, timedelta, timezone

from vataga.dispatch.domain import problems as rules

NOW = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=5)


def held(before=None, tasks=("a#1", "b#2"), looked=("a", "b"), now=NOW):
    return rules.held(before, "repair:k", "k", list(tasks), set(looked), now)


def test_the_tasks_that_wait_for_a_cause_are_one_problem():
    found = held()
    assert (found.key, found.kind, found.name, found.reason, found.since, found.waiting) == (
        "repair:k", rules.ENGINE, "waits for repair", "k", NOW, ("a#1", "b#2"))


def test_no_task_and_no_problem_before_is_no_problem():
    assert held(tasks=()) is None


def test_a_task_that_joins_keeps_the_start_and_what_was_told():
    before = rules.due(held(tasks=("a#1",)), {"queue": 0}, NOW)
    found = held(before, now=LATER)
    assert (found.since, found.shown, found.waiting) == (NOW, before.shown, ("a#1", "b#2"))


def test_it_closes_when_no_task_waits_and_a_new_wait_is_a_new_problem():
    closed = held(held(), tasks=(), now=LATER)
    assert (closed.open, closed.waiting) == (False, ())
    assert held(closed, now=LATER).since == LATER


def test_the_tasks_of_repositories_not_looked_at_wait_on():
    assert held(held(), tasks=(), looked=("a",)).waiting == ("b#2",)


def test_no_step_that_passes_or_fails_takes_a_task_off_it():
    found = held()
    assert rules.passed(found, "a#1", LATER) == found
    assert rules.left(found, "a#1", LATER) == found


def test_a_task_of_a_repository_no_longer_served_is_dropped():
    assert rules.dropped(held(), "a#1", LATER).waiting == ("b#2",)
    assert not rules.dropped(held(tasks=("a#1",)), "a#1", LATER).open


def test_it_holds_back_no_call_of_a_task_that_waits_for_it():
    assert rules.may_ask([held()], "a#1", {"b#2"})


def test_a_repeated_wait_keeps_its_start_and_task():
    first = held(tasks=("a#1",))
    again = held(first, tasks=("a#1",), looked=("a",), now=LATER)
    assert (again.since, again.waiting) == (NOW, ("a#1",))
