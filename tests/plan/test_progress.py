"""`plan.progress`: which steps of a plan are done and which is next, from the passed checks of the journal and what the head holds."""
from vataga.plan.domain import Plan, Step, progress

PLAN = Plan(tuple(Step(n, f"goal {n}", (), (f"t.py::t{n}",), None) for n in (1, 2, 3)), "k")


def held(*commits):
    return lambda commit: commit in commits


def test_nothing_passed_leaves_the_first_step_next():
    found = progress(PLAN, [], held())
    assert found.done == () and found.next.number == 1


def test_a_step_is_done_when_the_head_holds_a_commit_its_check_passed_on():
    found = progress(PLAN, [(1, "a"), (2, "b")], held("a", "b"))
    assert found.done == (1, 2) and found.next.number == 3


def test_a_commit_the_head_holds_no_longer_leaves_its_step_next():
    found = progress(PLAN, [(1, "a"), (2, "b")], held("b"))
    assert found.done == (2,) and found.next.number == 1


def test_a_step_passed_again_after_its_commit_was_lost_is_done_by_the_later_one():
    assert progress(PLAN, [(1, "lost"), (1, "a")], held("a")).done == (1,)


def test_with_every_step_done_none_is_next():
    assert progress(PLAN, [(1, "a"), (2, "a"), (3, "a")], held("a")).next is None
