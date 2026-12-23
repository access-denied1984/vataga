"""`run.resumes`: whether the run about to start goes on in the session of the interrupted one (ADR 0009, decision 8)."""
from types import SimpleNamespace

from vataga.engine import run
from tests.product.world import LOADED


def ctx(entries, model="claude:sonnet", token=""):
    return SimpleNamespace(entries=entries, model=model, loaded=LOADED, token=token)


def started(handle="h1", model="claude:sonnet"):
    return {"started": "worker", "handle": handle, "model": model}


def aborted(cause, session="s1", handle="h1", **more):
    return {"aborted": "worker", "cause": cause, "handle": handle, "reason": f"{cause} refused", **({"session": session} if session else {}), **more}


def test_a_limit_goes_on_in_its_session_with_the_continue_prompt():
    found = run.resumes(ctx([started(), aborted("limit")]), "worker")
    assert found == ("s1", "Your last turn was cut off (limit: limit refused). Go on from where you were; the task and its rules are as before.")


def test_a_lost_run_goes_on_too():
    assert run.resumes(ctx([started(), aborted("lost")]), "worker")[0] == "s1"


def test_a_kind_without_resume_starts_afresh():
    assert run.resumes(ctx([started(), aborted("too large")]), "worker") is None


def test_only_the_last_refusal_counts():
    assert run.resumes(ctx([started(), aborted("limit"), started("h2"), aborted("too large", handle="h2")]), "worker") is None


def test_a_refused_resume_starts_afresh():
    assert run.resumes(ctx([started(), aborted("limit", stage="resume")]), "worker") is None


def test_no_session_known_starts_afresh():
    assert run.resumes(ctx([started(), aborted("limit", session=None)]), "worker") is None


def test_another_adapter_starts_afresh():
    assert run.resumes(ctx([started(model="codex:gpt"), aborted("limit")], model="claude:sonnet"), "worker") is None


def test_a_result_ends_the_interruption():
    assert run.resumes(ctx([started(), aborted("limit"), {"step": "worker", "result": "done"}]), "worker") is None


def test_the_entries_of_another_branch_do_not_count():
    assert run.resumes(ctx([started(), {**aborted("limit"), "token": "t"}], token=""), "worker") is None


def test_a_resumed_lost_run_is_told_of_the_work_the_engine_kept():
    kept = {"kept": "worker", "handle": "h1", "commit": "0123abc", "paths": 1}
    other = {"kept": "worker", "handle": "h0", "commit": "fedcba9", "paths": 1}
    _, prompt = run.resumes(ctx([other, started(), kept, aborted("lost")]), "worker")
    assert "Kept by the engine since:" in prompt and "0123abc" in prompt and "fedcba9" not in prompt
