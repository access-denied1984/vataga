"""Open journals migrate (vataga/engine/migrations.py): a round pinned while the split role was `architect` goes on as `splitter`.

The old journal is made by driving the engine as it is now to the wanted point and writing the old name into the journal file."""
from types import SimpleNamespace

import pytest

from vataga.engine import entries as entries_module
from vataga.engine import daemon, inbox, migrations, pin, run
from vataga.engine.journal import NOTICES, Journal
from tests.engine import test_run as base
from tests.engine.test_scheme_task import PARTS, WORKER_SPLIT, SplitStop, splitter_engine, asked, drive_until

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
    base.journal(tmp_path).append({"step": "worker: split", "result": "yes", "head": None, "source": "owner"})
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


def test_a_busy_task_leaves_the_migration_to_be_run_again(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    notices = Journal(base.REPOSITORY, NOTICES, engine.state)
    with inbox.step_lock(base.journal(tmp_path), 1):
        with pytest.raises(inbox.AnswerError):
            migrations.run(engine)
    assert not any("migrated" in e for e in notices.read())
    assert migrations.run(engine) == [base.TASK.text()]


def test_readers_of_a_role_name_read_old_entries_through_the_mapping():
    old = [{"step": "architect", "result": "split", "source": "role", "data": {"tasks": PARTS}},
           {"role_renamed": {"architect": "splitter"}, "source": "engine"}]
    renamed = entries_module.renames(old)
    assert entries_module.role_of(old[0], ["splitter"], renamed) == "splitter"             # legacy: the step names it
    assert entries_module.role_of({"role": "architect"}, [], renamed) == "splitter"
    later = [*old, {"step": "worker", "result": "done", "source": "role", "data": {"summary": "s"}}]
    recorded = run.history(later, "splitter")          # what was recorded since the role's last run, which was as `architect`
    assert "worker: done" in recorded and "architect" not in recorded


def test_the_daemon_migrates_at_its_first_tick(tmp_path):
    world, agent, engine = started_by(tmp_path, "owner", asked("worker: split"))
    age(tmp_path)
    logged = []
    host = SimpleNamespace(migrated=set(), engines=lambda: {base.REPOSITORY: engine}, log=logged.append)
    daemon.Daemon.migrate(host)
    daemon.Daemon.migrate(host)
    assert host.migrated == {base.REPOSITORY} and logged == [f"engine: {base.TASK.text()}: journal migrated"]
