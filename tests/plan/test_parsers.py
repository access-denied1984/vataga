"""The task parser `steps` (`vataga/plan/adapters`) and what the application is handed it for."""
from vataga.plan.adapters import StepsParser
from vataga.plan.application import read, without_plan
from vataga.plan.domain import plan_of

SIZE_LABELS = {"s": "size/s", "m": "size/m", "l": "size/l"}
BODY = "Why.\n\n## Steps\n1. One\n   Green: t.py::one\n2. Two\n   Green: t.py::two\n"


def test_steps_gives_the_plan_and_its_fields():
    filed = read(StepsParser(), BODY, ("size/m", "bug"), SIZE_LABELS)
    assert filed.plan == plan_of(BODY)[0] and filed.problems == ()
    assert filed.fields == {"steps": 2, "size": "m", "unread": ""}
    assert dict(StepsParser.fields) == {"steps": "int", "size": "string", "unread": "string"}


def test_the_steps_are_counted_when_one_cannot_be_read():
    body = "## Steps\n1. One\n   Green: t.py::one\n2. Two\n3. Three\n"
    filed = read(StepsParser(), body, (), SIZE_LABELS)
    assert filed.plan is None and filed.problems == plan_of(body)[1] and len(filed.problems) == 2
    assert filed.fields == {"steps": 3, "size": "", "unread": "; ".join(filed.problems)}


def test_a_body_without_a_plan_has_the_fields_and_no_problem():
    for body in ("", "Why.", "## Steps\n\nnone yet\n"):
        filed = read(StepsParser(), body, (), SIZE_LABELS)
        assert filed.plan is None and filed.fields["steps"] == 0
        assert filed.fields["unread"] == "; ".join(filed.problems)


def test_the_size_is_empty_with_more_than_one_size_label():
    assert read(StepsParser(), BODY, ("size/s", "size/m"), SIZE_LABELS).fields["size"] == ""


def test_the_body_without_its_plan():
    assert without_plan(StepsParser(), BODY) == "Why.\n\n"
