"""A check's prompt shows the refusal of the role's last result only while that result is the last thing that happened on its token (#1438)."""
from types import SimpleNamespace

import pytest

from vataga.engine import answer_check, question_check

LOADED = SimpleNamespace(names=lambda table: ["worker", "orchestrator"])
CHECKS = {"worker": (question_check, "invalid question"), "orchestrator": (answer_check, "invalid answer")}


def refused(role, **more):
    return {"step": role, "role": role, "result": CHECKS[role][1], "source": "role" if role == "worker" else role,
            "data": {"problems": ["bad form"]}, **({"answers": "worker"} if role == "orchestrator" else {}), **more}


def shown(role, round_, token="", asker="worker"):
    ctx = SimpleNamespace(loaded=LOADED, entries=round_, round=round_, token=token)
    return "bad form" in CHECKS[role][0].prompt(ctx, {"role": role, "asker": asker}, None, None)


@pytest.mark.parametrize("role", CHECKS)
def test_a_role_run_again_at_once_is_shown_its_problems(role):
    assert shown(role, [refused(role), {"started": role, "source": "engine"}])


@pytest.mark.parametrize("role", CHECKS)
@pytest.mark.parametrize("between", [
    {"step": "worker", "result": "retry", "action": "retry", "source": "owner"},
    {"step": "checks", "result": "passed", "source": "engine"}])
def test_the_refusal_is_not_shown_after_the_owner_or_another_step(role, between):
    assert not shown(role, [refused(role), between])


@pytest.mark.parametrize("role", CHECKS)
@pytest.mark.parametrize("between", [
    {"step": "checks", "result": "passed", "source": "engine", "token": "other"},      # another branch
    {"step": "daemon", "result": "released", "source": "daemon", "token": "a"},       # a notice, no step
    {"runtime": "start", "result": "ready", "source": "engine"}])                     # a model server's start
def test_what_is_no_step_of_the_token_keeps_the_refusal(role, between):
    assert shown(role, [refused(role, token="a"), between], token="a")


@pytest.mark.parametrize("role", CHECKS)
def test_an_owners_retry_of_a_branch_hides_the_refusal(role):
    retry = {"step": "worker", "result": "retry", "source": "owner", "of": "a"}
    assert not shown(role, [refused(role, token="a"), retry], token="a")


def test_the_refusal_of_an_answer_to_another_asker_is_not_shown():
    assert not shown("orchestrator", [refused("orchestrator")], asker="reviewer")
