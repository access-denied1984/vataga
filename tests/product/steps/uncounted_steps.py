"""Steps of the examples of a visit by an edge that does not count: the settings add an edge from the worker back to itself, the worker is scripted per run,
and the rounds it used are the visits of its node, read from the journal as the engine reads it. The daemon is made when the first `When` needs it."""
from pytest_bdd import given, parsers, then

from vataga.engine import replay as replay_module
from vataga.engine import settings
from tests.product.steps.workflow_steps import journal, plan
from tests.product.world import REPOSITORY

AGAIN = ('[roles.worker]\nverdicts = ["done", "ask_owner", "again"]\n'
         '[workflows.task.edges."worker: again"]\nfrom = "worker"\nto = "worker"\nwhen = "result == \'again\'"\norder = 0\ncounts = false\n'
         '[workflows."task local".edges."worker: again"]\nfrom = "worker"\nto = "@owner"\nwhen = "result == \'again\'"\n')      # the role is shared: its verdict needs an edge here too


@given('a workflow where the worker\'s result "again" goes back to the worker by an edge that does not count')
def _again_edge(scene):
    plan(scene)["extra"] += AGAIN


@given(parsers.parse('the worker of task 1 answers "again" in its first {times:d} runs and finishes in its fifth'))
def _worker_again(scene, times):
    plan(scene)["verdicts"][("worker", 1)] = [("again", {})] * times + [("done", {})]


@then(parsers.parse("the worker of task 1 has used {used:d} of its rounds"))
def _rounds_used(scene, used):
    ctx = scene.ctx
    scheme = ctx.loaded.scheme(REPOSITORY, "task")
    found = replay_module.replay(scheme, journal(ctx).read(), settings.SettingsLive(ctx.loaded, REPOSITORY))
    assert found.visits("worker") == used
