"""A runner without its hub (B1): it takes nothing and starts no step; writes follow their writer."""
import urllib.error
from dataclasses import replace

import pytest

from tests.engine import held_leases
from tests.engine.test_fleet_runner import BASE, REPOSITORY, World, hub  # noqa: F401 (`hub` is a fixture)
from tests.engine.test_fleet_writers import APP, REF, free_port, load_runner, op
from vataga.engine.fleet import clock, remote_writer, store
from vataga.engine.fleet import runner as runner_
from vataga.engine.writes import context, ledger

SHARED = BASE
EXCLUSIVE = BASE.replace('["alpha", "beta"]', '["beta"]')
REFERENCE = f"{REPOSITORY}#1"


@pytest.fixture
def make(tmp_path, monkeypatch, hub):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = []

    def build(fleet_text, fallback=None):
        world = World(tmp_path, hub, fleet_text)
        if fallback:
            text = world.machine.engine_file.read_text()
            world.machine.engine_file.write_text(text.replace("[hub]\n", f'[hub]\nfallback = "{fallback}"\n'))
        found.append(world)
        return world

    yield build
    for world in found:
        world.stop()


def disconnected(world):
    """A started daemon whose first poll of the hub has failed."""
    world.hub.status = 503
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    wait_heard(daemon)
    return daemon


def wait_heard(daemon):
    for _ in range(500):
        daemon.fleet.tick(daemon)
        if daemon.fleet.heard:
            return
        daemon.fleet.stopping.wait(0.01)
    raise AssertionError("the poll never finished")


@pytest.mark.parametrize("fleet_text", [EXCLUSIVE, SHARED])
def test_a_cut_off_runner_takes_nothing_and_starts_no_step(make, fleet_text):
    world = make(fleet_text)
    world.machine.tracker.add(1)
    daemon = disconnected(world)
    daemon.tick()
    world.pool.release()
    assert daemon.core.remote and not daemon.core.passing and not daemon.core.next_pass       # a runner makes no discovery pass
    assert world.machine.calls == []
    assert daemon.fleet.cut_off(daemon.loaded)


def test_a_reachable_hub_leaves_discovery_off(make):
    world = make(EXCLUSIVE)
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    wait_heard(daemon)
    daemon.tick()
    assert daemon.core.remote and not daemon.core.passing and not daemon.core.next_pass
    assert not daemon.fleet.cut_off(daemon.loaded)


# writes

def link(tmp_path, monkeypatch, writer):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    state, loaded = tmp_path / "runner-state", load_runner(tmp_path / "runner", f"http://127.0.0.1:{free_port()}")
    (tmp_path / "runner" / "hub-token").write_text("tok-beta\n")
    store.folder(state).mkdir(parents=True, exist_ok=True)
    store.write(store.folder(state), runner_.STATE_FILE, {"writers": {APP: writer}})
    return state, remote_writer.HubWriter(remote_writer.Link(loaded, state, log=lambda line: None))


def test_the_writer_of_a_repository_writes_without_the_hub(tmp_path, monkeypatch):
    state, writer = link(tmp_path, monkeypatch, "beta")
    first = op((1, "alpha", 1))
    assert writer.admit(first, REF) == ledger.Granted(first.id)
    assert [one.op.id for one in ledger.open_ops(state, APP)] == [first.id]
    writer.settle(APP, first.id, "done", None)
    assert ledger.open_ops(state, APP) == []


def test_another_machines_writes_wait_without_the_hub(tmp_path, monkeypatch):
    state, writer = link(tmp_path, monkeypatch, "alpha")
    found = writer.admit(op((1, "alpha", 1)), REF)
    assert isinstance(found, ledger.Held) and found.reason.startswith("writer unreachable: ")
    assert ledger.open_ops(state, APP) == []

@pytest.mark.parametrize("seq, expected", [(1, ledger.Refused), (4, ledger.Held)])
def test_a_step_begun_under_a_replaced_lease_is_held_not_refused(tmp_path, monkeypatch, seq, expected):
    state, writer = link(tmp_path, monkeypatch, "alpha")
    held_leases.hold(state, REF, "beta", (3, "alpha"), seq)
    monkeypatch.setattr(writer, "_post", lambda route, body: {"result": "refused", "reason": "superseded"})
    old = replace(op((1, "alpha", 1)), generation=(3, "alpha", 1))
    assert isinstance(writer.admit(old, REF), expected)


def test_a_write_without_a_generation_carries_the_one_of_the_runners_lease(tmp_path, monkeypatch):
    state, writer = link(tmp_path, monkeypatch, "alpha")
    generation = held_leases.hold(state, REF, "beta", (3, "alpha"), 4)
    sent = []
    monkeypatch.setattr(writer, "_post", lambda route, body: sent.append(body) or {"result": "refused", "reason": "superseded"})
    writer.admit(replace(op((1, "alpha", 1)), generation=context.NO_GENERATION), REF)
    assert sent[0]["op"]["generation"] == generation


@pytest.mark.parametrize("code, local", [(500, False), (401, False), (502, True), (503, True), (504, True), (530, True)])
def test_a_gateway_error_is_no_answer_of_the_hub(tmp_path, monkeypatch, code, local):
    state, writer = link(tmp_path, monkeypatch, "beta")

    def post(route, body):
        raise urllib.error.HTTPError("http://hub", code, "error", {}, None)

    monkeypatch.setattr(writer, "_post", post)
    assert isinstance(writer.admit(op((1, "alpha", 1)), REF), ledger.Granted) is local


def test_an_outcome_the_ledger_here_cannot_record_is_logged(tmp_path, monkeypatch):
    state, writer = link(tmp_path, monkeypatch, "beta")

    def broken(*args, **kwargs):
        raise ledger.LedgerError("damaged")

    monkeypatch.setattr(ledger, "settle", broken)
    logs = []
    writer.runner.log = logs.append
    writer.settle(APP, "1" * 32, "done", None)
    assert logs
