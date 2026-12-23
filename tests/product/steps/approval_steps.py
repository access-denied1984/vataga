"""Steps of the approvals in `product/inbox/digest.feature`: `reply in threads` of the shipped `pr comments` over its fake code host, `push target`
of `task local` (the nodes a repository adds to publish) over real git, the one thing that shows the target was not pushed. `scene` comes from conftest."""
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga.engine import inbox
from vataga.engine.decisions import End
from tests.engine import test_local_merge as local_merge, test_pr_comments as pr_comments
from tests.engine.test_git_adapter import world as git_world  # noqa: F401  (fixture)

ASKS = {"push target": "owner yes on push target", "reply in threads": "owner yes on reply"}


def approvals(write, approval):
    return f'[repositories.demo.approvals]\n"{write}" = "{approval}"\n'


@given(parsers.parse('the approval of "{write}" is set to "{approval}"'))
def _set(scene, write, approval):
    scene.approval = SimpleNamespace(write=write, approval=approval)


def to_the_merged_target(scene, request, monkeypatch):
    """`task local` up to the merge into the local target, the owner's yes to the merge given."""
    real = request.getfixturevalue("git_world")
    text = local_merge.PUSHING + approvals("push target", scene.approval.approval)
    _repo, _git, _outside, engine = local_merge.local(scene.tmp, monkeypatch, real, text=text)
    local_merge.to_the_yes(scene.tmp, engine)
    local_merge.yes(scene.tmp, engine)
    assert local_merge.base.label(local_merge.lstep(engine)) == ("merge locally", "ok")
    scene.engine, scene.remote = engine, lambda: local_merge.remote_master(real)
    scene.before = scene.remote()


@when(parsers.parse('the workflow comes to the step "{write}"'))
def _comes(scene, write, request, monkeypatch):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    if write == "push target":
        to_the_merged_target(scene, request, monkeypatch)
        for _ in range(3):
            local_merge.lstep(scene.engine)
        scene.written = scene.remote() != scene.before
        scene.asked = inbox.find(scene.engine, local_merge.refs_of(scene.engine, "7"))
        return
    flow = pr_comments.Flow(scene.tmp, approvals(write, scene.approval.approval))
    flow.script = {"fixer": [("done", pr_comments.answers())], "reviewer": [("go", {})]}
    flow.say("t1")
    flow.drive()
    flow.answer("yes")                  # the push, which waits whatever the reply does
    outcome = flow.drive()
    scene.written = bool(flow.posted)
    scene.asked = None if isinstance(outcome.decision, End) else inbox.find(flow.engine, flow.ref)


@then(parsers.re(r'the inbox (?P<holds>holds|does not hold) the approval of "(?P<write>[^"]+)"'))
def _holds(scene, holds, write):
    waits = holds == "holds"
    assert (scene.asked.step if scene.asked else None) == (ASKS[write] if waits else None)
    assert scene.written is not waits


@when(parsers.parse('a role answers yes to the approval of "{write}"'))
def _role_yes(scene, write, request, monkeypatch):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    to_the_merged_target(scene, request, monkeypatch)
    local_merge.lstep(scene.engine)
    asked = next(e for e in reversed(local_merge.entries(scene.tmp)) if e.get("asked") == ASKS[write])
    local_merge.base.journal(scene.tmp).append({"step": ASKS[write], "result": "yes", "source": "orchestrator", "head": asked["head"],
                                                "commit": asked["commit"], "payload": asked.get("payload")})
    for _ in range(3):
        local_merge.lstep(scene.engine)


@then("the target is not pushed")
def _not_pushed(scene):
    assert scene.remote() == scene.before
