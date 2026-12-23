"""A runner without its hub (B1): it takes nothing and starts no step; writes follow their writer."""
import urllib.error
from dataclasses import replace

import pytest

from tests.engine.test_fleet_runner import BASE, REPOSITORY, World, command, hub, lease  # noqa: F401 (`hub` is a fixture)
from tests.engine.test_fleet_writers import APP, REF, free_port, load_runner, op
from vataga.engine.fleet import clock, remote_writer, store
from vataga.engine.fleet import runner as runner_
from vataga.engine.fleet.ports import Here, Hold
from vataga.engine.journal import Journal
from vataga.engine.writes import ledger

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
    assert not daemon.fleet.discovers(REPOSITORY)
    daemon.tick()
    world.pool.release()
    assert world.machine.calls == []
    reference = lease(world, daemon)
    assert daemon.fleet.place(daemon, reference, True, 1) == Hold("hub unreachable")


def test_nothing_starts_before_the_first_poll_is_answered(make):
    world = make(SHARED)
    daemon = world.daemon()
    reference = lease(world, daemon, 2)
    daemon.fleet.tick(daemon)
    assert daemon.fleet.place(daemon, REFERENCE, False, 1) == Hold("no lease")
    assert daemon.fleet.place(daemon, reference, True, 1) == Hold("hub unreachable")


def test_a_reachable_hub_leaves_discovery_off(make):
    world = make(EXCLUSIVE)
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    wait_heard(daemon)
    assert not daemon.fleet.discovers(REPOSITORY)
    assert daemon.fleet.place(daemon, REFERENCE, False, 1) == Hold("no lease")


def test_reconnect_handles_a_release_before_dispatch(make):
    world = make(EXCLUSIVE)
    daemon = world.daemon()
    reference = lease(world, daemon)
    daemon.fleet.answers.put(("answer", ({"commands": [command("release", reference=reference)]},
                                         clock.elapsed())))
    for _ in range(3):
        daemon.tick()
        world.pool.release()
        daemon.harvest()
    assert reference not in daemon.fleet.leases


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


# leases of the poll answer, over a task begun here

LEASE = {"id": "lease-1", "seq": 4, "term": [3, "alpha"]}


def answer(daemon, **given):
    daemon.fleet.answers.put(("answer", (given, clock.elapsed())))
    daemon.fleet.tick(daemon)


def begun_without_a_lease(make):
    """A runner with a begun task 1 it holds no lease of; its poll thread is stopped."""
    world = make(EXCLUSIVE)
    world.machine.tracker.add(1)
    daemon = world.daemon()
    daemon.fleet.daemon = daemon
    Journal(REPOSITORY, 1, world.machine.state).append({"step": "worker", "source": "engine"})
    return world, daemon


def test_the_hubs_lease_of_a_task_begun_here_continues_it(make):
    world, daemon = begun_without_a_lease(make)
    daemon.fleet.sent = clock.elapsed()
    assert daemon.fleet.place(daemon, REFERENCE, True, 1) == Hold("no lease")
    answer(daemon, leases={REFERENCE: LEASE})
    assert daemon.fleet.lease_of(REFERENCE) == LEASE
    assert daemon.fleet.place(daemon, REFERENCE, True, 1) == Here()
    assert daemon.fleet.snapshot["leases"] == [REFERENCE] and REFERENCE in daemon.woken


STALE = {"id": "lease-0", "seq": 1, "term": [3, "alpha"]}


@pytest.mark.parametrize("held, sent, expected", [
    (STALE, LEASE, LEASE),
    (LEASE, STALE, LEASE),                                                  # an answer older than what is held
    ({**STALE, "seq": 9}, {**LEASE, "term": [4, "gamma"]}, {**LEASE, "term": [4, "gamma"]}),    # a later term counts anew
])
def test_the_hubs_newer_lease_replaces_the_held_one(make, held, sent, expected):
    world, daemon = begun_without_a_lease(make)
    daemon.add(runner_.parse(daemon, REFERENCE), "leased")
    daemon.fleet.lease(REFERENCE, held)
    daemon.woken.clear()
    answer(daemon, leases={REFERENCE: sent})
    assert daemon.fleet.lease_of(REFERENCE) == expected
    assert (REFERENCE in daemon.woken) is (expected != held)     # a write refused under the old lease is tried again


@pytest.mark.parametrize("saved, expected", [(STALE, ledger.Refused), (LEASE, ledger.Held)])
def test_a_step_begun_under_a_replaced_lease_is_held_not_refused(tmp_path, monkeypatch, saved, expected):
    state, writer = link(tmp_path, monkeypatch, "alpha")
    store.write(store.folder(state), runner_.STATE_FILE, {"leases": {REF: saved}})
    monkeypatch.setattr(writer, "_post", lambda route, body: {"result": "refused", "reason": "superseded"})
    old = replace(op((1, "alpha", 1)), generation=(3, "alpha", 1))
    assert isinstance(writer.admit(old, REF), expected)


def test_a_lease_of_a_task_not_begun_here_or_released_is_not_taken(make):
    world, daemon = begun_without_a_lease(make)
    world.machine.tracker.add(2)
    Journal(REPOSITORY, 1, world.machine.state).append({"action": "released", "source": "engine"})
    answer(daemon, leases={REFERENCE: LEASE, f"{REPOSITORY}#2": LEASE, "other/repo#1": LEASE, f"{REPOSITORY}#3": "bad"})
    assert daemon.fleet.leases == {}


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
