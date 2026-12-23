"""Whether a finding restates a failed test (docs/adr/0014, decision 1)."""
from vataga.findings.application import restates
from vataga.findings.domain.place import Place
from vataga.findings.domain.restated import restated_test

PATTERN = r"^(?P<file>[^:\s]+)::(?P<name>[^\[\s]+)"
TEXT = "\n" * 9 + "def test_t1():\n" + "    pass\n" * 9 + "\ndef test_t2():\n" + "    pass\n" * 7     # test_t1 on lines 10 to 19


def failed(*ids):
    return {one: Place(one.split("::")[0], one.split("::")[-1], 0) for one in ids}


def test_a_finding_at_the_place_of_a_failed_test_restates_it():
    place = Place("tests/a.py", "test_t1", 12)
    assert restated_test(place, "x", "y", failed("tests/a.py::test_t1")) == "tests/a.py::test_t1"


def test_a_finding_elsewhere_that_names_the_test_restates_it():
    place = Place("vataga/x.py", None, 3)
    assert restated_test(place, "test_t1 got 200", "y", failed("tests/a.py::test_t1")) == "tests/a.py::test_t1"
    assert restated_test(place, "x", "see tests/a.py::test_t1.", failed("tests/a.py::test_t1")) == "tests/a.py::test_t1"


def test_a_name_that_is_part_of_a_longer_word_is_not_named():
    place = Place("vataga/x.py", None, 3)
    assert restated_test(place, "test_t10 names no reason", "y", failed("tests/a.py::test_t1")) is None
    assert restated_test(place, "x_test_t1", "y", failed("tests/a.py::test_t1")) is None


def test_the_name_of_a_test_with_a_parameter_is_the_name_without_it():
    place = Place("vataga/x.py", None, 3)
    assert restated_test(place, "test_x is flaky", "y", {"tests/a.py::C::test_x[1]": None}) == "tests/a.py::C::test_x[1]"


def test_a_finding_that_names_no_failed_test_restates_none():
    assert restated_test(Place("tests/a.py", "test_t2", 25), "test_t2 builds twice", "y", failed("tests/a.py::test_t1")) is None
    assert restated_test(Place("a.py", None, 1), "x", "y", {}) is None


def test_restates_reads_the_place_of_the_line_in_the_file():
    ids = ["tests/a.py::test_t1"]
    assert restates("tests/a.py", TEXT, 12, "x", "y", ids, [], PATTERN) == ids[0]
    assert restates("tests/a.py", TEXT, 25, "x", "y", ids, [], PATTERN) is None


def test_restates_with_no_file_text_compares_the_line_and_the_words():
    ids = ["tests/a.py::test_t1"]
    assert restates("tests/a.py", None, 12, "x", "y", ids, [], PATTERN) is None
    assert restates("tests/b.py", None, 12, "test_t1 fails", "y", ids, [], PATTERN) == ids[0]
