"""The place of a finding (docs/adr/0014): the code it points at, not its line."""
import pytest

from vataga.findings.domain.place import Place, place_of, place_of_test

PATTERN = r"^(?P<file>[^:\s]+)::(?P<name>[^\[\s]+)"

SOURCE = '''import os


def first():
    return 1


class Box:
    def inner(self):
        return 2

    @staticmethod
    def decorated():
        return 3


def first():
    return 4
'''


def at(line, text=SOURCE, path="a.py"):
    return place_of(path, text, line, [])


def test_the_innermost_def_holds_the_line():
    assert at(10) == Place("a.py", "Box.inner", 10)


def test_a_class_body_line_is_the_place_of_the_class():
    assert at(8).name == "Box"


def test_a_decorator_line_belongs_to_its_def():
    assert at(12).name == "Box.decorated"


def test_a_line_outside_any_def_is_its_own_place():
    place = at(1)
    assert place == Place("a.py", None, 1) and place.key() == "a.py:1"


def test_a_name_that_occurs_again_is_numbered_from_its_second_occurrence():
    assert at(4).key() == "a.py::first" and at(17).key() == "a.py::first#2"


def test_an_async_def_is_a_place():
    assert place_of("a.py", "async def run():\n    pass\n", 2, []).key() == "a.py::run"


@pytest.mark.parametrize("text", [None, "def broken(:\n    pass\n"])
def test_a_file_that_cannot_be_read_or_parsed_gives_the_line(text):
    assert place_of("a.py", text, 5, []).key() == "a.py:5"


def test_a_file_that_is_not_python_gives_the_line():
    assert place_of("a.txt", "def first():\n    pass\n", 2, []).key() == "a.txt:2"


def test_a_test_id_has_the_place_of_its_test():
    assert place_of_test("tests/a.py::test_t1", PATTERN) == Place("tests/a.py", "test_t1", 0)


def test_a_parameter_is_no_part_of_the_name_and_a_class_is_joined_by_a_dot():
    assert place_of_test("tests/a.py::C::test_x[1]", PATTERN).key() == "tests/a.py::C.test_x"


def test_an_id_the_regex_does_not_match_has_no_place():
    assert place_of_test("not a test", PATTERN) is None


def test_the_place_of_a_test_equals_the_place_of_its_lines():
    text = "def test_t1():\n    assert 1\n"
    assert place_of("tests/a.py", text, 2, []).key() == place_of_test("tests/a.py::test_t1", PATTERN).key()
