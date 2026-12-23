"""The place of a finding (docs/adr/0014): the code it points at, not its line."""
import re

import pytest

from vataga.findings.domain.place import Place, digest_of, place_of, place_of_test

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


# ---- a Markdown file: the paragraph that holds the line

MARKDOWN = """# Title

intro line

## Decision

1. **A failed test of the task's checks is not a role's finding**
   and its second line.

Another   paragraph
with two lines.

another paragraph
"""


def md(line, text=MARKDOWN):
    return place_of("docs/a.md", text, line, [])


def test_a_paragraph_is_named_by_its_heading_and_its_first_line_with_spacing_collapsed():
    assert md(7).name == "## Decision / 1. **A failed test of the task's checks is not a role's find"      # cut at 60 characters
    assert md(10).name == "## Decision / Another paragraph"


def test_every_line_of_a_paragraph_is_its_place():
    assert md(7) .name == md(8).name and md(10).name == md(11).name and md(8).name != md(10).name


def test_a_heading_is_a_block_of_its_own():
    assert md(5).name == "# Title / ## Decision" and md(6).line == 6 and md(7).name != md(5).name


def test_a_block_without_a_heading_above_is_named_by_its_first_line():
    assert place_of("a.md", "first\n\nsecond\n", 3, []).name == "second"


def test_a_name_that_occurs_again_in_a_markdown_file_is_numbered():
    text = "same\n\nsame\n"
    assert place_of("a.md", text, 1, []).key() == "a.md::same" and place_of("a.md", text, 3, []).key() == "a.md::same#2"


def test_a_blank_line_or_a_line_past_the_end_of_a_markdown_file_is_its_own_place():
    assert md(2).key() == "docs/a.md:2" and md(99).key() == "docs/a.md:99"


# ---- another file: the regexes of `findings.places`

JS = "const a = 1;\nfunction first() {\n  return 1;\n}\n\nit('does a thing', () => {\n  run();\n});\nfunction first() {\n}\n"
JS_PATTERN = r"^\s*(?:export\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*['\"`](.+?)['\"`]"


def js(line):
    return place_of("a.js", JS, line, [JS_PATTERN])


def test_a_line_is_in_the_place_of_the_nearest_matching_line_above_it():
    assert js(3).key() == "a.js::first" and js(7).key() == "a.js::does a thing"


def test_the_name_is_the_first_group_that_matched_and_a_repeat_is_numbered():
    assert js(9).key() == "a.js::first#2" and js(2).key() == "a.js::first"


def test_a_line_above_every_match_is_its_own_place():
    assert js(1).key() == "a.js:1"


def test_a_python_or_markdown_file_ignores_the_patterns():
    assert place_of("a.py", "x = 1\n", 1, [r"(x)"]).key() == "a.py:1" and place_of("a.md", "x\n", 1, [r"(x)"]).key() == "a.md::x"


# ---- the digest of a place

def digest(path, text, place, patterns=()):
    return digest_of(path, text, place, list(patterns))


def test_the_digest_is_twelve_hex_digits_of_the_text_of_the_place():
    found = digest("a.py", SOURCE, at(4))
    assert re.fullmatch(r"[0-9a-f]{12}", found)


def test_a_change_in_the_place_changes_its_digest_and_a_change_elsewhere_does_not():
    before = digest("a.py", SOURCE, at(4))
    assert digest("a.py", SOURCE.replace("return 2", "return 22"), at(4)) == before
    assert digest("a.py", SOURCE.replace("return 1", "return 11"), at(4)) != before
    assert digest("a.py", "\n\n\n" + SOURCE, at(4)) == before     # moved down: the same text


def test_trailing_spaces_do_not_change_a_digest():
    assert digest("a.py", SOURCE.replace("return 1", "return 1   "), at(4)) == digest("a.py", SOURCE, at(4))


def test_a_place_is_found_in_the_text_by_its_name_a_decorator_included():
    place = at(12)
    assert digest("a.py", SOURCE, place) == digest("a.py", SOURCE.replace("return 3", "return 3"), place)
    assert digest("a.py", SOURCE.replace("@staticmethod", "@classmethod"), place) != digest("a.py", SOURCE, place)


def test_a_test_id_place_is_found_by_its_name():
    place = place_of_test("a.py::Box.inner", PATTERN)
    assert digest("a.py", SOURCE, place) == digest("a.py", SOURCE, at(9))


def test_a_place_that_is_not_in_the_text_has_no_digest():
    assert digest("a.py", "x = 1\n", at(4)) is None and digest("a.py", None, at(4)) is None
    assert digest("a.py", "def broken(:\n", at(4)) is None


def test_a_line_place_is_the_line_at_its_number():
    assert digest("a.txt", "one\ntwo\n", Place("a.txt", None, 2)) == digest("a.txt", "x\ntwo\n", Place("a.txt", None, 2))
    assert digest("a.txt", "one\ntwo\n", Place("a.txt", None, 3)) is None


def test_a_markdown_paragraph_digest_covers_its_lines():
    place = md(10)
    assert digest("docs/a.md", MARKDOWN, place) != digest("docs/a.md", MARKDOWN.replace("two lines", "three lines"), place)
    assert digest("docs/a.md", MARKDOWN, place) == digest("docs/a.md", MARKDOWN.replace("its second line", "its 2nd line"), place)


def test_a_pattern_place_runs_to_the_line_before_the_next_match():
    place = js(2)
    assert digest("a.js", JS, place, [JS_PATTERN]) == digest("a.js", JS.replace("run();", "walk();"), place, [JS_PATTERN])
    assert digest("a.js", JS, place, [JS_PATTERN]) != digest("a.js", JS.replace("return 1;", "return 2;"), place, [JS_PATTERN])
