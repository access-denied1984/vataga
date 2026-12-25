"""A role step that fails or ends before its start is journalled: the failure is still counted against its node, and a
result recorded then still says its `role`, `via` and `answers`."""
from types import SimpleNamespace
import pytest

from vataga.engine import daemon, inbox, run
from vataga.engine.decisions import Wait
from vataga.engine.entries import keeps_question
from tests.engine.test_daemon import machine  # noqa: F401  (the fixture)
from tests.engine.test_scheme_roles import answering, of
from tests.engine.test_scheme_run import REF, journal, probe


def broken(name):
    """`run.<name>` failing while the worker is prepared; the actions before it use the real one."""
    real = getattr(run, name)

    def function(ctx, *args):
        if ctx.do == "worker":
            raise OSError("the worktree cannot be made")
        return real(ctx, *args)
    return function


def raised(engine):
    with pytest.raises(OSError) as found:
        for _ in range(10):
            run.step(engine, REF)
    return found.value


def failed(machine, engine, error):
    """The core's duty for a step that raised."""
    found = machine.core()
    engine.commit = found.core.started_at or ""      # as the core sets it on an engine it builds: the failures carry this commit
    found.core.state = engine.state      # one state folder, as on a machine
    found.core.failed(SimpleNamespace(ref=REF, engine=engine, lease=SimpleNamespace(reference=REF.text())), error, machine.time)


@pytest.mark.parametrize("preparation", ["workspace", "snapshot_of"])
def test_a_role_whose_preparation_keeps_raising_is_counted_and_waits_for_repair(machine, tmp_path, monkeypatch, preparation):
    machine.set("[daemon]\nfailures = 3\n")
    (tmp_path / "probe").mkdir()
    world, agent, engine = probe(tmp_path / "probe")
    monkeypatch.setattr(run, preparation, broken(preparation))
    for _ in range(3):
        failed(machine, engine, raised(engine))
    assert run.step(engine, REF).decision == Wait("wait for repair")     # the scheme's interrupt reads the count
    assert inbox.open_ask(journal(engine)) is None                      # so the core asks no `gave up`
    assert [e["error"] for e in journal(engine) if "error" in e] == ["worker"] * 3
    assert not of(engine, "worker")[0] and not agent.started


def test_the_failure_is_not_blamed_on_another_nodes_unfinished_start(machine, tmp_path, monkeypatch):
    world, agent, engine = probe(tmp_path)
    monkeypatch.setattr(run, "workspace", broken("workspace"))
    error = raised(engine)
    run.Journal(engine.repository, REF.name(), engine.state).append({"started": "reviewer", "token": "other", "source": "engine"})
    failed(machine, engine, error)
    assert [(e["error"], e.get("token")) for e in journal(engine) if "error" in e] == [("worker", None)]


def unprepared(role_name):
    real = run.live_check_env

    def env(ctx, role):
        if role == role_name:
            raise run.LiveCheckError("the env file cannot be read")
        return real(ctx, role)
    return env


def test_a_result_before_launch_keeps_the_via_of_an_excursion(tmp_path, monkeypatch):
    world, agent, engine = probe(tmp_path)
    world.merge_conflict = True
    monkeypatch.setattr(run, "live_check_env", unprepared("worker"))
    for _ in range(10):
        run.step(engine, REF)
        if of(engine, "worker")[1]:
            break
    started, results = of(engine, "worker")
    assert not started
    assert [(e["result"], e["role"], e["via"]) for e in results][:1] == [("failed", "worker", "conflict")]


def test_a_result_before_launch_of_an_answering_run_keeps_the_question_open(tmp_path, monkeypatch):
    world, agent, engine = answering(tmp_path, [("answer", {"text": "use staging"})])
    monkeypatch.setattr(run, "live_check_env", unprepared("orchestrator"))
    for _ in range(10):
        run.step(engine, REF)
        if of(engine, "worker: answers")[1]:
            break
    results = of(engine, "worker: answers")[1]
    assert [(e["result"], e["role"], e["answers"]) for e in results][:1] == [("failed", "orchestrator", "worker")]
    assert keeps_question(results[0])
