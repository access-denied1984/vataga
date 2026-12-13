"""The hub adopts its own begun tasks: `vataga/engine/fleet/lease_lifecycle.py` and `conflicts.py`."""
import json

import pytest

from tests.engine.test_daemon import REPOSITORY, Machine
from vataga.engine.fleet import claims, conflicts, lease_lifecycle, store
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
