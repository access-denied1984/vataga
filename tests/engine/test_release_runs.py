"""Releasing the runs on a provider the owner paused (C9): `releasing`, the daemon's phases, `released`, and the role chosen again."""
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import model_use, providers, run, settings
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from tests.engine.test_inbox_branches import daemon_of
from tests.engine.test_run import NUMBER, REPOSITORY, SCRIPT, TASK, build, journal, no_skills_machine
from tests.engine.test_daemon import settle

REASON = "paused by the owner"
LOADED = settings.load(None, machine_file=no_skills_machine(), shipped=shipped.DIR)


MODEL = {"now": "claude:sonnet"}        # what `choose` gives; a test moves it as the paused provider would be left


def worker_run(tmp_path, running=50):
    """A task whose worker is started on `claude:sonnet` and still runs."""
    MODEL["now"] = "claude:sonnet"
    world, agent, engine = build(tmp_path, SCRIPT, running=running, choose=lambda role, loaded, now, **_: providers.Pick(MODEL["now"]))
    while not agent.started:
        run.step(engine, TASK)
    return world, agent, engine


def started(tmp_path):
    return [e for e in journal(tmp_path).read() if e.get("started") == "worker" and e.get("handle")]


def test_release_runs_lists_refs(tmp_path):
    state = tmp_path / "state"
    on = lambda model, handle: {"started": "worker", "handle": handle, "runs": "agent", "model": model}
    Journal("a/b", "1", state).append(on("laptop:m", "h1"))
    Journal("a/b", "2", state).append(on("claude:sonnet", "h2"))
    Journal("a/b", "3", state).append(on("laptop:m", "h3"))
    Journal("a/b", "3", state).append({"step": "worker", "result": "done"})
    engine = SimpleNamespace(state=state, loaded=LOADED)
    assert run.release_runs(engine, "laptop") == ["a/b#1"]
    [entry] = [e for e in Journal("a/b", "1", state).read() if "releasing" in e]
    assert entry["releasing"] == [{"step": "worker", "token": "", "handle": "h1"}]
    assert (entry["model"], entry["reason"], entry["source"]) == ("laptop:m", REASON, "owner")
    assert run.release_runs(engine, "laptop") == []             # already releasing: not written twice
    assert "releasing" not in " ".join(map(str, Journal("a/b", "2", state).read()))


def test_running_of_pops_released(tmp_path):
    log = Journal("a/b", "1", tmp_path)
    log.append({"started": "worker", "handle": "h1", "runs": "agent", "model": "laptop:m"})
    log.append({"releasing": [{"step": "worker", "token": "", "handle": "h1"}], "model": "laptop:m", "reason": REASON, "source": "owner"})
    assert model_use.running_of(tmp_path, ["laptop"]) == {"laptop": 1}
    log.append({"released": "worker", "token": "", "handle": "h1", "model": "laptop:m", "source": "owner"})
    assert model_use.running_of(tmp_path, ["laptop"]) == {"laptop": 0}


def test_releasing_never_read_as_failed(tmp_path):
    world, agent, engine = worker_run(tmp_path, running=0)         # the agent is already finished (killed): nothing it left is read
    handle = started(tmp_path)[-1]["handle"]
    assert run.release_runs(engine, "claude") == [f"{REPOSITORY}#{NUMBER}"]
    outcome = run.step(engine, TASK)
    assert outcome.decision == Wait("worker") and outcome.result is None
    assert not [e for e in journal(tmp_path).read() if e.get("step") == "worker"]
    assert run.releasing_of(journal(tmp_path).read(), "worker", "")["handle"] == handle


def test_release_and_rechoose(tmp_path, monkeypatch):
    world, agent, engine = worker_run(tmp_path)
    found = daemon_of(tmp_path, monkeypatch, engine)
    first = started(tmp_path)[-1]
    assert run.release_runs(engine, "claude") == [f"{REPOSITORY}#{NUMBER}"]
    MODEL["now"] = "claude:opus"
    settle(found)
    for _ in range(3):
        found.watch_agents()
        settle(found)
    entries = journal(tmp_path).read()
    [given] = [e for e in entries if "released" in e]
    assert (given["released"], given["handle"], given["model"], given["source"]) == ("worker", first["handle"], "claude:sonnet", "owner")
    second = started(tmp_path)[-1]
    assert second["handle"] != first["handle"] and second["model"] == "claude:opus"
    assert not [e for e in entries if "asked" in e]
    assert not [e for e in entries if e.get("step") == "worker"]            # no result: the node's visit count is unchanged
    assert len(agent.started) == 2


def test_release_waits_for_gone_and_scrub(tmp_path, monkeypatch):
    world, agent, engine = worker_run(tmp_path)
    answers, scrubbed = ["signalled", "signalled", "gone"], []
    agent.stop = lambda handle, force=False: answers.pop(0) if len(answers) > 1 else answers[0]
    agent.scrub = lambda handle, hidden=None: bool(scrubbed)
    found = daemon_of(tmp_path, monkeypatch, engine)
    first = started(tmp_path)[-1]["handle"]
    assert run.release_runs(engine, "claude")
    for _ in range(2):                                          # the agent ignores SIGTERM
        found.release_rounds()
        settle(found)
    assert len(started(tmp_path)) == 1 and not [e for e in journal(tmp_path).read() if "released" in e]
    assert model_use.running(tmp_path / "state", "claude") == 1
    found.release_rounds()                                      # gone, but its folder is not scrubbed
    settle(found)
    assert len(started(tmp_path)) == 1 and model_use.running(tmp_path / "state", "claude") == 1
    scrubbed.append(True)
    found.tick()
    assert [e["handle"] for e in journal(tmp_path).read() if "released" in e] == [first]
    assert model_use.running(tmp_path / "state", "claude") == 0


def test_release_reports_busy_after_processing_other_journals(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import pytest
    from vataga.engine import inbox

    state = tmp_path / "state"
    first = Journal("a/b", "1", state)
    second = Journal("a/b", "2", state)
    for log in (first, second):
        log.append({"started": "worker", "handle": log.path.stem, "runs": "agent", "model": "laptop:m"})
    original = inbox.step_lock
    attempts = []

    @contextmanager
    def busy(journal, wait):
        if journal.path == first.path:
            attempts.append(1)
            if len(attempts) > 1:
                raise AssertionError("busy journal retried indefinitely")
            raise inbox.AnswerError("busy")
        with original(journal, wait):
            yield

    monkeypatch.setattr(inbox, "step_lock", busy)
    engine = SimpleNamespace(state=state, loaded=LOADED)
    with pytest.raises(inbox.AnswerError, match="a/b#1"):
        run.release_runs(engine, "laptop")
    assert len([entry for entry in second.read() if "releasing" in entry]) == 1
    monkeypatch.setattr(inbox, "step_lock", original)
    assert run.release_runs(engine, "laptop") == ["a/b#1"]
    assert len([entry for entry in second.read() if "releasing" in entry]) == 1


def test_release_legacy_agent(tmp_path):
    state = tmp_path / "state"
    log = Journal("a/b", "1", state)
    log.append({"started": "worker", "handle": "h1", "model": "laptop:m"})
    assert run.release_runs(SimpleNamespace(state=state, loaded=LOADED), "laptop") == ["a/b#1"]
    assert any("releasing" in entry for entry in log.read())



def test_release_multiple_handles_same_step_waits_for_all(tmp_path, monkeypatch):
    world, agent, engine = worker_run(tmp_path)
    log = journal(tmp_path)
    first = started(tmp_path)[-1]
    second = {**first, "handle": "other-handle"}
    log.append(second)
    gone = {first["handle"]}
    agent.stop = lambda handle, force=False: "gone" if handle in gone else "signalled"
    agent.scrub = lambda handle, hidden=None: True
    daemon = daemon_of(tmp_path, monkeypatch, engine)
    assert run.release_runs(engine, "claude")
    [release] = [e for e in log.read() if "releasing" in e]
    assert {item["handle"] for item in release["releasing"]} == {first["handle"], second["handle"]}
    settle(daemon)
    daemon.release_rounds()
    assert [e["handle"] for e in log.read() if "released" in e] == [first["handle"]]
    assert run.releasing_of(log.read(), "worker", "")["handle"] == second["handle"]
    assert run.step(engine, TASK).decision == Wait("worker")
    gone.add(second["handle"])
    daemon.tick()
    assert {e["handle"] for e in log.read() if "released" in e} == {first["handle"], second["handle"]}
