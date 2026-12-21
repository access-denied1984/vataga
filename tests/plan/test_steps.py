"""The plan of a task body (`vataga/plan/domain`): the `## Steps` section, its problems, the body without it, the size of a step."""
import pytest

from vataga.plan.domain import SIZES, Plan, Step, plan_of, size_of, without_steps

ITEM = "{n}. Goal {n}\n   Files: a{n}.py, tests/test_a{n}.py\n   Green: tests/test_a{n}.py::test_one{extra}\n"


def body(items=3, tail="## Notes\nafter\n", **edit):
    text = "".join(ITEM.format(n=n, extra=edit.get(f"extra{n}", "")) for n in range(1, items + 1))
    return f"Intro line.\n\n## Steps\n{text}\n{tail}"


def test_no_section_is_no_plan_and_no_problem():
    assert plan_of("Just a card.\n\n## Notes\nx") == (None, ())


def test_three_items_are_three_steps():
    plan, problems = plan_of(body())
    assert problems == () and isinstance(plan, Plan) and len(plan.steps) == 3
    assert plan.steps[1] == Step(2, "Goal 2", ("a2.py", "tests/test_a2.py"), ("tests/test_a2.py::test_one",), None)
    assert [s.number for s in plan.steps] == [1, 2, 3]


def test_the_key_follows_the_section_only():
    first, _ = plan_of(body())
    other_tail, _ = plan_of(body(tail="## Other\nchanged\n"))
    changed, _ = plan_of(body(extra2="[x]"))
    assert first.key == other_tail.key and len(first.key) == 12 and first.key != changed.key


def test_an_item_without_a_test_is_a_problem_of_its_step():
    text = "## Steps\n1. One\n   Green: t.py::a\n2. Two\n   Files: b.py\n"
    plan, problems = plan_of(text)
    assert plan is None and len(problems) == 1 and problems[0].startswith("step 2")


def test_a_size_outside_sizes_is_a_problem():
    plan, problems = plan_of("## Steps\n1. One\n   Green: t.py::a\n   Size: xl\n")
    assert plan is None and problems[0].startswith("step 1")


def test_a_size_in_sizes_is_read():
    plan, _ = plan_of("## Steps\n1. One\n   Green: t.py::a\n   Size: M\n")
    assert plan.steps[0].size == "m" and SIZES == ("s", "m", "l")


def test_an_item_without_a_goal_is_a_problem():
    plan, problems = plan_of("## Steps\n1.\n   Green: t.py::a\n")
    assert plan is None and problems[0].startswith("step 1")


def test_another_label_line_is_a_problem():
    plan, problems = plan_of("## Steps\n1. One\n   Green: t.py::a\n   Notes: x\n")
    assert plan is None and problems[0].startswith("step 1")


def test_a_section_with_no_item_is_a_problem():
    plan, problems = plan_of("## Steps\nnothing here\n")
    assert plan is None and problems


def test_a_test_id_with_a_comma_in_its_brackets_stays_whole():
    plan, _ = plan_of("## Steps\n1. One\n   Green: t.py::a[1,2], t.py::b\n")
    assert plan.steps[0].green == ("t.py::a[1,2]", "t.py::b")


def test_without_steps_drops_the_section_only():
    kept = without_steps(body())
    assert "## Steps" not in kept and "Goal" not in kept and "Intro line." in kept and "## Notes\nafter" in kept


def test_without_steps_of_a_section_at_the_end():
    assert without_steps("Intro\n\n## Steps\n1. a\n   Green: t.py::a\n").strip() == "Intro"


def test_without_steps_leaves_a_body_without_the_section():
    assert without_steps("Intro\n\n## Notes\nx\n") == "Intro\n\n## Notes\nx\n"


LABELS = {"s": "size/s", "m": "size/m", "l": "size/l"}


def test_size_of_prefers_the_step():
    step = Step(1, "g", (), ("t",), "l")
    assert size_of(step, ("size/s",), LABELS) == "l"


@pytest.mark.parametrize("labels, want", [(("bug", "size/m"), "m"), (("bug",), "")])
def test_size_of_reads_the_label_backwards(labels, want):
    assert size_of(Step(1, "g", (), ("t",), None), labels, LABELS) == want
    assert size_of(None, labels, LABELS) == want
