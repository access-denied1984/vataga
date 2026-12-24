"""The machine's duties as the core's timed jobs."""
from concurrent.futures import Future
from datetime import datetime, timezone
from types import SimpleNamespace

from vataga.dispatch.adapters import jobs, serve
from vataga.engine import daemon, problems, run, runtimes, stands
from vataga.engine.journal import Journal
from tests.dispatch.test_door import machine

LOCAL = '[providers.box]\nkind = "local"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n'


class Now:
    """A pool that runs what it is given at once."""

    def submit(self, work, *args):
        future = Future()
        try:
            future.set_result(work(*args))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_):
        pass


def a_core(tmp_path, monkeypatch, *, alone=True, agent=None):
    file = machine(tmp_path, core_b='core = "pull"\n' if alone else "")
    engine = tmp_path / "engine.toml"
    engine.write_text(engine.read_text() + LOCAL)
    said = []
    agent = agent or SimpleNamespace(pending_scrubs=lambda: [], poll=lambda handle: "finished", scrub=lambda handle, hidden: True)
    core = serve.Core(file, state=tmp_path / "state", pool=Now(), log=said.append, checkout=SimpleNamespace(head=lambda: None),
                      connect=lambda loaded, repository: SimpleNamespace(loaded=loaded, repository=repository, agent=agent, command=None))
    core.said = said
    done = []
    monkeypatch.setattr(stands, "tend", lambda *args, **kw: done.append("stands"))
    monkeypatch.setattr(runtimes, "tend_all", lambda *args, **kw: done.append("models"))
    monkeypatch.setattr(runtimes, "stop_idle_all", lambda *args, **kw: done.append("stop models"))
    monkeypatch.setattr(run, "settle_legacy", lambda engine: done.append(f"legacy {engine.repository}"))
    return core, done


def turn(core, now):
    """The jobs of one turn of the core, at `now`; a job that ended is taken at the next one."""
    core.run_jobs(now)


def test_the_machine_is_tended_on_its_intervals_while_the_core_serves_alone(tmp_path, monkeypatch):
    core, done = a_core(tmp_path, monkeypatch)
    jobs.tend_machine(core, 0)
    assert done == ["stands", "models"]
    core.jobs.clear()
    jobs.tend_machine(core, core.value("core.watch_interval"))
    assert done == ["stands", "models", "stands"]          # the models once per `daemon.poll_interval`, as the daemon's poll did
    core.jobs.clear()
    jobs.tend_machine(core, core.value("daemon.poll_interval"))
    assert done[3:] == ["stands", "models"]


def test_the_stands_and_models_are_the_daemons_while_a_repository_is_left_to_it(tmp_path, monkeypatch):
    core, done = a_core(tmp_path, monkeypatch, alone=False)
    jobs.tend_machine(core, 0)
    jobs.stop_models(core)
    assert done == []


def test_the_runs_without_isolation_of_each_pulled_repository_are_swept(tmp_path, monkeypatch):
    core, done = a_core(tmp_path, monkeypatch, alone=False)
    turn(core, 0)
    turn(core, daemon.LEGACY_EVERY - 1)
    assert [entry for entry in done if entry.startswith("legacy")] == ["legacy a"]
    turn(core, daemon.LEGACY_EVERY)
    assert [entry for entry in done if entry.startswith("legacy")] == ["legacy a", "legacy a"]


def scrubbing(scrubbed, running=()):
    return SimpleNamespace(pending_scrubs=lambda: ["waited", "live", "left"], poll=lambda handle: "running" if handle in running else "finished",
                           scrub=lambda handle, hidden: scrubbed.append(handle) or True)


def test_the_leftovers_are_scrubbed_once_but_not_a_run_a_step_or_an_agent_still_holds(tmp_path, monkeypatch):
    scrubbed = []
    core, _ = a_core(tmp_path, monkeypatch, agent=scrubbing(scrubbed, running=["live"]))
    Journal("b", "1", tmp_path / "state").append({"started": "worker", "handle": "waited", "source": "engine"})
    core.migrated = {"a", "b"}
    core.flights["a#1"] = object()
    jobs.scrub_leftovers(core)
    assert scrubbed == []                                   # a step in flight may hold a run its journal does not say yet
    core.flights.clear()
    jobs.scrub_leftovers(core)
    jobs.scrub_leftovers(core)
    assert scrubbed == ["left"]


def test_the_leftovers_wait_for_the_journals_that_are_not_migrated(tmp_path, monkeypatch):
    scrubbed = []
    core, _ = a_core(tmp_path, monkeypatch, agent=scrubbing(scrubbed))
    core.unmigrated = {"a": None}
    jobs.scrub_leftovers(core)
    assert scrubbed == []


def test_a_stop_of_the_core_that_serves_alone_unloads_the_idle_models(tmp_path, monkeypatch):
    core, done = a_core(tmp_path, monkeypatch)
    jobs.stop_models(core)
    assert done == ["stop models"]


def test_a_daemon_that_yielded_leaves_the_stands_to_the_core():
    done = []
    names = ("reload", "migrate", "connect_notifier", "read_wakes", "read_hooks", "try_again", "notice_writes", "watch_agents", "reconcile_stands",
             "harvest", "flush_waiting_chats", "watch_repairs", "watch_idle", "watch_holds", "watch_rules_waits", "keep_code_current", "show_problems", "notify_owner")
    found = SimpleNamespace(**{name: (lambda *args, name=name: done.append(name)) for name in names},
                            yields=True, clock=lambda: 0.0, read_adapter_events=lambda: [], last_poll=None, next_poll=1.0, next_safety=1.0,
                            next_recheck=1.0, dispatch=lambda: 0, state=None, chats_queued=False, mended=[])
    daemon.Daemon.tick(found)
    assert "watch_agents" in done and "reconcile_stands" not in done


def a_cause_that_waits(core, reference):
    problems.wait(core.state, "service:github", "service", "github", "no answer", reference, at(0), 0)


def at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def test_a_core_that_serves_alone_marks_the_open_problems_as_shown(tmp_path, monkeypatch):
    core, _ = a_core(tmp_path, monkeypatch)
    a_cause_that_waits(core, "a#1")
    later = 24 * 3600          # past the `show` time of every place
    core.show_problems(later)
    assert [problem.key for problem in problems.visible(core.state, "queue")] == ["service:github"]


def test_a_core_that_serves_alone_drops_the_tasks_of_a_repository_no_longer_served(tmp_path, monkeypatch):
    core, _ = a_core(tmp_path, monkeypatch)
    a_cause_that_waits(core, "gone#1")
    core.show_problems(0)
    assert not any("gone#1" in problem.waiting for problem in problems.open_problems(core.state))


def test_the_problems_are_the_daemons_to_mark_while_a_repository_is_left_to_it(tmp_path, monkeypatch):
    core, _ = a_core(tmp_path, monkeypatch, alone=False)
    a_cause_that_waits(core, "gone#1")
    core.show_problems(24 * 3600)
    assert problems.visible(core.state, "queue") == []
    assert [problem.waiting for problem in problems.open_problems(core.state)] == [("gone#1",)]
