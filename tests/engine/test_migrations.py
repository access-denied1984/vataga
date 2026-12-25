"""Open journals migrate (vataga/engine/migrations.py): a round pinned while the split role was `architect` goes on as `splitter`.

The old journal is made by driving the engine as it is now to the wanted point and writing the old name into the journal file."""
import pytest

from tests.engine.test_history import told
from vataga.engine import entries as entries_module
from vataga.engine import inbox, migrations, pin, run
from vataga.engine.journal import NOTICES, Journal
from tests.engine import test_run as base
from tests.engine.test_daemon import REPOSITORY, Machine
from pathlib import Path

from vataga.engine.decisions import Ask
from tests.engine import test_qa_prompt as prompt
from tests.engine.test_daemon import settle

SPLIT_PATH = (Path(__file__).parents[1] / "fixtures" / "split_path.toml").read_text(encoding="utf-8")
PARTS = [{"title": "Parse the file", "body": "Read it.", "result": "a file gives records"},
         {"title": "Show the records", "body": "List them.", "result": "the list shows every record", "needs": [0]}]
WORKER_SPLIT = ("split", {"summary": "two mechanisms", "tasks": [{"title": "old", "body": ""}]})


class SplitStop(base.Crash):
    """Raised by the fake tracker when `split task` reaches the tracker: the test has seen what it came for."""


class SplitTracker(base.Tracker):
    def split(self, number, tasks):
        self.w.split_calls = getattr(self.w, "split_calls", []) + [[t["title"] for t in tasks]]
        raise SplitStop()


def splitter_engine(tmp_path, script, confirm="owner"):
    """The shipped `task` with the path of a worker's `split` laid over it (`tests/fixtures/split_path.toml`): the rounds the migration meets."""
    loaded = prompt.load(tmp_path, f'[repository_defaults.cards]\nconfirm = "{confirm}"\n' + SPLIT_PATH)
    world = base.World(tmp_path)
    agent = base.Agent(world, script)
    engine = run.Engine(loaded, base.REPOSITORY, SplitTracker(world), base.Host(world), base.Git(world), agent,
                        state=tmp_path / "state", choose=base.PICK)
    return world, agent, engine


def drive_until(engine, stop, limit=40):
    """The outcomes of the steps until `stop(outcome)` holds (the outcome that held is the last)."""
    seen = []
    for _ in range(limit):
        seen.append(base.engine_step(engine))
        if stop(seen[-1]):
            return seen
    raise AssertionError([base.label(o) for o in seen])


def asked(name):
    return lambda outcome: isinstance(outcome.decision, Ask) and outcome.decision.step == name

SPLIT = ("split", {"tasks": PARTS})


def age(tmp_path):
    """Rewrite the journal as the engine before the rename wrote it (the role and its nodes were `architect`)."""
    path = base.journal(tmp_path).path
    path.write_text(path.read_text().replace("splitter", "architect"))
    return path


def started_by(tmp_path, confirm, done):
    world, agent, engine = splitter_engine(tmp_path, {"worker": [WORKER_SPLIT], "splitter": [SPLIT]}, confirm=confirm)
    drive_until(engine, done)
    return world, agent, engine


def split_of(world, engine):
    with pytest.raises(SplitStop):
        drive_until(engine, lambda o: False)
    return world.split_calls


def test_pinned_round_mid_split_resumes_after_migration(tmp_path):
    world, agent, engine = started_by(tmp_path, "none", lambda o: base.label(o) == ("splitter", "split"))
    path = age(tmp_path)
    before = path.read_bytes()

    assert migrations.run(engine) == [base.TASK.text()]

    assert path.read_bytes().startswith(before)        # append-only
    added = base.journal(tmp_path).read()[len(before.splitlines()):]
    assert [e["role_renamed"] for e in added if "role_renamed" in e] == [{"architect": "splitter"}]
    pinned = pin.pin_of(base.journal(tmp_path).read())
    assert pinned["body"]["nodes"]["architect"]["role"] == "splitter"      # node ids stay
    assert split_of(world, engine) == [[part["title"] for part in PARTS]]
    assert [m["role"] for m in agent.started] == ["worker", "splitter"]


def test_pinned_round_waiting_for_answer_resumes(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    qids = inbox.qids_of(base.TASK.text(), base.journal(tmp_path).read())

    migrations.run(engine)

    assert qids and inbox.qids_of(base.TASK.text(), base.journal(tmp_path).read()) == qids
    payload = inbox.open_ask(base.journal(tmp_path).read())["payload"]        # the inbox copies it into the answer
    base.journal(tmp_path).append({"step": "worker: split", "result": "yes", "head": None, "source": "owner", "payload": payload})
    assert split_of(world, engine) == [[part["title"] for part in PARTS]]


def test_in_flight_splitter_result_still_supplies_split_draft(tmp_path):
    world, agent, engine = started_by(tmp_path, "none", lambda o: getattr(o.decision, "name", None) == "splitter" and o.result == "started")
    age(tmp_path)

    migrations.run(engine)
    split = split_of(world, engine)

    result = next(e for e in base.journal(tmp_path).read() if e.get("step") == "architect" and e.get("result") == "split")
    assert result["role"] == "splitter"
    assert split == [[part["title"] for part in PARTS]]
    assert [m["role"] for m in agent.started] == ["worker", "splitter"]


def test_migration_second_run_changes_nothing(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    path = age(tmp_path)
    notices = Journal(base.REPOSITORY, NOTICES, engine.state)
    migrations.run(engine)
    before = path.read_bytes(), notices.path.read_bytes()

    assert migrations.run(engine) == []
    assert (path.read_bytes(), notices.path.read_bytes()) == before
    assert [e["migrated"] for e in notices.read() if "migrated" in e] == list(migrations.MIGRATIONS)


def test_migration_again_without_its_marker_changes_no_journal(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    journal = base.journal(tmp_path)
    for migrate in migrations.MIGRATIONS.values():
        assert migrate(journal) is True
        assert migrate(journal) is False


def test_an_ended_round_is_not_migrated(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    path = age(tmp_path)
    base.journal(tmp_path).append({"ended": "stop", "source": "engine"})
    before = path.read_bytes()

    assert migrations.run(engine) == []
    assert path.read_bytes() == before


def other_journal(tmp_path, name):
    """A second open journal of the repository, sorted after the task's, holding the task's journal as it is."""
    journal = Journal(base.REPOSITORY, name, tmp_path / "state")
    journal.path.write_bytes(base.journal(tmp_path).path.read_bytes())
    return journal


def test_an_unreadable_journal_does_not_stop_the_others(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    after = other_journal(tmp_path, "999")
    base.journal(tmp_path).path.write_text("not json\n{}\n")
    notices = Journal(base.REPOSITORY, NOTICES, engine.state)

    with pytest.raises(migrations.Unmigrated) as raised:
        migrations.run(engine)

    assert list(raised.value.failed) == [base.TASK.text()] and raised.value.changed == [f"{base.REPOSITORY}#999"]
    assert pin.pin_of(after.read())["body"]["nodes"]["architect"]["role"] == "splitter"
    assert not any("migrated" in e for e in notices.read())


def test_a_busy_task_leaves_the_migration_to_be_run_again(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    notices = Journal(base.REPOSITORY, NOTICES, engine.state)
    engine.loaded.values["inbox.answer_wait"] = (1, "machine")     # the shipped 30 s wait for a busy task is not what is checked here
    with inbox.step_lock(base.journal(tmp_path), 1):
        with pytest.raises(migrations.Unmigrated):
            migrations.run(engine)
    assert not any("migrated" in e for e in notices.read())
    assert migrations.run(engine) == [base.TASK.text()]


def test_readers_of_a_role_name_read_old_entries_through_the_mapping():
    old = [{"step": "inspector", "result": "go", "source": "role", "data": {"n": 1}},
           {"role_renamed": {"inspector": "reviewer"}, "source": "engine"}]
    renamed = entries_module.renames(old)
    assert entries_module.role_of(old[0], ["reviewer"], renamed) == "reviewer"             # legacy: the step names it
    assert entries_module.role_of({"role": "inspector"}, [], renamed) == "reviewer"
    later = [*old, {"step": "worker", "result": "done", "source": "role", "data": {"summary": "s"}}]
    recorded = told(later, "reviewer")          # what was recorded since the role's last hand-over, which was as `inspector`
    assert "worker: done" in recorded and "inspector" not in recorded


def old_pin(tmp_path):
    """The pin of a real round, as the engine before the rename wrote it."""
    (tmp_path / "source").mkdir()
    started_by(tmp_path / "source", "owner", asked("worker: split"))
    age(tmp_path / "source")
    return {"scheme": pin.pin_of(base.journal(tmp_path / "source").read()), "source": "engine"}


def two_old_tasks(tmp_path, monkeypatch):
    """A daemon with two queued tasks, both with a journal pinned while the split role was `architect`."""
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    pinned = old_pin(tmp_path)
    machine = Machine(tmp_path, "[queue]\nparallel = 2\n[inbox]\nanswer_wait = 1\n")
    for number in (1, 2):
        machine.tracker.add(number)
        machine.journal(number).append(pinned)
    logged = []
    return machine, lambda: machine.core(log=logged.append), logged


def role_of_pin(journal):
    return pin.pin_of(journal.read())["body"]["nodes"]["architect"]["role"]


def test_the_daemon_holds_only_the_task_whose_journal_is_not_migrated(tmp_path, monkeypatch):
    machine, start, logged = two_old_tasks(tmp_path, monkeypatch)
    with inbox.step_lock(machine.journal(1), 0):
        found = start()
        settle(found, 2)        # each turn waits `answer_wait` for the held journal
        assert machine.calls == [2]
        assert role_of_pin(machine.journal(1)) == "architect" and role_of_pin(machine.journal(2)) == "splitter"
        assert [line for line in logged if "not migrated" in line] == [f"core: {REPOSITORY}#1: the journal is not migrated: busy"]

    with inbox.step_lock(machine.journal(2), 0):       # a migrated journal is not taken again: its step may hold it
        settle(found, 2)

    assert machine.calls[:2] == [2, 1] and role_of_pin(machine.journal(1)) == "splitter"
    assert not any(f"{REPOSITORY}#2: the journal is not migrated" in line for line in logged)
    assert any("migrated" in e for e in Journal(REPOSITORY, NOTICES, machine.state).read())


def test_the_daemon_holds_the_repository_when_the_failure_is_not_of_one_journal(tmp_path, monkeypatch):
    machine, start, logged = two_old_tasks(tmp_path, monkeypatch)
    run_migrations = migrations.run

    def unreadable_notices(engine, only=None):
        raise ValueError("journal 0 is not JSON")

    monkeypatch.setattr(migrations, "run", unreadable_notices)
    found = start()
    settle(found)
    assert machine.calls == []

    monkeypatch.setattr(migrations, "run", run_migrations)
    settle(found)
    assert machine.calls == [1, 2]


def test_an_unreadable_journal_does_not_stop_the_daemons_other_tasks(tmp_path, monkeypatch):
    machine, start, logged = two_old_tasks(tmp_path, monkeypatch)
    path = machine.journal(1).path
    whole = path.read_text()
    path.write_text("not json\n" + whole)
    scrubbed = []      # a folder an unread journal may still wait on is not scrubbed
    machine.agent.pending_scrubs = lambda: ["left"]
    machine.agent.scrub = lambda handle, values: scrubbed.append(handle) or True
    found = start()
    settle(found)
    settle(found)
    assert machine.calls == [2] and scrubbed == []

    path.write_text(whole)
    settle(found)
    assert machine.calls[:2] == [2, 1] and role_of_pin(machine.journal(1)) == "splitter"
    assert scrubbed == ["left"]
