"""The section `## Test` of a text: the test of a bug, written and read back (`vataga/findings/domain/bug_tests.py`)."""
import pytest

from vataga.findings.application import bug_tests

PATH = "tests/bugs/test_total.py"
TEXT = "from cart import total\n\n\ndef test_total_of_nothing():\n    assert total([]) == 0\n"


def test_a_section_reads_back_as_it_was_written():
    written = bug_tests.write("The total of an empty cart fails.", PATH, TEXT)

    assert written == f"The total of an empty cart fails.\n\n## Test\n\nFile: `{PATH}`\n\n```python\n{TEXT}```"
    assert bug_tests.read(written) == {"path": PATH, "text": TEXT}


def test_a_text_that_holds_a_fence_reads_back_whole():
    for fence in ("```", "````", "~~~"):     # not parametrized: the plan names this test without an example
        text = f'DOC = """\n{fence}\n## Test\n\nFile: `other.py`\n{fence}\n"""\n'

        assert bug_tests.read(bug_tests.write("A bug.", PATH, text)) == {"path": PATH, "text": text}, fence


def test_a_text_without_a_last_newline_reads_back_with_one():
    assert bug_tests.read(bug_tests.write("", PATH, "x = 1"))["text"] == "x = 1\n"


@pytest.mark.parametrize("before", ["```\n## Test\n\nFile: `other.py`\n\n```\nx\n```\n```",   # shown as code
                                    "## Test\n\nRun it by hand.",                                # a heading of its own
                                    "Its output:\n```\nboom",                                    # left open
                                    "~~~~\nboom\n~~~"])
def test_what_stands_before_the_section_does_not_hide_it(before):
    assert bug_tests.read(bug_tests.write(before, PATH, TEXT)) == {"path": PATH, "text": TEXT}


def test_a_section_saved_with_windows_line_ends_reads_back():
    assert bug_tests.read(bug_tests.write("A bug.", PATH, TEXT).replace("\n", "\r\n")) == {"path": PATH, "text": TEXT}


def test_what_was_added_after_the_section_is_not_part_of_it():
    assert bug_tests.read(bug_tests.write("A bug.", PATH, TEXT) + "\n\nSeen again.\n") == {"path": PATH, "text": TEXT}


@pytest.mark.parametrize("body", [None, "", "A bug.", "## Test\n\nRun it by hand.",
                                  f"## Test\n\nFile: `{PATH}`\n\n```python\nx = 1",               # cut off
                                  f"````\n## Test\n\nFile: `{PATH}`\n\n```\nx = 1\n```\n````"])   # an example
def test_a_text_without_the_section_holds_no_test(body):
    assert bug_tests.read(body) is None
