"""A runner without its hub (B1): the `hub.fallback` modes go on locally; writes follow their writer."""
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


@pytest.mark.parametrize("fallback, fleet_text, goes", [
    (None, EXCLUSIVE, True), (None, SHARED, False),
    ("all", EXCLUSIVE, True), ("all", SHARED, True),
    ("none", EXCLUSIVE, False), ("none", SHARED, False),
])
def test_the_modes_with_a_disconnected_hub(make, fallback, fleet_text, goes):
    world = make(fleet_text, fallback)
    world.machine.tracker.add(1)
    daemon = disconnected(world)
    assert daemon.fleet.discovers(REPOSITORY) is goes
    daemon.tick()
    world.pool.release()
    assert world.machine.calls == ([1] if goes else [])


@pytest.mark.parametrize("fallback, fleet_text, expected", [
    (None, EXCLUSIVE, Here()), (None, SHARED, Hold("hub unreachable")),
    ("none", EXCLUSIVE, Here()),                          # `none` takes nothing new; an exclusive lease goes on
    ("all", SHARED, Here()),
])
def test_a_leased_task_while_cut_off(make, fallback, fleet_text, expected):
    world = make(fleet_text, fallback)
    daemon = disconnected(world)
    reference = lease(world, daemon)
    assert daemon.fleet.place(daemon, reference, True, 1) == expected


def test_nothing_new_starts_before_the_first_poll_is_answered(make):
    world = make(SHARED, "all")
    world.machine.tracker.add(1)
    daemon = world.daemon()
    reference = lease(world, daemon, 2)
    daemon.fleet.tick(daemon)
    assert daemon.fleet.place(daemon, REFERENCE, False, 1) == Hold("no lease")
    assert daemon.fleet.place(daemon, reference, True, 1) == Hold("hub unreachable")


def test_a_reachable_hub_leaves_discovery_off(make):
    world = make(EXCLUSIVE, "all")
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    wait_heard(daemon)
    assert not daemon.fleet.discovers(REPOSITORY)
    assert daemon.fleet.place(daemon, REFERENCE, False, 1) == Hold("no lease")


def test_a_restart_while_cut_off_keeps_the_mode(make):
    world = make(SHARED, "all")
    world.machine.tracker.add(1)
    daemon = disconnected(world)
    daemon.tick()
    world.pool.release()
    daemon.fleet.stop()
    again = disconnected(world)
    assert again.fleet.discovers(REPOSITORY)
    assert again.fleet.place(again, REFERENCE, True, 1) == Here()


def test_reconnect_reports_claims_and_handles_a_release_before_dispatch(make):
    world = make(EXCLUSIVE)
    daemon = world.daemon()
    reference = lease(world, daemon)
    daemon.fleet.answers.put(("failed", None))
    daemon.tick()
    world.pool.release()
    daemon.harvest()
    world.machine.finish(1)
    daemon.fleet.publish(daemon)
    assert reference in daemon.fleet.snapshot["begun_offsets"]
    daemon.wake(reference, "again")
    calls = list(world.machine.calls)
    daemon.fleet.answers.put(("answer", ({"commands": [command("release", reference=reference)]},
                                         clock.elapsed())))
    for _ in range(3):
        daemon.tick()
        world.pool.release()
        daemon.harvest()
    assert world.machine.calls == calls and reference not in daemon.fleet.leases


def test_a_released_task_is_not_taken_again_when_cut_off_again(make):
    world = make(SHARED, "all")
    daemon = disconnected(world)
    reference = lease(world, daemon)
    Journal(REPOSITORY, 1, world.machine.state).append({"action": "released", "source": "engine"})
    daemon.fleet.forget(reference)
    assert daemon.fleet.place(daemon, reference, True, 1) == Hold("no lease")
    daemon.fleet.lease(reference)                       # a later `start` of the hub
    assert daemon.fleet.place(daemon, reference, True, 1) == Here()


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


def test_all_on_a_shared_repository_steps_while_its_writes_are_held(make):
    world = make(SHARED, "all")
    world.machine.tracker.add(1)
    daemon = disconnected(world)
    daemon.fleet.writers = {REPOSITORY: "alpha"}
    daemon.fleet.save()
    daemon.tick()
    world.pool.release()
    assert world.machine.calls == [1]
    world.hub.close()
    found = remote_writer.HubWriter(daemon.fleet).admit(op((1, "alpha", 1)), REFERENCE)
    assert isinstance(found, ledger.Held) and found.reason.startswith("writer unreachable: ")
