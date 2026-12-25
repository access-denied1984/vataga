"""A head of a task whose own example still carries the target tag (`rules.still_off`, `run.run_rules`)."""
from types import SimpleNamespace

import pytest

from vataga.engine import rules, run
from vataga.ports.tracker import TrackerError

FEATURE = "Feature: A\n\n  @target @task-{}\n  Scenario: x\n    Given a\n"
PATH = "product/a.feature"


def test_an_example_with_the_own_tag_and_the_target_tag_is_still_off():
    found = rules.still_off({"@task-1"}, "@target", {PATH: FEATURE.format(1)})
    assert found == [f"{PATH}:4: this example of the task is still off"]


@pytest.mark.parametrize("text", [FEATURE.format(2), FEATURE.format(1).replace("@target ", ""), "not a feature\n", None])
def test_another_tasks_example_one_turned_on_and_an_unreadable_file_are_not(text):
    assert rules.still_off({"@task-1"}, "@target", {PATH: text}) == []


def test_each_examples_block_that_is_off_is_named_at_its_own_line():
    text = ("Feature: A\n\n  @task-1\n  Scenario Outline: x\n    Given <a>\n\n    @target\n    Examples: one\n      | a |\n      | 1 |\n\n"
            "    Examples: two\n      | a |\n      | 2 |\n")
    assert rules.still_off({"@task-1"}, "@target", {PATH: text}) == [f"{PATH}:8: this example of the task is still off"]


def ask(number, works="task", members=()):
    tracker = SimpleNamespace(epic_tasks=lambda id: list(members))
    return run.own_numbers(SimpleNamespace(works=run.WORKS_ON[works], ref=SimpleNamespace(id=str(number)), tracker=tracker))


def test_a_task_answers_for_itself():
    assert ask(5) == [5]


def test_an_epic_answers_for_its_members():
    assert ask(9, "epic", members=[1, 2]) == [1, 2]


def test_members_that_cannot_be_read_hold_the_step():
    def down(id):
        raise TrackerError("down")
    ctx = SimpleNamespace(works=run.WORKS_ON["epic"], ref=SimpleNamespace(id="9"), tracker=SimpleNamespace(epic_tasks=down))
    with pytest.raises(run.Unreadable):
        run.own_numbers(ctx)
