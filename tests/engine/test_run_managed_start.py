"""A role that chooses a managed provider reserves a slot, starts the model outside the choice lock, then starts the agent
(vataga/engine/run.py `role_run`, runtimes `reserve` / `release_slot`). The runtime is a fake registered in `RUNTIMES`."""
import subprocess
import threading
from datetime import datetime, timedelta, timezone

import pytest

from vataga import shipped
from vataga.agents.protocol import Endpoint
from vataga.engine import model_choice, providers, run, runtimes, settings
from vataga.engine.journal import Journal
from vataga.engine.runtimes import Failed, Ready, RuntimeState

from tests.engine.test_model_choice import engine_of, ref
from tests.engine.test_run import REPOSITORY

SETTINGS = """
[skills]
adapter = "none"
[providers.laptop]
kind = "local"
agent = "codex"
runtime = "system"
models = ["q"]
model_path = "/models/q.gguf"
window = 4096
[providers.cloud]
kind = "api_key"
budget = 1
spent = 0
[roles.worker]
models = ["laptop:q", "cloud:c"]
[model_tiers]
c = "standard"
"""
URL = "http://127.0.0.1:9"


class FakeRuntime:
    """Stands for `system`: `ensure` writes what the real one leaves in the state file and answers `outcome`; no process is started."""
    name = "system"
    can = frozenset({"window", "slots", "port", "idle_unload", "unload", "pause"})
    needs, refuses = (), ()

    def __init__(self):
        self.ensured, self.outcome, self.during, self.after = [], Ready(URL, "q", 2.5), None, None

    def check(self, loaded, provider, state):
        found = runtimes.read(state, provider)
        return RuntimeState(found["state"], found["url"], None, "2026-12-15T00:00:00+00:00")

    def ensure(self, loaded, provider, state, deadline):
        self.ensured.append((provider, deadline))
        if self.during:
            self.during(state, provider)
        if isinstance(self.outcome, Ready):
            # like System.ensure: its own handle joins `starting`, the others stay
            runtimes.update(state, provider, lambda found: {**found, "state": "ready", "url": self.outcome.url,
                                                            "starting": {**found["starting"], "ensure": {"since": "2026-12-15T00:00:00+00:00"}}})
            if self.after:
                self.after(state, provider)
            runtimes.update(state, provider, lambda found: {**found, "starting": {h: v for h, v in found["starting"].items() if h != "ensure"}})
        return self.outcome

    def unload(self, loaded, provider, state):
        return None


@pytest.fixture
def fake(monkeypatch):
    found = FakeRuntime()
    monkeypatch.setitem(runtimes.RUNTIMES, "system", found)
    return found


def load(tmp_path, extra=""):
    (tmp_path / "engine.toml").write_text(SETTINGS + extra)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def journal(tmp_path, number):
    return Journal(REPOSITORY, str(number), tmp_path / "state").read()


def starts(tmp_path, number):
    return [e["model"] for e in journal(tmp_path, number) if e.get("runs") == "agent"]


def to_the_worker(loaded, tmp_path, number):
    """Step reference `number` up to the worker's start, where no model is open."""
    closed = lambda role, loaded_, now, **kwargs: providers.Wait(None, ("closed for now",))
    engine = engine_of(loaded, tmp_path, number, closed)
    for _ in range(10):
        if "no model is open" in run.step(engine, ref(number)).note:
            return
    raise AssertionError("the worker was not reached")


def worker_step(loaded, tmp_path, number=7):
    to_the_worker(loaded, tmp_path, number)
    engine = engine_of(loaded, tmp_path, number)
    return engine, run.step(engine, ref(number))


def test_one_task_one_slot_starts(tmp_path, fake):
    engine, outcome = worker_step(load(tmp_path), tmp_path)
    assert starts(tmp_path, 7) == ["laptop:q"]
    assert [call[0] for call in fake.ensured] == ["laptop"]
    assert runtimes.read(tmp_path / "state", "laptop")["starting"] == {}
    start, = [e for e in journal(tmp_path, 7) if e.get("runs") == "agent"]
    assert start["model"] == "laptop:q"


def test_two_starts_one_slot(tmp_path, fake, monkeypatch):
    loaded = load(tmp_path)
    numbers = (7, 8)
    for number in numbers:
        to_the_worker(loaded, tmp_path, number)
    both = threading.Barrier(len(numbers), timeout=30)
    real = run.values_wait

    def wait_for_the_other(ctx, env):
        both.wait()
        return real(ctx, env)

    monkeypatch.setattr(run, "values_wait", wait_for_the_other)
    errors = []

    def step(number):
        try:
            run.step(engine_of(loaded, tmp_path, number), ref(number))
        except BaseException as error:      # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=step, args=(number,)) for number in numbers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert errors == []
    monkeypatch.setattr(run, "values_wait", real)
    assert [model for number in numbers for model in starts(tmp_path, number)] == ["laptop:q"]
    assert len(fake.ensured) == 1
    other, = [number for number in numbers if not starts(tmp_path, number)]
    run.step(engine_of(loaded, tmp_path, other), ref(other))
    assert starts(tmp_path, other) == ["cloud:c"]
    assert (runtimes.read(tmp_path / "state", "laptop")["attempt"] or {}).get("result") != "failed"


def test_reservation_survives_ensure(tmp_path, fake):
    loaded = load(tmp_path)
    seen = []

    def after(state, provider):
        seen.append(runtimes.reserve(loaded, state, provider, "other", 0))

    fake.after = after
    worker_step(loaded, tmp_path)
    assert seen == [False]
    assert starts(tmp_path, 7) == ["laptop:q"]


def test_failed_start_closes_for_retry_after(tmp_path, fake):
    loaded = load(tmp_path)
    fake.outcome = Failed("the server did not answer /health before the deadline", 3.0)
    engine, outcome = worker_step(loaded, tmp_path)
    assert outcome.note == "model start failed; chosen again" and starts(tmp_path, 7) == []
    attempt = runtimes.read(tmp_path / "state", "laptop")["attempt"]
    assert attempt["result"] == "failed" and attempt["reason"] == fake.outcome.reason
    verdict, _ = providers.status("worker", loaded, datetime.now(timezone.utc), state=tmp_path / "state")
    assert (verdict.open, verdict.reason) == (False, f"start failed: {fake.outcome.reason}")
    assert verdict.reopens == datetime.fromisoformat(attempt["at"]) + timedelta(seconds=600)
    run.step(engine_of(loaded, tmp_path, 7), ref(7))
    assert starts(tmp_path, 7) == ["cloud:c"] and len(fake.ensured) == 1
    assert runtimes.read(tmp_path / "state", "laptop")["starting"] == {}


def test_a_failed_model_start_is_tried_again_within_the_poll_interval(tmp_path, fake):
    loaded = load(tmp_path)
    to_the_worker(loaded, tmp_path, 7)
    clock = [datetime(2026, 12, 23, 22, 15, tzinfo=timezone.utc)]
    fake.outcome = Failed("boom", 300.0)
    fake.during = lambda state, provider: clock.__setitem__(0, clock[0] + timedelta(seconds=300))      # the start takes its time
    engine = engine_of(loaded, tmp_path, 7)
    engine.now = lambda: clock[0]
    outcome = run.step(engine, ref(7))
    assert outcome.note == "model start failed; chosen again"
    assert outcome.retry and outcome.retry_at == clock[0].timestamp() + loaded.value("daemon.poll_interval")


def test_a_start_that_lost_the_last_slot_is_tried_again_within_the_poll_interval(tmp_path, fake, monkeypatch):
    loaded = load(tmp_path)
    to_the_worker(loaded, tmp_path, 7)
    at = datetime(2026, 12, 23, 22, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(runtimes, "reserve", lambda *args: False)      # another start took the slot after the choice
    engine = engine_of(loaded, tmp_path, 7)
    engine.now = lambda: at
    outcome = run.step(engine, ref(7))
    assert outcome.note == "model choice changed while preparing; chosen again" and fake.ensured == []
    assert outcome.retry and outcome.retry_at == at.timestamp() + loaded.value("daemon.poll_interval")


def test_runtime_entry_written(tmp_path, fake):
    loaded = load(tmp_path)
    worker_step(loaded, tmp_path)
    entries = [e for e in journal(tmp_path, 7) if "runtime" in e]
    assert [{k: v for k, v in e.items() if k != "at"} for e in entries] == [
        {"runtime": "start", "provider": "laptop", "result": "ready", "seconds": 2.5, "source": "engine"}]
    found = journal(tmp_path, 7)
    assert found.index(entries[0]) < next(i for i, e in enumerate(found) if e.get("runs") == "agent")


def test_failed_runtime_entry_written(tmp_path, fake):
    fake.outcome = Failed("boom", 1.0)
    worker_step(load(tmp_path), tmp_path)
    failed, = [e for e in journal(tmp_path, 7) if "runtime" in e]
    assert {k: v for k, v in failed.items() if k != "at"} == {"runtime": "start", "provider": "laptop", "result": "failed",
                                                              "reason": "boom", "seconds": 1.0, "source": "engine"}


def test_ready_server_writes_no_entry(tmp_path, fake):
    loaded = load(tmp_path)
    runtimes.update(tmp_path / "state", "laptop", lambda found: {**found, "state": "ready", "url": URL})
    worker_step(loaded, tmp_path)
    assert starts(tmp_path, 7) == ["laptop:q"] and not [e for e in journal(tmp_path, 7) if "runtime" in e]


def test_starting_released_on_exception(tmp_path, fake):
    loaded = load(tmp_path)
    to_the_worker(loaded, tmp_path, 7)
    engine = engine_of(loaded, tmp_path, 7)

    def start(*args, **kwargs):
        raise RuntimeError("the agent cannot start")

    engine.agent.start = start
    with pytest.raises(RuntimeError):
        run.step(engine, ref(7))
    assert runtimes.read(tmp_path / "state", "laptop")["starting"] == {}


def test_ensure_runs_outside_the_choice_lock(tmp_path, fake):
    import fcntl
    free = []

    def during(state, provider):
        with open(tmp_path / "state" / model_choice.LOCK_FILE, "r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            free.append(True)

    fake.during = during
    worker_step(load(tmp_path), tmp_path)
    assert free == [True]


def test_external_unchanged(tmp_path, monkeypatch):
    (tmp_path / "engine.toml").write_text(SETTINGS.replace('agent = "codex"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/models/q.gguf"\nwindow = 4096',
                                                           f'url = "{URL}"'))
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    seen = []

    def choose(role, loaded_, now, **kwargs):
        seen.append(kwargs)
        return providers.Pick("laptop:q")

    to_the_worker(loaded, tmp_path, 7)
    run.step(engine_of(loaded, tmp_path, 7, choose), ref(7))
    assert starts(tmp_path, 7) == ["laptop:q"]
    assert seen and all("starting_of" not in kwargs for kwargs in seen)
    assert not (tmp_path / "state" / "runtimes").exists()


def test_open_fact_reads_state_only(tmp_path, fake, monkeypatch):
    loaded = load(tmp_path, '[model_rules.no_cloud]\nwhen = "open(\'laptop\')"\naction = "remove"\nmodels = ["cloud:c"]\n')

    def forbidden(*args, **kwargs):
        raise AssertionError("a subprocess ran")

    fake.check = forbidden
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    edited = providers.plan("worker", loaded, datetime.now(timezone.utc), state=tmp_path / "state")
    assert edited.matched == ("no_cloud",) and edited.models == ["laptop:q"]


# the endpoint the agent is started with, and the closure of a keyed endpoint model under isolation

EXTERNAL = 'agent = "codex"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/models/q.gguf"\nwindow = 4096'


def keyed(tmp_path, body, isolation=""):
    key = tmp_path / "key"
    key.write_text("synthetic-key\n")
    (tmp_path / "engine.toml").write_text(SETTINGS.replace(EXTERNAL, body.format(key=key, url=URL)) + isolation)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR), key


ISOLATED = '[isolation]\nrequire = "all"\nadapter = "bwrap"\n'
KEYED_MANAGED = EXTERNAL + '\nkey_file = "{key}"'
KEYED_EXTERNAL = 'agent = "codex"\nurl = "{url}"\ntimeout = 5\nendpoint = true\nkey_file = "{key}"'
REASON = "a keyed local model cannot be reached inside the isolation boundary"


def test_managed_endpoint_in_run_spec(tmp_path, fake):
    loaded, key = keyed(tmp_path, KEYED_MANAGED)
    engine, _ = worker_step(loaded, tmp_path)
    spec, = [started["spec"] for started in engine.agent.started]
    assert (spec.endpoint.url, spec.endpoint.key_file) == (URL, str(key))


def test_managed_endpoint_without_key_in_run_spec(tmp_path, fake):
    engine, _ = worker_step(load(tmp_path), tmp_path)
    assert engine.agent.started[0]["spec"].endpoint == Endpoint(URL, None)


def test_external_endpoint_true_in_run_spec(tmp_path):
    loaded, key = keyed(tmp_path, KEYED_EXTERNAL)
    to_the_worker(loaded, tmp_path, 7)
    engine = engine_of(loaded, tmp_path, 7, lambda role, loaded_, now, **kwargs: providers.Pick("laptop:q"))
    run.step(engine, ref(7))
    assert engine.agent.started[0]["spec"].endpoint == Endpoint(URL, str(key))


def test_external_without_endpoint_has_none(tmp_path, fake):
    (tmp_path / "engine.toml").write_text(SETTINGS.replace(EXTERNAL, f'agent = "codex"\nurl = "{URL}"\ntimeout = 5'))
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    to_the_worker(loaded, tmp_path, 7)
    engine = engine_of(loaded, tmp_path, 7, lambda role, loaded_, now, **kwargs: providers.Pick("laptop:q"))
    run.step(engine, ref(7))
    assert engine.agent.started[0]["spec"].endpoint is None


@pytest.mark.parametrize("body", [KEYED_MANAGED, KEYED_EXTERNAL])
def test_keyed_local_closed_when_isolated(tmp_path, fake, monkeypatch, body):
    monkeypatch.setattr(run.isolation, "check", lambda loaded, folder=None: None)
    loaded, _ = keyed(tmp_path, body, ISOLATED)
    to_the_worker(loaded, tmp_path, 7)
    reasons, waits = [], []
    real_wait = run.values_wait

    def choose(role, loaded_, now, **kwargs):
        reasons.append(kwargs["lacks"]("laptop:q"))
        return providers.choose(role, loaded_, now, **kwargs)

    def values_wait(ctx, env, words=None):
        waits.append(real_wait(ctx, env, words))
        return waits[-1]

    monkeypatch.setattr(run, "values_wait", values_wait)
    run.step(engine_of(loaded, tmp_path, 7, choose), ref(7))
    assert reasons and all(reason.endswith(REASON) for reason in reasons)
    assert starts(tmp_path, 7) == ["cloud:c"]
    assert fake.ensured == []                       # the model server was never started for it
    assert waits == [None]                          # the role took its next model: no values_wait is pending


def test_keyed_local_open_without_isolation(tmp_path, fake):
    loaded, _ = keyed(tmp_path, KEYED_MANAGED)
    worker_step(loaded, tmp_path)
    assert starts(tmp_path, 7) == ["laptop:q"]


def test_unkeyed_local_open_when_isolated(tmp_path, fake, monkeypatch):
    monkeypatch.setattr(run.isolation, "check", lambda loaded, folder=None: None)
    loaded, _ = keyed(tmp_path, EXTERNAL, ISOLATED)
    worker_step(loaded, tmp_path)
    assert starts(tmp_path, 7) == ["laptop:q"]


@pytest.mark.parametrize("body", [KEYED_MANAGED, KEYED_EXTERNAL])
def test_key_content_is_in_no_spec_and_no_journal(tmp_path, fake, body):
    from dataclasses import asdict
    import json
    loaded, key = keyed(tmp_path, body)
    to_the_worker(loaded, tmp_path, 7)
    engine = engine_of(loaded, tmp_path, 7, lambda role, loaded_, now, **kwargs: providers.Pick("laptop:q"))
    run.step(engine, ref(7))
    spec = engine.agent.started[0]["spec"]
    assert "synthetic-key" not in json.dumps(asdict(spec)) and spec.endpoint.key_file == str(key)
    entries = journal(tmp_path, 7)
    assert any(entry.get("runs") == "agent" and entry.get("model") == "laptop:q" for entry in entries)
    assert "synthetic-key" not in json.dumps(entries)
