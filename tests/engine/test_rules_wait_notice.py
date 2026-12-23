"""The notice of a long wait for the tracker (ADR 0010, decision 3): `run.active_wait` says which wait of a reference is in force,
`Daemon.watch_rules_waits` opens and closes the notice in journal 0."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from tests.product.steps.workflow_steps import serve
from tests.product.world import REPOSITORY
from vataga import shipped
from vataga.engine import application, refs, run, settings
from vataga.engine.journal import Journal

WAIT = {"waiting": "worker", "waiting_for": "tracker_read", "reason": "the tracker cannot read #13", "source": "engine"}
BUSY = {"waiting": "worker", "waiting_for": "pool", "reason": "no model", "source": "engine"}
STARTED = {"started": "worker", "handle": "h", "runs": "agent", "source": "engine"}
NAME = "13"
TITLE = f"{REPOSITORY}#13 waits for the tracker"


@pytest.mark.parametrize("after", [
    STARTED,
    {"step": "worker", "result": "done", "source": "engine"},
    {"aborted": "worker", "reason": "lost", "source": "engine"},
    {"action": "stop", "source": "owner"},
    {"stopping": [], "source": "owner"},
    {"ended": "done", "source": "engine"},
    BUSY,
])
def test_progress_or_another_wait_ends_the_tracker_wait(after):
    assert run.tracker_waits([WAIT, after]) == []


@pytest.mark.parametrize("after", [
    {"started": "worker", "source": "engine"},                                  # a handleless outer start proves nothing
    {"notice": "busy", "source": "engine"},
    {"step": "reviewer", "result": "go", "source": "engine"},
    {**STARTED, "token": "b"},
])
def test_the_wait_stays_the_one_that_began_it(after):
    assert [index for index, _ in run.tracker_waits([WAIT, after])] == [0]


def test_a_new_reason_begins_a_new_wait_and_each_branch_has_its_own():
    other = {**WAIT, "reason": "another"}
    assert [index for index, _ in run.tracker_waits([WAIT, other])] == [1]
    assert [index for index, _ in run.tracker_waits([WAIT, {**WAIT, "token": "b"}])] == [0, 1]
    assert [index for index, _ in run.tracker_waits([WAIT, STARTED, WAIT])] == [2]


def test_the_same_wait_again_is_not_written_so_it_keeps_the_time_it_began(tmp_path):
    ctx = SimpleNamespace(journal=Journal(REPOSITORY, NAME, tmp_path), do="rules", args={})
    for reason in ("unread", "unread", "another"):
        run.journal_waiting(ctx, "rules", reason, {"waiting_for": "tracker_read"})
    assert [entry["reason"] for entry in ctx.journal.read()] == ["unread", "another"]


@pytest.fixture
def scene(tmp_path):
    return serve(tmp_path)


def journal(scene, name=NAME):
    return Journal(REPOSITORY, name, scene.folder / "state")


def wait(scene, **more):
    return datetime.fromisoformat(journal(scene).append({**WAIT, **more})["at"]).timestamp()


def watch(scene, now, daemon=None):
    daemon = daemon or scene.daemon
    if f"{REPOSITORY}#{NAME}" not in daemon.known:
        daemon.add(refs.parse(daemon.loaded, f"{REPOSITORY}#{NAME}"), "test")
    daemon.watch_rules_waits(now)


def notices(scene):
    return [item for item in application.list_inbox(scene) if item["step"] == TITLE]


def test_the_notice_opens_at_the_threshold_and_only_once(scene):
    began = wait(scene)
    watch(scene, began + 599)
    assert notices(scene) == []
    watch(scene, began + 600)
    watch(scene, began + 700)
    item, = notices(scene)
    assert (item["ref"], item["kind"], item["options"]) == (f"{REPOSITORY}#0", "notice", ["seen"])
    asked = [e for e in journal(scene, "0").read() if e.get("asked") == TITLE]
    assert [(e["token"], e["reason"]) for e in asked] == [("rules-wait:13:0", WAIT["reason"])]


def test_seen_leaves_the_task_waiting_and_the_notice_does_not_come_back(scene):
    began = wait(scene)
    watch(scene, began + 600)
    before = journal(scene).read()
    application.answer_option(scene, notices(scene)[0]["qid"], "seen", None)
    watch(scene, began + 6000)
    assert notices(scene) == [] and journal(scene).read() == before


def test_a_resolved_wait_closes_its_notice_and_the_next_wait_gets_its_own(scene):
    began = wait(scene)
    watch(scene, began + 600)
    journal(scene).append(STARTED)
    watch(scene, began + 601)
    assert notices(scene) == []
    assert journal(scene, "0").read()[-1]["result"] == "resolved"
    again = wait(scene)
    watch(scene, again + 600)
    assert [e["token"] for e in journal(scene, "0").read() if "asked" in e] == ["rules-wait:13:0", "rules-wait:13:2"]
    assert len(notices(scene)) == 1


def test_a_restarted_daemon_neither_repeats_nor_closes_the_notice(scene):
    from vataga.engine import daemon
    began = wait(scene)
    watch(scene, began + 600)
    restarted = daemon.Daemon(scene.folder / "machine.toml", state=scene.folder / "state", connect=lambda loaded, name: scene.engine,
                              log=lambda text: None)
    restarted.watch_rules_waits(began + 700)      # before its first poll: it knows no reference
    watch(scene, began + 800, restarted)
    assert len(notices(scene)) == 1
    assert len([e for e in journal(scene, "0").read() if "asked" in e]) == 1


def test_an_ended_task_has_no_notice(scene):
    began = wait(scene)
    watch(scene, began + 600)
    scene.daemon.known[f"{REPOSITORY}#{NAME}"].ended = True
    watch(scene, began + 601)
    assert notices(scene) == []


def test_the_other_notices_of_journal_0_are_left(scene):
    journal(scene, "0").append({"asked": "held: x", "options": {}, "head": None, "token": "hold:x", "source": "daemon"})
    began = wait(scene)
    watch(scene, began + 600)
    journal(scene).append(STARTED)
    watch(scene, began + 601)
    assert [item["step"] for item in application.list_inbox(scene) if item["kind"] == "notice"] == ["held: x"]


def test_a_repository_sets_its_own_threshold(tmp_path):
    scene = serve(tmp_path, extra=f"[repositories.{REPOSITORY}.rules]\nwait_notice_after = 60\n")
    began = wait(scene)
    watch(scene, began + 59)
    assert notices(scene) == []
    watch(scene, began + 60)
    assert len(notices(scene)) == 1


def test_the_shipped_threshold_is_600_and_at_least_60(tmp_path):
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text("[repository_defaults.rules]\nwait_notice_after = 59\n")
    with pytest.raises(settings.SettingsError, match="wait_notice_after"):
        settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    (tmp_path / "engine.toml").write_text("")
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    assert loaded.repository_value(REPOSITORY, "rules.wait_notice_after") == 600
