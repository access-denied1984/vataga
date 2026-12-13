"""The hub's leases: `vataga/engine/fleet/lease_lifecycle.py` and `conflicts.py`; what the tick does with claims."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from tests.engine.test_daemon import REPOSITORY, Machine
from vataga.engine.fleet import admission, claims, conflicts, lease_lifecycle, replica, store
from vataga.engine.journal import Journal

TERM = (1, "alpha")
ONE, TWO = f"{REPOSITORY}#1", f"{REPOSITORY}#2"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Machine(tmp_path)


def write(machine, number, *entries):
    journal = Journal(REPOSITORY, number, machine.state)
    journal.path.parent.mkdir(parents=True, exist_ok=True)
    journal.path.touch()
    for entry in entries:
        journal.append(entry)
    return journal


def adopt(machine):
    return lease_lifecycle.adopt_local(machine.daemon(), machine.state, "alpha", TERM)


def claim(state, reference, name="beta"):
    store.save_machine(state, store.Machine(name, "sha", "t0", None))
    claims.register(state, name, "sha", claims.Report("a" * 32, 1, ((reference, 0),)))


def test_a_begun_journal_is_leased_to_the_hub_without_a_command(machine):
    state = machine.state
    write(machine, 1, {"step": "worker"})
    assert adopt(machine) == [ONE]
    assert [(ref, row.machine, row.term) for ref, row in store.leases(state).items()] == [(ONE, "alpha", TERM)]
    assert not (store.folder(state) / "commands.json").exists()
    assert conflicts.all(state) == {}


@pytest.mark.parametrize("entries", [
    [{"notice": "look", "head": None}],
    [{"step": "merge", "result": "ok"}, {"ended": "done"}, {"step": "cleanup", "result": "ok"}],
    [],
], ids=["notice", "ended", "empty"])
def test_a_journal_without_an_open_round_is_not_adopted(machine, entries):
    state = machine.state
    write(machine, 1, *entries)
    assert adopt(machine) == []
    assert store.leases(state) == {}
    assert conflicts.all(state) == {}


def test_a_claimed_reference_is_a_conflict_noted_once(machine):
    state = machine.state
    write(machine, 1, {"step": "worker"})
    write(machine, 2, {"step": "worker"})
    claim(state, ONE)
    assert adopt(machine) == [TWO]
    first = conflicts.all(state)
    assert adopt(machine) == [TWO]
    assert conflicts.all(state) == first
    assert list(first) == [ONE] and first[ONE]["machines"] == ["alpha", "beta"]
    assert list(store.leases(state)) == [TWO]


def test_a_reference_leased_elsewhere_is_a_conflict(machine):
    state = machine.state
    write(machine, 1, {"step": "worker"})
    store.grant(state, ONE, "gamma", TERM)
    assert adopt(machine) == []
    assert conflicts.all(state)[ONE]["machines"] == ["alpha", "gamma"]


def test_note_is_new_once_and_merges_later_machines(tmp_path):
    assert conflicts.note(tmp_path, ONE, ["beta", "alpha"]) is True
    first = conflicts.all(tmp_path)[ONE]["first"]
    assert conflicts.note(tmp_path, ONE, ["alpha", "beta"]) is False
    assert conflicts.note(tmp_path, ONE, ["gamma"]) is False
    assert conflicts.all(tmp_path) == {ONE: {"machines": ["alpha", "beta", "gamma"], "first": first}}
    assert json.loads((tmp_path / "fleet" / "conflicts.json").read_text())["version"] == 1


def test_clear_drops_one_conflict(tmp_path):
    conflicts.clear(tmp_path, ONE)
    conflicts.note(tmp_path, ONE, ["alpha"])
    conflicts.note(tmp_path, TWO, ["beta"])
    conflicts.clear(tmp_path, ONE)
    assert list(conflicts.all(tmp_path)) == [TWO]
    assert conflicts.note(tmp_path, ONE, ["alpha"]) is True


@pytest.mark.parametrize("content", ["{", '{"version": 2, "conflicts": {}}'], ids=["torn", "version"])
def test_an_unreadable_file_is_never_read_as_empty(tmp_path, content):
    (tmp_path / "fleet").mkdir()
    (tmp_path / "fleet" / "conflicts.json").write_text(content)
    with pytest.raises(ValueError):
        conflicts.note(tmp_path, ONE, ["alpha"])
    assert (tmp_path / "fleet" / "conflicts.json").read_text() == content


# reconcile: the daemon tick over the other machines' claims

EPOCH = "a" * 32
BEGUN = {"step": "worker"}
ENDED = [{"step": "merge", "result": "ok"}, {"ended": "done"}, {"step": "cleanup", "result": "ok"}]
RELEASED = {"action": "released", "source": "engine"}


def join(state, *names):
    for name in names:
        store.save_machine(state, store.Machine(name, f"sha-{name}", "t0", None, hub=name == "alpha"))


def replicate(state, number, entries, name="beta", at=None):
    """Append complete lines to the replica of `name`, each stamped `at` (now); the replica's size."""
    path = Journal(REPOSITORY, number, replica.root_of(state, name)).path
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = (at or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    with path.open("a") as out:
        out.writelines(json.dumps({"at": stamp, **entry}) + "\n" for entry in entries)
    return path.stat().st_size


def report(state, seq, offsets, name="beta"):
    return claims.register(state, name, f"sha-{name}", claims.Report(EPOCH, seq, tuple(offsets.items())))


def reconcile(machine):
    lease_lifecycle.reconcile(machine.daemon(), machine.state, "alpha", TERM)


def holders(state):
    return {reference: lease.machine for reference, lease in store.leases(state).items()}


def leased_to_beta(machine):
    state = machine.state
    join(state, "alpha", "beta")
    report(state, 1, {ONE: replicate(state, 1, [BEGUN])})
    reconcile(machine)
    assert holders(state) == {ONE: "beta"}


def test_a_proven_claim_is_leased_to_its_machine_without_a_command(machine):
    leased_to_beta(machine)
    assert store.leases(machine.state)[ONE].term == TERM
    assert not (store.folder(machine.state) / "commands.json").exists()
    assert conflicts.all(machine.state) == {}


def test_a_duplicate_snapshot_leaves_one_lease(machine, monkeypatch):
    leased_to_beta(machine)
    first = store.leases(machine.state)
    hooked = []
    monkeypatch.setattr(admission, "on_grant", [lambda state, lease: hooked.append(lease)])
    assert report(machine.state, 1, dict(claims.recorded(machine.state, "beta").begun)) == "replay"
    reconcile(machine)
    assert store.leases(machine.state) == first and hooked == []


@pytest.mark.parametrize("claim_of", [
    lambda state: report(state, 1, {ONE: replicate(state, 1, [BEGUN]) + 10}),
    lambda state: report(state, 1, {ONE: replicate(state, 1, [{"notice": "look"}])}),
    lambda state: claims.register(state, "beta", "sha-beta", claims.Legacy(frozenset({ONE}))),
], ids=["replica behind", "not begun", "legacy"])
def test_an_unproven_claim_grants_no_lease(machine, claim_of):
    state = machine.state
    join(state, "alpha", "beta")
    claim_of(state)
    reconcile(machine)
    assert store.leases(state) == {} and conflicts.all(state) == {}


def test_the_hubs_own_claim_record_and_a_removed_machine_are_not_adopted(machine):
    state = machine.state
    join(state, "alpha", "beta")
    report(state, 1, {ONE: replicate(state, 1, [BEGUN], "alpha")}, "alpha")
    report(state, 1, {TWO: replicate(state, 2, [BEGUN])})
    store.remove_machine(state, "beta")
    reconcile(machine)
    assert store.leases(state) == {}


def test_a_claim_of_a_leased_reference_is_a_conflict_that_persists(machine):
    state = machine.state
    join(state, "alpha", "beta")
    store.grant(state, ONE, "alpha", TERM)
    report(state, 1, {ONE: replicate(state, 1, [BEGUN])})
    reconcile(machine)
    first = conflicts.all(state)
    assert first[ONE]["machines"] == ["alpha", "beta"]
    reconcile(machine)      # `reconcile` builds a new daemon over the same state: a restart
    assert conflicts.all(state) == first and holders(state) == {ONE: "alpha"}


def test_two_claimants_get_no_lease_and_a_conflict(machine):
    state = machine.state
    join(state, "alpha", "beta", "gamma")
    for name in ("beta", "gamma"):
        report(state, 1, {ONE: replicate(state, 1, [BEGUN], name)}, name)
    reconcile(machine)
    assert store.leases(state) == {}
    assert conflicts.all(state)[ONE]["machines"] == ["beta", "gamma"]


@pytest.mark.parametrize("entries", [[RELEASED], ENDED], ids=["released", "ended"])
def test_a_finished_lease_is_dropped_and_a_stale_poll_cannot_bring_it_back(machine, entries):
    state = machine.state
    leased_to_beta(machine)
    size = replicate(state, 1, entries)
    report(state, 3, {})
    reconcile(machine)
    assert store.leases(state) == {}
    assert report(state, 2, {ONE: size}) == "stale"
    reconcile(machine)
    assert store.leases(state) == {}


def test_a_lease_still_in_begun_is_kept(machine):
    leased_to_beta(machine)
    replicate(machine.state, 1, [RELEASED])
    reconcile(machine)
    assert holders(machine.state) == {ONE: "beta"}


@pytest.mark.parametrize("later", [[], [BEGUN]], ids=["nothing since", "a new round since"])
def test_an_older_ended_round_does_not_end_a_fresh_lease(machine, later):
    state = machine.state
    join(state, "alpha", "beta")
    before = datetime.now(timezone.utc) - timedelta(hours=1)
    replicate(state, 1, [BEGUN, RELEASED, *ENDED], at=before)
    store.grant(state, ONE, "beta", TERM)
    replicate(state, 1, later)
    report(state, 1, {})
    reconcile(machine)
    assert holders(state) == {ONE: "beta"}


@pytest.mark.parametrize("line", ["", '{"action": "released"', "nonsense\n", '{"action": "released"}\n', "[]\n"],
                         ids=["absent", "torn", "no json", "no time", "no entry"])
def test_a_replica_without_evidence_keeps_the_lease(machine, line):
    state = machine.state
    leased_to_beta(machine)
    with Journal(REPOSITORY, 1, replica.root_of(state, "beta")).path.open("a") as out:
        out.write(line)
    report(state, 2, {})
    reconcile(machine)
    assert holders(state) == {ONE: "beta"}


@pytest.mark.parametrize("claim_of", [
    lambda state: None,
    lambda state: claims.register(state, "beta", "sha-beta", claims.Legacy(frozenset({ONE}))),
], ids=["never sequenced", "a later legacy report names it"])
def test_only_a_sequenced_absence_ends_a_lease(machine, claim_of):
    state = machine.state
    join(state, "alpha", "beta")
    store.grant(state, ONE, "beta", TERM)
    replicate(state, 1, [BEGUN, RELEASED])
    claim_of(state)
    reconcile(machine)
    assert holders(state) == {ONE: "beta"}


@pytest.mark.parametrize("entries, age, kept", [
    (ENDED, 0, False),
    (ENDED, 1, True),
    ([BEGUN], 0, True),
    ([*ENDED, BEGUN], 0, True),
], ids=["ended", "ended before the lease", "open", "a new round after the end"])
def test_the_hubs_own_lease_ends_with_its_local_journal(machine, entries, age, kept):
    state = machine.state
    join(state, "alpha")
    store.grant(state, ONE, "alpha", TERM)
    replicate(state, 1, entries, "beta")       # another machine's replica says nothing about the hub's journal
    path = write(machine, 1).path
    stamp = (datetime.now(timezone.utc) - timedelta(hours=age)).isoformat(timespec="seconds")
    path.write_text("".join(json.dumps({**entry, "at": stamp}) + "\n" for entry in entries))
    reconcile(machine)
    assert holders(state) == ({ONE: "alpha"} if kept else {})
