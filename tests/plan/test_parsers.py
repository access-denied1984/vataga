"""The task parser `steps` (`vataga/plan/adapters`) and what the application is handed it for."""
import pytest

from vataga.plan import adapters
from vataga.plan.adapters import StepsParser, parser_named
from vataga.plan.application import read, without_plan
from vataga.plan.domain import Filed, plan_of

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


class Added:
    fields = {"boxes": "int"}

    def read(self, body, labels, size_labels):
        return Filed(None, {"boxes": 0})

    def without_plan(self, body):
        return body


class Entry:
    """An entry point of `vataga.plan.parsers`, as far as it is used."""

    def __init__(self, name, target):
        self.name, self.target = name, target

    def load(self):
        if isinstance(self.target, Exception):
            raise self.target
        return self.target


@pytest.fixture
def registered(monkeypatch):
    entries = []
    monkeypatch.setattr(adapters, "entry_points_of", lambda: entries)
    return entries


def test_the_shipped_parsers_need_no_package(registered):
    assert isinstance(parser_named("steps"), StepsParser)
    none = parser_named("")
    filed = read(none, BODY, ("size/m",), SIZE_LABELS)
    assert dict(none.fields) == {} and filed == Filed(None, {})
    assert without_plan(none, BODY) == BODY


def test_any_other_name_is_an_entry_point(registered):
    registered.append(Entry("boxes", Added))
    assert isinstance(parser_named("boxes"), Added)


@pytest.mark.parametrize("entries", [
    [],
    [Entry("boxes", Added), Entry("boxes", Added)],
    [Entry("boxes", ImportError("no module"))],
    [Entry("boxes", None)],                                      # what it names cannot be made
], ids=["missing", "doubled", "not imported", "not made"])
def test_a_parser_that_cannot_be_had_is_no_parser(registered, entries):
    registered.extend(entries)
    with pytest.raises(LookupError, match="no parser 'boxes'"):
        parser_named("boxes")
