"""Steps of the example of `product/task-workflow/step-failed.feature` about a workflow that says nothing of a failing step."""
from pytest_bdd import given, parsers, then

from tests.product.steps.settings_steps import _layer


@given(parsers.parse('the settings hold a workflow that runs steps and has no interrupt that reads "{fact}"'))
def _no_interrupt(scene, fact):
    _layer(scene, '[workflows.task.interrupts."step fails"]\ndisabled = true\n')


@then("they are refused, and the problem names that workflow")
def _refused_for_the_silence(scene):
    assert scene.refused is not None, "the settings were loaded"
    text = " ".join(map(str, [scene.refused, *scene.refused.others]))
    assert "workflows.task interrupts: " in text and "failures_in_row" in text, text
