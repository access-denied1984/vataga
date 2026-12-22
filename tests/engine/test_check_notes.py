"""`{check_notes}` of the PR body (docs/adr/0012): the flaky tests and the base failures of the checks of the head."""
from vataga.engine import pr_body, run
from vataga.engine.ports import Task
from tests.engine.test_run import LOADED

TASK = Task(7, "t", "open", "queue", "https://t/7", "")
FLOW = run.flow_of_settings(LOADED, "task")


def body_of(entries, template="{checks}|{check_notes}|"):
    return pr_body.render(template, entries, "h", TASK, "", 20, "/w", "/h", FLOW)


def checks(tests, head="h", result="passed"):
    return {"step": "checks", "result": result, "head": head, "data": {"tests": tests}}


def test_the_notes_name_each_flaky_test_and_base_failure():
    notes = pr_body.notes_of(FLOW, [checks({"task": [], "flaky": ["a.py::t3"], "base": ["a.py::t2"]})], "h")
    assert notes.splitlines() == ["- base failure `a.py::t2`: it fails without the change of the task",
                                  "- flaky `a.py::t3`: it passed when run again"]


def test_without_flaky_tests_or_base_failures_the_notes_are_empty():
    assert pr_body.notes_of(FLOW, [checks({"task": ["a.py::t1"], "flaky": [], "base": []})], "h") == ""
    assert pr_body.notes_of(FLOW, [], "h") == ""
    assert pr_body.notes_of(FLOW, [{"step": "checks", "result": "passed", "head": "h", "data": {"exit": 0}}], "h") == ""


def test_the_notes_are_those_of_the_checks_of_the_head():
    entries = [checks({"task": [], "flaky": ["a.py::old"], "base": []}, head="g"), checks({"task": [], "flaky": [], "base": []})]
    assert pr_body.notes_of(FLOW, entries, "h") == ""


def test_the_body_puts_the_notes_between_blank_lines_and_none_leaves_no_gap():
    entries = [checks({"task": [], "flaky": ["a.py::t3"], "base": []})]
    assert body_of(entries) == "passed|\n- flaky `a.py::t3`: it passed when run again\n|\n"
    assert body_of([]) == "none||\n"
