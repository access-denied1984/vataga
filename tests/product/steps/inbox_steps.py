"""Steps of the inbox features, over the application layer (C3) and the fake world (C4); `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, vocabulary
from tests.product.steps.workflow_steps import ctx_of, journal
from tests.product.world import REPOSITORY, go


@given(parsers.parse('the worker of task 1 asks "{text}" with the options "{first}" and "{second}", recommending the first'))
def _asks(scene, text, first, second):
    options = [{"id": "by-hand", "label": first, "recommended": True}, {"id": "other-way", "label": second}]   # never an option of the engine
    ctx = ctx_of(scene)
    asking = ("ask_owner", {"question": text, "options": options})
    ctx.engine.agent.verdicts[("worker", 1)] = [asking, ("done", {})] if ctx.answered else asking     # once answered, the worker goes on
    if not ctx.answered:        # the answering role is run in the scenario's own steps, after it was told what it does
        go(ctx.engine, 1, None)


@when("the owner opens the inbox")
def _open(scene):
    scene.items = application.list_inbox(scene.ctx)


def asked(scene):
    return scene.items[0]["question"]


@then(parsers.parse('the inbox holds the question "{text}" of task 1'))
def _holds(scene, text):
    if not scene.items:
        scene.items = application.list_inbox(scene.ctx)
    # a role's question has its text in `question`; the engine's own (a round limit) has none and names its step
    assert [(item["ref"], item["question"]["text"] if item["question"] else item["step"]) for item in scene.items] == [(f"{getattr(scene.ctx, 'repository', REPOSITORY)}#1", text)]


@then(parsers.parse('its options are "{first}" and "{second}"'))
def _options(scene, first, second):
    item = scene.items[0]
    # a role's question has options with labels; the engine's own question (a round limit) has those of its ask, then the owner's actions (retry)
    labels = [option["label"] for option in item["question"]["options"]] if item["question"] else [o for o in item["options"] if o != vocabulary.RETRY]
    assert labels == [first, second]


@then(parsers.parse('"{label}" is marked as recommended'))
def _recommended(scene, label):
    assert [o["recommended"] for o in asked(scene)["options"] if o["label"] == label] == [True]


@then(parsers.parse('"{label}" is not marked as recommended'))
def _not_recommended(scene, label):
    assert [o["recommended"] for o in asked(scene)["options"] if o["label"] == label] == [False]


@when(parsers.parse('the owner chooses "{label}"'))
def _choose(scene, label):
    item = application.list_inbox(scene.ctx)[0]
    chosen = next(o["id"] for o in item["question"]["options"] if o["label"] == label)
    application.answer_choice(scene.ctx, item["qid"], chosen, None)


@then(parsers.parse('the journal of task 1 ends with the answer option "{option}"'))
def _journalled(scene, option):
    owner = [e for e in journal(scene.ctx, 1).read() if e.get("source") == "owner"]       # a step after the answer may end the journal
    assert owner[-1]["data"]["option"] == option


@then("the inbox no longer holds the question")
def _gone(scene):
    assert application.list_inbox(scene.ctx) == []
