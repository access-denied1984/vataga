"""Steps of the review-status feature: the status the tracker shows for a task whose pull request is open, over the fake world."""
from pytest_bdd import given, parsers, then

from tests.product.steps import stopped_steps
from tests.product.steps.workflow_steps import ctx_of


@given("the tracker of the repository has a status for review")
def has_review(scene):
    ctx_of(scene).world.review_status = True


@given("the tracker of the repository has no status for review")
def has_no_review(scene):
    ctx_of(scene).world.review_status = False


@given("the pull request of task 1 was merged and the owner stopped it")
def merged_and_stopped(scene):
    stopped_steps.has_pr(scene)
    host = scene.ctx.engine.host
    host.merge(scene.ctx.world.prs[scene.old].number, scene.ctx.world.prs[scene.old].head)


@then(parsers.parse("the tracker shows task 1 with the status {name}"))
def shows(scene, name):
    shown = {"for review": "review", "taken": "taken"}[name]
    assert scene.ctx.world.labels[1] == shown


@then("the engine never asked the tracker for a status it has not got")
def never_asked(scene):
    assert "review" not in scene.ctx.world.status_asks
