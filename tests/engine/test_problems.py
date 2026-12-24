"""The store of problems, `<state>/problems.json`: one row for each key, with the tasks that wait for it."""
import fcntl
import json
from datetime import datetime, timedelta, timezone

import pytest

from vataga.engine import problems

NOON = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
GITHUB = "service:github"


def at(seconds):
    return NOON + timedelta(seconds=seconds)


def wait(state, ref, seconds=0, key=GITHUB, kind="service", reason="502", settle=600):
    return problems.wait(state, key, kind, "github", reason, ref, at(seconds), settle)


def stored(state):
    return json.loads((state / "problems.json").read_text())


def test_tasks_that_wait_for_one_key_are_one_problem(tmp_path):
    for number, ref in enumerate(("sp-1", "sp-2", "sp-3", "sp-4")):
        wait(tmp_path, ref, number)
    wait(tmp_path, "sp-1", 5, reason="timeout")

    [found] = problems.open_problems(tmp_path)

    assert found.waiting == ("sp-1", "sp-2", "sp-3", "sp-4")
    assert (found.since, found.reason) == (NOON, "timeout")
    assert stored(tmp_path) == {GITHUB: {"key": GITHUB, "kind": "service", "name": "github", "reason": "timeout", "since": NOON.isoformat(),
                                         "answered_at": None, "waiting": ["sp-1", "sp-2", "sp-3", "sp-4"], "repair": None, "shown": {}}}


def test_each_key_has_its_own_problem(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-1", key="service:tracko")

    assert [found.key for found in problems.open_problems(tmp_path)] == [GITHUB, "service:tracko"]


def test_a_problem_nobody_waits_for_is_closed(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-2")

    problems.leave(tmp_path, "sp-1", at(10))
    assert [found.waiting for found in problems.open_problems(tmp_path)] == [("sp-2",)]

    problems.leave(tmp_path, "sp-2", at(20))
    assert problems.open_problems(tmp_path) == []
    assert stored(tmp_path)[GITHUB]["answered_at"] == at(20).isoformat()


def test_a_task_that_goes_leaves_every_problem_it_waited_for(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-1", key="service:tracko")

    problems.leave(tmp_path, "sp-1", at(10))

    assert problems.open_problems(tmp_path) == []


def test_a_service_that_answers_closes_its_problem_whoever_waits(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-2")

    problems.answered(tmp_path, GITHUB, at(10))
    problems.answered(tmp_path, GITHUB, at(500))        # already closed: the time it answered stays

    assert problems.open_problems(tmp_path) == []
    assert stored(tmp_path)[GITHUB]["waiting"] == []
    assert stored(tmp_path)[GITHUB]["answered_at"] == at(10).isoformat()


@pytest.mark.parametrize("kind", ["settings", "machine"])
def test_a_problem_of_settings_or_of_the_machine_stays_open_with_no_task(tmp_path, kind):
    wait(tmp_path, None, key=kind, kind=kind)
    wait(tmp_path, "sp-1", key=kind, kind=kind)

    problems.leave(tmp_path, "sp-1", at(10))

    assert [(found.key, found.waiting) for found in problems.open_problems(tmp_path)] == [(kind, ())]
    problems.answered(tmp_path, kind, at(20))
    assert problems.open_problems(tmp_path) == []


@pytest.mark.parametrize("after, since", [(599, 0), (600, 700)])
def test_a_failure_within_settle_is_the_same_problem(tmp_path, after, since):
    wait(tmp_path, "sp-1")
    rows = stored(tmp_path)
    rows[GITHUB]["shown"] = {"telegram": at(50).isoformat()}
    (tmp_path / "problems.json").write_text(json.dumps(rows))
    problems.answered(tmp_path, GITHUB, at(100))

    found = wait(tmp_path, "sp-2", 100 + after)

    assert found.since == at(since)
    assert found.answered_at is None
    assert found.waiting == ("sp-2",)
    assert found.shown == ({"telegram": at(50).isoformat()} if since == 0 else {})


def test_nothing_is_written_when_nothing_changes(tmp_path):
    problems.leave(tmp_path, "sp-1", NOON)
    problems.answered(tmp_path, GITHUB, NOON)

    assert problems.open_problems(tmp_path) == []
    assert not (tmp_path / "problems.json").exists()


def test_a_file_that_cannot_be_read_holds_no_problem(tmp_path):
    (tmp_path / "problems.json").write_text("{cut")

    assert problems.open_problems(tmp_path) == []
    assert wait(tmp_path, "sp-1").waiting == ("sp-1",)


def test_the_store_is_changed_under_its_lock(tmp_path):
    with problems.File(tmp_path).changing():
        with open(tmp_path / "problems.json.lock") as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
