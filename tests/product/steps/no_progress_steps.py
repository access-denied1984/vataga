"""Steps of `product/task-workflow/no-progress.feature`: a worker scripted to commit or not and to ask a question, and what its runs ended as.
`scene` comes from conftest."""
import re

from pytest_bdd import given, parsers, then

from tests.product.steps.role_failed_steps import agent_of, script
from tests.product.steps.workflow_steps import BRANCH, ctx_of, journal, settings_of

DONE = ("done", {})


def question(text, options):
    """The data of a question: `options` is the phrase of the feature (`the option "a"`, `the options "a" and "b"`, `... and the kind "keys"`)."""
    kind = re.search(r' and the kind "([^"]+)"', options)
    ids = re.findall(r'"([^"]+)"', options.split(" and the kind")[0])
    return {"question": text, "options": [{"id": one, "label": one} for one in ids], **({"kind": kind.group(1)} if kind else {})}


def worker_asks(scene, work, text, options, after=None):
    script(scene, "worker", ("ask_owner", question(text, options)), *([after] if after else []))
    if work == "commits one file":
        ctx_of(scene).engine.agent.effects[("worker", 1, 0)] = lambda world: world.local.__setitem__(BRANCH, "local-2")
    else:
        assert work == "commits nothing", work


@given(parsers.re(r'the worker of task 1 (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>.+) in its first run and finishes in its second'))
def _asks_then_done(scene, work, text, options):
    worker_asks(scene, work, text, options, DONE)


@given(parsers.re(r'the worker of task 1 (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>.+) in every run'))
def _asks_every_run(scene, work, text, options):
    worker_asks(scene, work, text, options)


@given(parsers.re(r'the worker of task 1 (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>(?!.* in (its first|every) run).+)'))
def _asks(scene, work, text, options):
    worker_asks(scene, work, text, options)


@given(parsers.parse('the repository\'s questions.continue_ids are "{ids}"'))
def _continue_ids(scene, ids):
    settings_of(ctx_of(scene), f'[repositories.demo.questions]\ncontinue_ids = ["{ids}"]\n')


@then(parsers.parse('the first run of the worker of task 1 ended "{result}"'))
def _first_run(scene, result):
    ended = [entry["result"] for entry in journal(scene.ctx).read() if entry.get("step") == "worker" and "result" in entry]
    assert ended and ended[0] == result, ended


@then("the orchestrator was not started for task 1")
def _no_orchestrator(scene):
    assert agent_of(scene).runs("orchestrator", 1) == 0
