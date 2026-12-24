"""Steps of `product/task-workflow/forbidden-word.feature`: what the roles of a public repository are told. `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from tests.product.steps.role_failed_steps import step_until
from tests.product.steps.workflow_steps import REFERENCE, serve, settings_of


@given(parsers.parse('a public repository and a list with the word "{word}"'))
def _public(scene, monkeypatch, word):
    listed = scene.tmp.parent / "deny_terms.txt"
    listed.write_text(f"{word}\n")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(listed))
    scene.ctx = serve(scene.tmp, extra="public = true\n")


@given("the settings keep the words from the provider of the worker")
def _left_out(scene):
    providers = {model.partition(":")[0] for model in scene.ctx.loaded.value("roles.worker.models")}
    settings_of(scene.ctx, "".join(f"[providers.{name}]\ndeny_terms = false\n" for name in sorted(providers)))


@when("the worker of task 1 is started")      # "the reviewer of task 1 is started" is a step of `answer_schema_steps`, for both features
def _worker_started(scene):
    step_until(scene, REFERENCE, lambda: bool(scene.ctx.engine.agent.prompts))


def told(scene):
    """The prompt of the run started last: the one the `When` stepped the task to."""
    return scene.ctx.engine.agent.prompts[-1][2]


@then(parsers.parse('it is told not to write "{word}"'))
def _told(scene, word):
    assert f"- {word}" in told(scene).splitlines() and "never write" in told(scene)


@then(parsers.parse('it is not told the word "{word}"'))
def _not_told(scene, word):
    assert word not in told(scene)
