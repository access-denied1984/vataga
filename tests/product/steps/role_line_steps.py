"""Steps of the features of how a role names the line of a finding: the shipped instructions of a role, read as text by the `When` of restated_steps. `scene` comes from conftest."""
import re

from pytest_bdd import then


@then("they say that a failing test is named by the line of its def")
def _test_line(scene):
    assert re.search(r"failing test, the line of its `def`", scene.instructions)


@then("they say that a file as a whole is named by its line 1")
def _file_line(scene):
    assert re.search(r"file as a whole, `:1`", scene.instructions)
