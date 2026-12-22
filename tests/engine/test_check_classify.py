"""The pure part of the reruns of a failed check (docs/adr/0012): reading the output and telling a test of the task from the others."""
import pytest

from vataga.engine import checks

FAILURES = r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$"
COUNTS = [r"(\d+) failed", r"(\d+) errors?"]
OUTCOMES = r"^(PASSED|FAILED|ERROR) (\S+?)(?: - .*)?$"


def test_failed_ids_are_read_per_line_once_in_order():
    text = "x\nFAILED a.py::t2 - boom\nERROR a.py::t1\nFAILED a.py::t2 - boom\n  FAILED indented\n"
    assert checks.failed_ids(text, FAILURES) == ["a.py::t2", "a.py::t1"]


def test_failed_ids_of_text_with_none_is_empty():
    assert checks.failed_ids("all fine\n", FAILURES) == []


def test_failed_count_sums_every_match_of_every_pattern():
    assert checks.failed_count("2 failed, 5 passed, 1 error in 3s\n1 failed\n", COUNTS) == 4


def test_failed_count_without_a_match_is_zero():
    assert checks.failed_count("5 passed", COUNTS) == 0


def test_outcomes_map_an_id_to_its_lowercase_outcome():
    text = "PASSED a.py::t1\nFAILED a.py::t2 - x\nSKIPPED [1] a.py:3: why\nERROR a.py::t3\n"
    assert checks.outcomes(text, OUTCOMES) == {"a.py::t1": "passed", "a.py::t2": "failed", "a.py::t3": "error"}


@pytest.mark.parametrize("head,base,expected", [
    ("failed", "passed", "task"),
    ("failed", None, "task"),
    ("error", "failed", "base"),
    ("failed", "error", "base"),
    ("failed", "failed", "base"),
    ("skipped", "passed", "task"),
    (None, "passed", "task"),
    ("passed", "passed", "flaky"),
    ("passed", None, "flaky"),
])
def test_a_test_is_the_tasks_unless_the_reruns_show_otherwise(head, base, expected):
    found = checks.classify(["a.py::t"], {"a.py::t": head} if head else {}, {"a.py::t": base} if base else {}, set())
    assert found == {"task": [], "flaky": [], "base": [], **{expected: ["a.py::t"]}}


def test_a_test_that_passes_again_in_a_changed_file_is_the_tasks():
    found = checks.classify(["a.py::t", "b.py::t"], {"a.py::t": "passed", "b.py::t": "passed"}, {}, {"a.py"})
    assert found == {"task": ["a.py::t"], "flaky": ["b.py::t"], "base": []}


def test_the_lists_keep_the_order_of_the_failed_tests():
    head = {"x::3": "failed", "x::1": "failed", "x::2": "failed"}
    found = checks.classify(["x::3", "x::1", "x::2"], head, {"x::3": "failed", "x::2": "passed"}, set())
    assert found == {"task": ["x::1", "x::2"], "flaky": [], "base": ["x::3"]}
