"""Two machines with a begun run of one task (C16): one `conflict` ask, and the loser releases once the owner keeps the other."""
import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine.test_fleet_join import free_port
from vataga.engine.fleet import asks, channel, claims, conflicts, lease_lifecycle, store

REF = f"{REPOSITORY}#1"
TERM = (1, "alpha")
EPOCH = "a" * 32
SEEN = "2026-12-01T10:00:00+00:00"


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(channel, "online", lambda machine, loaded: True)
    found = Machine(tmp_path)
    found.set(f'machines = ["alpha", "beta", "gamma"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
              f'[hub]\nport = {free_port()}\n[queue]\nparallel = 2\n')
    for name in ("alpha", "beta", "gamma"):
        store.save_machine(found.state, store.Machine(name, f"synthetic-{name}", store.now_text(), SEEN, hub=name == "alpha"))
    return found


def contend(state):
    for name in ("beta", "gamma"):
        claims.register(state, name, f"synthetic-{name}", claims.Report(EPOCH, 1, ((REF, 0),)))
    lease_lifecycle.adopt(state, REF, "beta", TERM)


def started(world):
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    return daemon


def test_a_conflict_asks_once_and_survives_a_restart(world):
    daemon = started(world)
    contend(world.state)
    daemon.fleet.tick(daemon)
    daemon.fleet.tick(daemon)
    [ask] = asks.open(world.state)
    assert ask["kind"] == "conflict" and ask["reference"] == REF and ask["machines"] == ["beta", "gamma"]
    assert set(ask["options"]) == {"keep:beta", "keep:gamma"} and ask["lease"] is None
    again = started(world)
    again.fleet.tick(again)
    assert asks.open(world.state) == [ask]


def test_keeping_beta_leases_it_and_releases_gamma(world):
    daemon = started(world)
    contend(world.state)
    daemon.fleet.tick(daemon)
    [ask] = asks.open(world.state)
    asks.answer(daemon, f"fleet:{ask['id']}", "keep:beta")
    daemon.fleet.tick(daemon)
    assert store.leases(world.state)[REF].machine == "beta"
    assert [(c.kind, c.args) for c in store.pending(world.state, "gamma")] == [("release", {"reference": REF})]
    assert store.pending(world.state, "beta") == []
    assert set(claims.holders(world.state, REF)) == {"beta"}
    assert conflicts.all(world.state) == {} and asks.open(world.state) == []


def test_a_later_report_of_the_pair_asks_nothing_new(world):
    daemon = started(world)
    contend(world.state)
    daemon.fleet.tick(daemon)
    [ask] = asks.open(world.state)
    asks.answer(daemon, f"fleet:{ask['id']}", "keep:beta")
    daemon.fleet.tick(daemon)
    conflicts.note(world.state, REF, ["beta", "gamma"])
    daemon.fleet.tick(daemon)
    daemon.fleet.tick(daemon)
    assert asks.open(world.state) == [] and conflicts.all(world.state) == {}
    assert store.leases(world.state)[REF].machine == "beta"
    assert len(store.pending(world.state, "gamma")) == 1
