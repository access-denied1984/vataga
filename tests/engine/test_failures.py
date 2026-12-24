"""The facts about a step that failed: counted from the journal by `vataga.dispatch.application.failures`."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from vataga.dispatch.application import failures
from vataga.engine import daemon, pin, run
from vataga.engine.scheme_flow import SchemeFlow
from vataga.engine.fact_registry import FACTS
from vataga.engine.replay import Replay
from vataga.engine.scheme import parse

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)


def retries(node):
    return node in ("setup", "push")


def error(step="push", **more):
    return {"error": step, "reason": "boom", "source": "daemon", **more}


def aborted(step="push", cause=None, **more):
    return {"aborted": step, "reason": "no", "source": "engine", **({"cause": cause} if cause else {}), **more}


def result(step="push", found="ok", **more):
    return {"step": step, "result": found, "source": "engine", **more}


def fact(name, entries, *args, commit="c1"):
    replay = SimpleNamespace(entries=entries, scheme=SimpleNamespace(nodes={n: SimpleNamespace(tags=("retries",) if retries(n) else ()) for n in ("setup", "push", "open PR", "worker")}))
    facts = SimpleNamespace(now=NOW.isoformat(), engine_commit=commit)
    found = FACTS[name]
    return found.read(replay, *args, facts=facts) if found.with_facts else found.read(replay, *args)


def count(entries):
    return fact("failures_in_row", entries), fact("aborts_in_row", entries), fact("failure_cause", entries)


@pytest.mark.parametrize("entries, expected", [
    ([], (0, 0, "")),
    ([error(), error()], (2, 0, "error")),
    ([aborted(), aborted()], (2, 0, "refused")),
    ([result(found="failed"), result(found="failed")], (2, 0, "refused")),
    ([result("open PR", "failed")], (0, 0, "")),                                      # no `retries` tag: a result like any other
    ([aborted("worker", "lost"), aborted("worker", "lost")], (0, 2, "lost")),
    ([aborted("worker", "no result"), aborted("worker", "too large")], (2, 0, "too large")),
    ([error(), aborted("worker", "lost")], (0, 1, "lost")),                          # the step that failed last
    ([error(), error("open PR"), error()], (2, 0, "error")),
    ([error(), result("merge base"), error()], (2, 0, "error")),                     # another step's result does not end it
    ([error(), result(), error()], (1, 0, "error")),
    ([error(), {"step": "push: gave up", "answer": "retry", "result": "retry", "source": "owner"}, error()], (1, 0, "error")),
    ([error(), result("merge base")], (0, 0, "")),                                   # something came after the failure
    ([error(), {"action": "retry", "source": "owner"}], (0, 0, "")),
    ([error(), {"step": "orchestrator", "result": "answered", "source": "orchestrator"}], (0, 0, "")),
    ([error("facts"), error("facts")], (2, 0, "error")),
    ([error("facts"), {"read": "facts"}, error("facts")], (1, 0, "error")),
    ([error("facts"), {"read": "facts"}], (0, 0, "")),
])
def test_the_failures_of_the_step_that_failed_last(entries, expected):
    assert count(entries) == expected


@pytest.mark.parametrize("neutral", [
    {"started": "push", "handle": "h", "source": "engine"}, {"waiting": "push", "source": "engine"}, {"note": "n", "source": "engine"},
    {"notice": "n", "source": "engine"}, {"repair": "push", "source": "engine"}, {"branch": "b", "run": "released", "source": "engine"},
    {"asked": "push: gave up", "source": "daemon"}, {"ended": "done", "source": "daemon"}, error(transient=True),
    aborted(cause="limit"), aborted(cause="unavailable"), aborted(cause="auth"), aborted(conflict=True), aborted(spends=False),
    aborted(cause="client", stage="resume"),
], ids=lambda entry: " ".join(f"{k}={v}" for k, v in entry.items() if k not in ("source", "reason")))
def test_an_entry_that_counts_no_end_and_no_failure(neutral):
    assert count([error(), neutral, error()]) == (2, 0, "error")
    assert count([error(), neutral]) == (1, 0, "error")
    assert count([neutral]) == (0, 0, "")


def test_the_age_and_the_commit_of_the_last_failure():
    entries = [error(engine="c0", at="2026-12-23T10:00:00+00:00"), error(engine="c1", at="2026-12-23T11:58:00+00:00")]
    assert (fact("failure_age", entries), fact("failed_on", entries)) == (120, "c1")
    assert (fact("failure_age", []), fact("failed_on", [])) == (0, "")
    assert fact("failed_on", [error()]) == ""


def test_the_forbidden_words_of_a_node_since_its_last_other_result():
    words = result("worker", "forbidden word")
    assert fact("words_in_row", [words, result("reviewer", "go"), words], "worker") == 2
    assert fact("words_in_row", [words, result("worker", "done"), words], "worker") == 1
    assert fact("words_in_row", [words], "reviewer") == 0


def test_the_daemon_counts_with_the_same_function():
    refused = [aborted(), error(), result("merge base"), aborted()]
    assert daemon.failures(refused, "push") == failures.in_row(refused, "push", failures.FAILED_CAUSES) == 3
    assert daemon.failures([aborted(), aborted(conflict=True), error(transient=True)], "push") == 1
    lost = [aborted(cause="lost"), aborted(), aborted(cause="limit"), aborted(cause="lost")]
    assert daemon.again_in_a_row(lost, "push") == 2


@pytest.mark.parametrize("registry, expected", [(4, 2), (5, 0)])
def test_a_round_under_an_older_pin_still_counts_a_conflict_towards_gave_up(registry, expected):
    """Such a round keeps `gave up`, and its conditions ask a conflict again only after it."""
    pin = {"scheme": {"registry": registry, "name": "epic", "digest": "d", "body": {}}}
    entries = [pin, aborted("merge base", conflict=True), aborted("merge base", conflict=True)]
    assert daemon.failures(entries, "merge base") == expected


def test_three_conflicts_in_a_row_count_no_failure_under_the_current_pin():
    pinned = {"scheme": {"registry": pin.REGISTRY, "name": "epic", "digest": "d", "body": {}}}
    conflicts = [aborted("merge base", conflict=True) for _ in range(3)]
    assert daemon.failures([pinned, *conflicts], "merge base") == 0
    assert count([pinned, *conflicts]) == (0, 0, "")


@pytest.mark.parametrize("after, expected", [([], True), ([result("base conflict", "retry")], False),
                                             ([result("base conflict", "retry"), aborted("merge base", conflict=True)], True)])
def test_a_node_is_aborted_until_a_result_follows(after, expected):
    scheme = SimpleNamespace(nodes={"merge base": SimpleNamespace(kind="action", on_limit="", resets=()),
                                    "base conflict": SimpleNamespace(kind="ask", on_limit="", resets=())}, interrupts=())
    replayed = Replay(scheme, [aborted("merge base", conflict=True), *after], None)
    assert FACTS["aborted"].read(replayed, "merge base") is expected


@pytest.mark.parametrize("pinned, now", [(["retries"], []), ([], ["retries"])], ids=["tagged in the pin", "tagged since the pin"])
def test_the_retries_tag_is_read_from_the_pin_of_the_round(monkeypatch, pinned, now):
    """The daemon and the core count a `failed` result by the scheme the facts of the conditions read."""
    def scheme(tags):
        nodes = {"push": {"kind": "ask", "options": ["yes"], "tags": tags}, "done": {"kind": "end", "reason": "done"}}
        return parse("task", {"start": "push", "nodes": nodes, "edges": {"go": {"from": "push", "to": "done"}}, "interrupts": {}})
    monkeypatch.setattr(run, "workflow_of", lambda engine, ref: SchemeFlow(scheme(now), None, False))
    engine, ref = SimpleNamespace(workflow=None), SimpleNamespace(workflow="task")
    assert run.retries_of(engine, ref, [{"scheme": pin.pin_record(scheme(pinned))}])("push") is bool(pinned)
    assert run.retries_of(engine, ref, [])("push") is bool(now)
