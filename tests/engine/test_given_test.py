"""The test a task's text gives: the first step of a round journals it, and the round keeps that one."""
from dataclasses import replace

import pytest

from tests.engine.test_run import SCRIPT, Tracker, build, drive, journal
from vataga.findings.application import bug_tests

PATH = "tests/bugs/test_total.py"
TEXT = "def test_total():\n    assert False\n"
BODY = bug_tests.write("the body", PATH, TEXT)
NOT_GIVEN = f"{PATH}: it is not the test the task gives"


class Edited(Tracker):
    """A tracker whose task has the text `body`, edited by setting it."""

    body = BODY

    def task(self, number):
        return replace(super().task(number), body=self.body)


def built(tmp_path, body):
    world, _, engine = build(tmp_path, SCRIPT)
    tracker = Edited(world)
    tracker.body = body
    engine.tracker = tracker
    return engine, tracker


def kept(tmp_path):
    return [e["given_test"] for e in journal(tmp_path).read() if "given_test" in e]


def test_the_round_keeps_the_test_it_began_with(tmp_path):
    engine, tracker = built(tmp_path, BODY)
    drive(engine, 1)
    tracker.body = bug_tests.write("the body", PATH, "def test_total():\n    pass\n")
    drive(engine, 4)
    assert kept(tmp_path) == [{"path": PATH, "text": TEXT}]


def test_a_text_that_gains_a_test_under_way_gives_the_round_none(tmp_path):
    engine, tracker = built(tmp_path, "the body")
    drive(engine, 1)
    tracker.body = BODY
    drive(engine, 2)
    assert kept(tmp_path) == []


def test_a_section_that_cannot_be_read_is_journalled_as_a_problem(tmp_path):
    engine, _ = built(tmp_path, f"the body\n\n## Test\n\nFile: `{PATH}`\n\n```python\nnever closed\n")
    drive(engine, 1)
    assert kept(tmp_path) == [{"problem": bug_tests.UNREADABLE}]


def test_a_heading_inside_a_fence_gives_no_test(tmp_path):
    engine, _ = built(tmp_path, "the body\n\n```\n## Test\n```\n")
    drive(engine, 1)
    assert kept(tmp_path) == []


def test_a_restarted_task_reads_its_text_again(tmp_path):
    engine, tracker = built(tmp_path, BODY)
    drive(engine, 2)
    journal(tmp_path).append({"restart": True, "source": "owner"})
    tracker.body = bug_tests.write("the body", PATH, "changed = 1\n")
    drive(engine, 1)
    assert kept(tmp_path)[-1] == {"path": PATH, "text": "changed = 1\n"}


def checked(engine):
    """What the `rules` step said, the first time the engine ran it."""
    for outcome in drive(engine, 12):
        if getattr(outcome.decision, "name", None) == "rules":
            return outcome.result
    raise AssertionError("the rules step did not run")


def test_a_section_that_cannot_be_read_is_a_problem(tmp_path):
    engine, _ = built(tmp_path, f"the body\n\n## Test\n\nFile: `{PATH}`\n\n```python\nnever closed\n")
    engine.git.fetch, engine.git.changed_paths = lambda *refs: None, lambda *args, **kwargs: []     # the fakes' git has no diff
    assert checked(engine) == "changed"
    [problems] = [e["data"]["problems"] for e in journal(tmp_path).read() if e.get("result") == "changed"]
    assert problems == [bug_tests.UNREADABLE]


@pytest.mark.parametrize("before, after, problems, settled", [
    (None, TEXT, [], True),                                     # added as it was written
    (TEXT, TEXT, [], True),                                     # the target holds it already
    (None, None, [NOT_GIVEN], True),                            # left out
    (None, TEXT + "\n", [NOT_GIVEN], True),                     # changed
    (TEXT, "changed = 1\n", [NOT_GIVEN], True),
    ("another = 1\n", TEXT, [], False),                         # a rule that was there is changed: the rules say so
])
def test_the_given_test_is_held_as_it_was_written(before, after, problems, settled):
    assert bug_tests.held({"path": PATH, "text": TEXT}, before, after) == (problems, settled)
