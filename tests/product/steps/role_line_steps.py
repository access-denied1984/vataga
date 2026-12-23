"""Steps of the features of how a role names the line of a finding: the shipped instructions of a role, read as text. `scene` comes from conftest."""
import re

from pytest_bdd import parsers, then, when

from vataga import shipped


@when(parsers.parse('the shipped instructions of the role "{role}" are read'))
def _read(scene, role):
    scene.instructions = " ".join((shipped.DIR / "roles" / f"{role}.md").read_text("utf-8").split())


@then("they say that a failing test is named by the line of its def")
def _test_line(scene):
    assert re.search(r"failing test, the line of its `def`", scene.instructions)


@then("they say that a file as a whole is named by its line 1")
def _file_line(scene):
    assert re.search(r"file as a whole, `:1`", scene.instructions)
