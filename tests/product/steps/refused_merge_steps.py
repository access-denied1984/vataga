"""Steps of the example of `product/task-workflow/step-failed.feature` about a merge the code host refuses: the fake world, whose merge answers with a
refusal. The task is taken to the owner's yes on merge first, which no role gives: the merge follows it."""
from pytest_bdd import given, then

from vataga.engine import application, inbox, run
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal, step_until_it_waits


@given("the code host refuses the merge of task 1")
def _refuses_merge(scene, monkeypatch):
    ctx = ctx_of(scene)
    monkeypatch.setattr(run, "merge_one", lambda ctx, step: run.Done("refused", {"reason": "the branch is protected"}, head=ctx.facts.head))
    step_until_it_waits(scene)
    application.answer_option(ctx, inbox.qid_of(REFERENCE, journal(ctx).read()), "yes", None)


@then("the orchestrator was asked about the refused merge")
def _asked_about_it(scene):
    asked = [entry for entry in journal(scene.ctx).read() if entry.get("started") == "orchestrator" and "handle" in entry]
    assert [entry.get("answers") for entry in asked] == ["merge: refused"]
