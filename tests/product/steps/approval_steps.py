"""Approval decisions for the examples in digest.feature."""
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga.engine import run
from tests.engine.test_run_actions import gate_ctx, said_yes


@given(parsers.parse('the approval of "{write}" is set to "{approval}"'))
def _set(scene, write, approval):
    scene.approval = SimpleNamespace(write=write, approval=approval)


def context(scene, write):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    setting = f'approvals."{write}" = "{scene.approval.approval}"'
    return gate_ctx(scene.tmp, write, setting=setting)


@when(parsers.parse('the workflow comes to the step "{write}"'))
def _comes(scene, write):
    scene.ctx = context(scene, write)
    scene.held = run.held_write(scene.ctx, "write")


@then(parsers.re(r'the inbox (?P<holds>holds|does not hold) the approval of "(?P<write>[^"]+)"'))
def _holds(scene, holds, write):
    assert (scene.held is not None) == (holds == "holds")
    assert bool([entry for entry in scene.ctx.journal if entry.get("asked") == "write: approval"]) == (holds == "holds")


@when(parsers.parse('a role answers yes to the approval of "{write}"'))
def _role_yes(scene, write):
    scene.ctx = context(scene, write)
    run.held_write(scene.ctx, "write")
    said_yes(scene.ctx, source="orchestrator")      # bound as the inbox binds it: only its source keeps the write held
    scene.held = run.held_write(scene.ctx, "write")


@then("the target is not pushed")
def _not_pushed(scene):
    assert scene.held is not None
