"""`record_hook`: what an event marks stale, and the tasks that read it."""
from vataga.engine.ports import Pr
from vataga.intake.adapters.store import FactStore
from vataga.intake.application.hooks import record_hook
from vataga.intake.domain.cache import Key

CHECKS, PR, OTHER = Key("host", "checks", ("abc",)), Key("host", "pr", (7,)), Key("host", "checks", ("zzz",))


def filled(tmp_path):
    store = FactStore(tmp_path / "core.db")
    store.put(CHECKS, "github", "pending", None, 1.0)
    store.put(OTHER, "github", "pending", None, 1.0)
    store.put(PR, "github", Pr(7, "open", "abc", "main", "b"), None, 1.0)
    store.add_reader(CHECKS, "alpha#1")
    store.add_reader(OTHER, "alpha#2")
    return store


def test_the_checks_of_a_head_and_the_pull_request_at_it_are_stale_and_their_readers_returned(tmp_path):
    store = filled(tmp_path)
    assert record_hook(store, ["github"], [], ("abc",)) == ["alpha#1"]
    assert [store.entry(key).stale for key in (CHECKS, PR, OTHER)] == [True, True, False]


def test_an_event_that_touches_nothing_marks_nothing(tmp_path):
    store = filled(tmp_path)
    assert record_hook(store, ["github"], ["pr:99"], ()) == []
    assert not any(store.entry(key).stale for key in (CHECKS, PR, OTHER))


def test_the_entries_of_another_source_are_left_alone(tmp_path):
    store = filled(tmp_path)
    assert record_hook(store, ["forgejo"], ["repo"], ()) == []
    assert not store.entry(CHECKS).stale


def test_an_event_of_one_repository_makes_nothing_of_the_other_stale(tmp_path):
    store = FactStore(tmp_path / "core.db")
    mine, other = (Key("host", "checks", ("abc",), name) for name in ("o/a", "o/b"))
    for key in (mine, other):
        store.put(key, "github", "pending", None, 1.0)
        store.add_reader(key, f"{key.repository}#1")
    assert record_hook(store, ["github"], ["repo"], repository="o/a") == ["o/a#1"]
    assert [store.entry(key).stale for key in (mine, other)] == [True, False]
    store.close()
