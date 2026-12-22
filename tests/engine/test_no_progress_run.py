"""The engine's side of no progress (ADR 0011): the `{no_progress}` part of the prompt and the results a guard may name."""
from types import SimpleNamespace

from vataga.engine import run, scheme_check

FACTS = ["no commit", "no kind", "fewer than two options"]


def ctx_of(*entries):
    return SimpleNamespace(loaded=SimpleNamespace(names=lambda table: ["worker", "reviewer"]), entries=list(entries))


def test_the_prompt_tells_the_facts_of_the_previous_run():
    ctx = ctx_of({"step": "worker", "result": "no progress", "source": "worker", "data": {"facts": FACTS, "question": {}}})
    part = run.no_progress_part(ctx, "worker")
    assert "ended no progress: no commit; no kind; fewer than two options" in part
    assert "two options or more" in part


def test_the_prompt_is_empty_after_another_result_or_for_another_role():
    done = {"step": "worker", "result": "done", "source": "worker", "data": {}}
    idle = {"step": "worker", "result": "no progress", "source": "worker", "data": {"facts": FACTS}}
    assert run.no_progress_part(ctx_of(idle, done), "worker") == ""
    assert run.no_progress_part(ctx_of(idle), "reviewer") == ""
    assert run.no_progress_part(ctx_of(), "worker") == ""


class Live:
    def __init__(self, roles, writes):
        self.roles, self.writes = roles, writes

    def setting(self, key):
        return self.roles if key == "questions.no_progress_roles" else None

    def writes_code(self, role):
        return self.writes


def test_a_guard_may_name_no_progress_for_a_role_of_the_setting():
    assert "no progress" in scheme_check.engine_results(Live(["worker"], True), "worker")
    assert "no progress" not in scheme_check.engine_results(Live(["worker"], True), "fixer")
    assert "no progress" not in scheme_check.engine_results(Live([], True), "worker")
