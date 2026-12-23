"""A lost run (ADR 0004, decision 4): what `result()` says of it, how the recovers stop what is left, and how the daemon counts it."""
import json
import time
from types import SimpleNamespace

import pytest

from vataga.engine import processes, run
from vataga.engine.agent import FINISHED
from vataga.engine.adapter_agent import AdapterAgent
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.daemon import failures, just_again, again_in_a_row

RESULT = {"verdict": "done", "data": {}}


def home_of(state, handle, exit=None, watcher=False, record="agent.json", folder="/x"):
    """The folder of an ended run: its leader's pid is none of a live process."""
    home = state / handle
    home.mkdir(parents=True)
    info = {"pid": 2 ** 22 + 1, "started": 1, "folder": str(folder), "run_token": handle, "created": 0, "adapter": "claude"}
    (home / record).write_text(json.dumps(info))
    for name in ("out.jsonl", "err.txt"):
        (home / name).write_text("")
    if exit is not None:
        (home / "exit").write_text(exit)
    if watcher:
        (home / "stopped_by").write_text("watcher")
    return home


@pytest.mark.parametrize("exit, outcome, verdict", [
    (None, False, "lost"), ("137", False, "lost"), ("143", False, "lost"), ("1", False, "failed"), ("0", False, "failed"),
    ("137", True, "done"), (None, True, "done"),
])
def test_the_result_of_an_adapter_agent(tmp_path, exit, outcome, verdict):
    agent = AdapterAgent.__new__(AdapterAgent)
    agent.state, agent.clock = tmp_path, time.time
    home = home_of(tmp_path, "h", exit)
    if outcome:
        (home / "outcome.json").write_text(json.dumps(RESULT))
    assert agent.result("h")["verdict"] == verdict
    assert agent.lost("h") == ("process gone" if verdict == "lost" else None)


@pytest.mark.parametrize("newer, lost", [
    ({}, "process gone"),
    ({"format": processes.FORMAT + 1}, None),
    ({"format": processes.FORMAT + 1, "started": None}, None),       # a record of a shape this release does not know
])
def test_the_leftover_of_a_capture_run(tmp_path, newer, lost):
    agent = AdapterAgent.__new__(AdapterAgent)
    agent.state = tmp_path
    record = home_of(tmp_path, "h") / "agent.json"
    info = {**json.loads(record.read_text()), "capture": True, **newer}
    record.write_text(json.dumps({key: value for key, value in info.items() if value is not None}))
    assert agent.leftover("h") == lost


@pytest.mark.parametrize("exit, watcher, timeout, lost", [
    (None, False, False, "process gone"), (None, True, False, "daemon gone"), (None, False, True, None), ("137", False, False, None),
])
def test_the_result_of_a_command_run(tmp_path, exit, watcher, timeout, lost):
    runner = CommandCheck(state=tmp_path)
    home = home_of(tmp_path, "h", exit, watcher, record="run.json")
    if timeout:
        (home / "timeout").touch()
    assert runner.result("h").get("lost") == lost


def lost(step="worker", **more):
    return {"aborted": step, "lost": "process gone", **more}


def test_lost_runs_are_no_failures():
    failed = {"step": "worker", "result": "failed"}
    assert failures([failed, lost(), failed, lost()], "worker") == 2


@pytest.mark.parametrize("between, found", [
    ([], 2),
    ([{"step": "reviewer", "result": "go"}], 2),
    ([{"error": "worker"}], 2),                                     # a raise is no result of the step
    ([{"step": "worker", "result": "failed"}], 1),
    ([{"aborted": "worker", "reason": "refused"}], 2),              # nor is a refusal (ADR 0021)
    ([{"step": "worker", "result": "retry", "source": "owner"}], 1),
])
def test_the_row_of_lost_runs(between, found):
    assert again_in_a_row([lost(), *between, lost()], "worker") == found


def test_just_again_is_of_the_last_thing_of_the_step():
    assert just_again([lost(), {"started": "worker"}], "worker")
    assert not just_again([lost(), {"error": "worker"}], "worker")


def passes(states):
    """`lost_run` once per state the stop answers, over a journal that keeps the waits; what each pass gave and whether it forced."""
    entries, found, forced = [], [], []
    for state in states:
        def stop(handle, force, state=state):
            forced.append(force)
            return state
        try:
            outcome = run.lost_run(SimpleNamespace(entries=entries), "worker", "h", "process gone", stop)
        except processes.LeftoverUnknown:
            found.append("unknown")
            continue
        if isinstance(outcome, run.Pending):
            entries.append({"waiting": "worker", **outcome.wait})
            found.append("wait")
        else:
            assert (outcome.lost, outcome.handle) == ("process gone", "h")
            found.append("lost")
    return found, forced


def test_what_is_left_is_signalled_then_killed_then_given_up():
    assert passes(["signalled", "gone"]) == (["wait", "lost"], [False, True])
    assert passes(["signalled"] * 4) == (["wait", "wait", "unknown", "unknown"], [False, True, True, True])
    assert passes(["unknown"]) == (["unknown"], [False])


def test_what_is_left_of_a_lost_answering_run_is_stopped_though_the_owner_answered_first(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "owner_answered", lambda *args: True)
    states, forced = ["signalled", "gone"], []

    def stop(handle, force):
        forced.append(force)
        return states.pop(0)

    agent = SimpleNamespace(poll=lambda handle: FINISHED, lost=lambda handle: "process gone", stop=stop)
    engine = SimpleNamespace(agent=agent, command=SimpleNamespace(state=tmp_path))      # no run of a newer format
    ctx = SimpleNamespace(agent=agent, engine=engine, entries=[], flow=SimpleNamespace(role_of_node=lambda step: "orchestrator"))
    started = [{"started": "answer", "handle": "h", "answers": "q"}]
    first = run.role_recover(ctx, "answer", started)
    assert isinstance(first, run.Pending) and forced == [False]
    ctx.entries = [{"waiting": "answer", **first.wait}]
    second = run.role_recover(ctx, "answer", started)
    assert second == run.Aborted("stale: the owner answered the question first") and forced == [False, True]


def refused(kind="limit", step="worker", **more):
    return {"aborted": step, "cause": kind, "reason": f"{kind} refused", **more}


def test_runs_ended_for_any_cause_outside_the_model_are_no_failures():
    failed = {"step": "worker", "result": "failed"}
    assert failures([failed, refused("limit"), refused("too large"), lost(), failed], "worker") == 2


def test_the_row_counts_the_causes_of_the_run_and_skips_a_service_and_a_refused_resume():
    row = [lost(), refused("too large"), refused("client", stage="resume"), refused("no result"), refused("limit"), refused("unavailable"), refused("auth")]
    assert again_in_a_row(row, "worker") == 3
    assert again_in_a_row([*row, {"aborted": "worker", "reason": "refused"}], "worker") == 3
    assert again_in_a_row([*row, {"step": "worker", "result": "failed"}, lost()], "worker") == 1


def test_just_again_is_true_after_a_refusal_of_any_cause():
    assert just_again([refused("limit")], "worker")
    assert not just_again([refused("limit"), {"step": "worker", "result": "failed"}], "worker")


@pytest.mark.parametrize("held", ["nous:solar", "nous"])
def test_a_too_large_hold_on_a_model_or_on_its_provider_closes_the_model_for_the_step(held, tmp_path):
    from tests.engine.test_holds import load
    ctx = SimpleNamespace(loaded=load(tmp_path), token="", entries=[refused("too large", held=held)])
    found = run.step_holds(ctx, "worker")
    assert run.step_refusal(found, "nous:solar") == "too large"
    assert run.step_refusal(found, "other:solar") is None
