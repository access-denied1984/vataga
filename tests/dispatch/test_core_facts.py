"""The task facts the core keeps for its task list."""
from types import SimpleNamespace

from tests.engine.test_daemon import REPOSITORY, machine, with_epic  # noqa: F401  (fixture)
from vataga.dispatch.adapters import facts
from vataga.engine import store


def test_no_file_is_no_facts(tmp_path):
    assert facts.load(tmp_path) == {}


def test_a_read_that_fails_keeps_what_was_read_before(tmp_path, monkeypatch):
    kept = store.Entry(None, None, 5.0)
    facts.save(tmp_path, {"demo#1": kept, "other#1": kept})
    lines = []

    def refused(engine, ref, now):
        raise OSError("no answer")

    monkeypatch.setattr(facts, "read_one", refused)
    facts.record(tmp_path, SimpleNamespace(repository="demo"), [SimpleNamespace(text=lambda: "demo#1")], 10.0, lines.append)

    assert facts.load(tmp_path) == {"demo#1": kept, "other#1": kept}
    assert lines == ["core: demo#1: the facts are not read: no answer"]


def test_a_pass_keeps_the_progress_of_an_epic_and_the_first_listing_the_daemon_wrote(machine):
    with_epic(machine)
    epic, member = f"{REPOSITORY}#10", f"{REPOSITORY}#13"
    seen = "2026-11-02T08:00:00"
    store.save(machine.state, store.Stored(
        epics={epic: store.EpicEntry("10", "task 10", {13: store.Member("open", "task 13", seen)}, (13,), 1.0, seen)},
        tasks={member: store.Listed("task 13", (), "", seen, seen), "other#1": store.Listed("t", (), "", seen, seen)}))

    machine.core().tick()

    kept = store.load(machine.state, path=facts.path_of(machine.state))
    entry = kept.epics[epic]
    assert entry.progress() == "done 2, all 7" and entry.first_read == seen
    assert entry.members[13].first_seen == seen and entry.members[14].first_seen == "2026-12-04T12:00:00"
    assert kept.tasks[member].first_listed == seen and kept.tasks[member].last_listed == "2026-12-04T12:00:00"
    assert "other#1" not in kept.tasks       # the daemon's file is read for the repository of the pass only
    both = facts.stored(machine.state)          # what a command with no process to ask lists from
    assert both.epics[epic] == entry and both.tasks[member] == kept.tasks[member] and "other#1" in both.tasks
