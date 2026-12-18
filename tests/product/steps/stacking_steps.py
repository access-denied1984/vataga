"""Steps of the stacking feature's split examples, over the application layer (C3) and the fake world (C4). `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, inbox
from tests.product.steps.workflow_steps import REFERENCE, journal, serve


def world_of(scene):
    """The fake world of the scene; the first step that needs one serves it."""
    if scene.ctx is None:
        scene.ctx = serve(scene.tmp)
    return scene.ctx.world


@given(parsers.parse("task {number:d} is open in epic {epic:d}"))
def _open_in_epic(scene, number, epic):
    world = world_of(scene)
    world.states[number] = "open"
    world.members.setdefault(epic, []).append(number)


@given(parsers.parse("task {number:d} is open outside epic 9"))
def _open_outside(scene, number):
    world_of(scene).states[number] = "open"


@given(parsers.parse("task {number:d} is open in epic {epic:d} and is blocked by task {blocker:d}"))
def _open_in_epic_blocked(scene, number, epic, blocker):
    _open_in_epic(scene, number, epic)
    scene.ctx.world.blockers[number] = [blocker]


@given(parsers.parse("the splitter of task 1 in epic 9 gives two parts, the first after task {number:d}"))
def _splitter_gives(scene, number):
    world_of(scene)
    parts = [{"title": "First", "body": "Do the first.", "result": "The first works.", "after": [number]},
             {"title": "Second", "body": "Do the second.", "result": "The second works.", "needs": [0]}]
    scene.ctx.engine.agent.verdicts[("worker", 1)] = ("split", {"summary": "It holds two mechanisms."})
    scene.ctx.engine.agent.verdicts[("splitter", 1)] = ("split", {"tasks": parts})


@when("the engine splits task 1")
def _split(scene):
    scene.ctx.daemon.poll()
    for _ in range(40):
        if not application.step_task(scene.ctx, REFERENCE)["entries"]:
            qid = inbox.qid_of(REFERENCE, journal(scene.ctx).read())
            if not qid or scene.ctx.world.created:
                break
            application.answer_option(scene.ctx, qid, "yes", None)      # the owner confirms the parts
            continue
        if scene.ctx.world.created or sum(1 for e in journal(scene.ctx).read() if e.get("step") == "splitter" and "result" in e) >= 2:
            break


@then(parsers.parse("the first part is blocked by task {number:d} in the tracker"))
def _blocked(scene, number):
    assert scene.ctx.world.created, "the task was not split"
    assert number in scene.ctx.world.blockers[100]


@then(parsers.parse("the splitter is run again with the problem that task {number:d} {problem}"))
def _again(scene, number, problem):
    problem = {"is not an open task it was shown": "is not an open task you were shown"}.get(problem, problem)
    results = [e for e in journal(scene.ctx).read() if e.get("step") == "splitter" and "result" in e]
    assert not scene.ctx.world.created and len(results) >= 2
    assert results[0]["result"] == "invalid result"
    assert f"part 0: #{number} {problem}" in results[0]["data"]["problems"]
