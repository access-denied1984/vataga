"""A journal that cannot be read holds back its own task and no other (#1529)."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from tests.dispatch.unstarted_core import core_of
from tests.product.update_world import UpdateWorld
from vataga.dispatch.adapters import jobs, notices
from vataga.dispatch.application.journals import notice_changes
from vataga.dispatch.application.ready import record_event
from vataga import cli
from vataga.engine import api, daemon, epics, findings, inbox, refs, remainders, run, works_on
from vataga.engine.fleet import roots
from vataga.engine.journal import Journal


@pytest.fixture
def world(tmp_path):
    made = []

    def make(**kw):
        made.append(UpdateWorld(tmp_path, repositories=("alpha", "beta"), safety_interval=1, code=False, **kw))
        for engine in made[0].engines.values():
            engine.tracker.noted = None     # the world's own note of a read reads every journal
        made[0].said = []
        made[0].log = made[0].said.append
        return made[0]
    yield make
    for found in made:
        for repository, number in list(found.blocked):
            found.release(repository, number)
        found.stop()


def turns(world, count=4):
    for _ in range(count):
        world.advance(world.poll_interval + 1)
        world.tick()
        world.settle()


def damage(world):
    """A line in the middle of the journal of alpha#1, which was in work, is no JSON; its bytes."""
    path = Journal("alpha", 1, world.state).path
    first, rest = path.read_bytes().split(b"\n", 1)
    path.write_bytes(first + b"\n{damaged\n" + rest)
    return path.read_bytes()


def in_work_then_damaged(world):
    """alpha#1 was in work, the core was killed, and its journal is damaged; its bytes."""
    found = world(core=False)
    Journal("alpha", 1, found.state).append({"step": "nothing", "result": "ok", "source": "engine"})
    found.start_core()
    turns(found, 2)
    assert "alpha#1" in found.core_steps("alpha")
    found.kill_core()
    return found, damage(found)


def test_the_core_starts_and_steps_the_other_tasks(world):
    found, _ = in_work_then_damaged(world)
    before = len(found.core_steps("beta"))
    found.start_core()
    found.core.lists_task = lambda engine, ref: True      # alpha#5 is a task the tracker's queue does not list
    record_event(found.core.store, "hook", "alpha", "alpha#5", {}, found.clock())
    turns(found)
    assert len(found.core_steps("beta")) > before
    assert "alpha#5" in found.core_steps("alpha")
    assert not [line for line in found.said if "failed" in line or "Error" in line]


def test_nothing_is_started_for_the_damaged_task_nor_written_to_its_journal(world):
    found, damaged = in_work_then_damaged(world)
    steps, starts = found.core_steps("alpha").count("alpha#1"), [s for s in found.agent.starts if s[1] == 1]
    found.start_core()
    for kind in ("hook", "stop", "answered", "chat", "changed"):
        record_event(found.core.store, kind, "alpha", "alpha#1", {}, found.clock())
    turns(found, 6)
    assert found.core_steps("alpha").count("alpha#1") == steps
    assert [s for s in found.agent.starts if s[1] == 1] == starts
    assert Journal("alpha", 1, found.state).path.read_bytes() == damaged


def test_the_task_goes_on_once_its_journal_is_read_again(world):
    found, damaged = in_work_then_damaged(world)
    steps = found.core_steps("alpha").count("alpha#1")
    found.start_core()
    turns(found, 2)
    Journal("alpha", 1, found.state).path.write_bytes(damaged.replace(b"{damaged\n", b""))
    turns(found)
    assert found.core_steps("alpha").count("alpha#1") > steps


def test_a_journal_damaged_while_its_step_runs_gets_nothing_of_the_steps_end(world):
    found = world(core=False)
    Journal("alpha", 1, found.state).append({"step": "nothing", "result": "ok", "source": "engine"})
    held = found.block("alpha", 1)
    found.fake = lambda engine, ref: (_ for _ in ()).throw(RuntimeError("boom"))
    found.start_core()
    found.tick()
    assert found.in_flight("alpha#1")
    damaged = damage(found)
    held.set()
    turns(found, 2)
    assert Journal("alpha", 1, found.state).path.read_bytes() == damaged
    assert found.core.store.lease("alpha#1") is None


@pytest.mark.parametrize("line", [b"{damaged", b"5", b"\xff"], ids=["not JSON", "no object", "not UTF-8"])
def test_a_whole_line_that_is_no_entry_makes_the_journal_unreadable(tmp_path, line):
    journal = Journal("alpha", 1, tmp_path)
    journal.append({"step": "a"})
    journal.path.write_bytes(journal.path.read_bytes() + line + b"\n")
    assert journal.unreadable()
    with pytest.raises(ValueError):
        journal.read()


def test_a_journal_with_a_last_line_cut_short_is_read(tmp_path):
    journal = Journal("alpha", 1, tmp_path)
    journal.append({"step": "a"})
    journal.path.write_bytes(journal.path.read_bytes() + b'{"step": "b')
    assert journal.unreadable() is None and [e["step"] for e in journal.read()] == ["a"]


def broken(state, name=1):
    journal = Journal("alpha", name, state)
    journal.append({"step": "a"})
    journal.path.write_bytes(b"{damaged\n" + journal.path.read_bytes())
    return journal


def test_a_notice_of_a_wait_stays_while_the_journal_that_says_it_is_over_cannot_be_read(tmp_path):
    engine = core_of(tmp_path).cache["alpha"]
    token = notices.RULES_WAIT + "1:0"
    for unknown, stands in ((True, True), (False, False)):
        watch = notices.RulesWaits(lambda *_: [], lambda reference: False, "core", 1, lambda text: None, unknown=lambda reference: unknown)
        assert watch.still_waits("alpha", engine, token) is stands


def test_the_waits_for_repair_keep_what_was_seen_of_a_task_whose_journal_cannot_be_read(tmp_path):
    broken(tmp_path)
    ref = refs.Ref("alpha", "task", "1", "")
    repairs = daemon.RepairProblems()
    repairs.waits[ref.text()] = (ref, "cause")
    repairs.look(SimpleNamespace(state=tmp_path), ref)
    assert repairs.waits == {ref.text(): (ref, "cause")}


def test_no_folder_of_a_run_is_scrubbed_while_a_journal_cannot_be_read(tmp_path):
    broken(tmp_path)
    scrubbed = []
    agent = SimpleNamespace(pending_scrubs=lambda: ["h"], poll=lambda handle: None, scrub=lambda handle, _: scrubbed.append(handle) or True)
    core = SimpleNamespace(leftovers_done=False, flights={}, chatting={}, unmigrated={}, pulled={"alpha"}, state=tmp_path,
                           engine=lambda name: SimpleNamespace(agent=agent), log=lambda text: None)
    jobs.scrub_leftovers(core)
    assert not scrubbed and not core.leftovers_done


def test_a_step_that_looks_at_who_runs_on_a_branch_passes_over_a_journal_that_cannot_be_read(world):
    found = world(core=False)
    Journal("alpha", 1, found.state).append({"step": "nothing", "result": "ok", "source": "engine"})
    damage(found)
    assert run.branch_users(found.engine("alpha"), "feat/x") == []


def asked_of(found, repository, number):
    """An open question in the journal of the task."""
    Journal(repository, number, found.state).append(
        {"asked": "owner", "token": "t", "options": {"go": "worker"}, "source": "engine"})


def test_the_pages_answer_and_show_the_damaged_task_as_standing(world):
    found = world(core=False)
    Journal("alpha", 1, found.state).append({"step": "nothing", "result": "ok", "source": "engine"})
    damage(found)
    asked_of(found, "beta", 2)
    server = SimpleNamespace(daemon=found.daemon, loaded=found.loaded)

    status, rows = api.get_tasks(server, {"view": "page"}, {}, b"")
    rows = {row["ref"]: row for row in rows}
    assert status == 200 and "beta#2" in rows
    damaged = rows["alpha#1"]
    assert (damaged["state"], damaged["step"], damaged["kind"]) == ("waiting", "waits: its journal cannot be read", "now")
    assert str(Journal("alpha", 1, found.state).path) in damaged["last_output"]

    status, items = api.get_inbox(server, {}, {}, b"")
    assert status == 200 and {item["ref"] for item in items} >= {"beta#2"}
    assert api.get_queue(server, {}, {}, b"")[0] == 200
    status, error = api.get_task(server, {"ref": "alpha%231"}, {}, b"")
    assert status == 500 and str(Journal("alpha", 1, found.state).path) in error["error"]


def test_the_list_of_the_delivered_passes_over_a_journal_that_cannot_be_read(tmp_path):
    broken(tmp_path)
    assert daemon.done_rows(core_of(tmp_path).cache["alpha"].loaded, tmp_path / "state", {}, datetime.now(timezone.utc)) == []
    broken(tmp_path / "state")
    assert daemon.done_rows(core_of(tmp_path).cache["alpha"].loaded, tmp_path / "state", {}, datetime.now(timezone.utc)) == []


def test_the_findings_of_a_repair_are_read_beside_a_journal_that_cannot_be_read(tmp_path):
    broken(tmp_path)
    Journal("alpha", 2, tmp_path).append({"finding": {}, "repair": "x"})
    assert [journal.path.stem for journal, _ in findings.repair_journals(SimpleNamespace(repository="alpha", state=tmp_path))] == ["2"]


def test_the_notice_of_newer_runs_stays_while_a_journal_cannot_be_read(tmp_path):
    broken(tmp_path)
    notice = Journal("alpha", 0, tmp_path)
    notice.append({"asked": run.NEWER_RUNS, "token": run.NEWER_RUNS_TOKEN, "options": {}, "source": "daemon"})
    before = notice.read()
    daemon.close_newer(SimpleNamespace(repository="alpha", state=tmp_path))
    assert notice.read() == before


def test_the_pages_read_from_a_replica_that_cannot_be_read_when_no_newest_journal_can_be_told(tmp_path):
    broken(tmp_path)
    found = [roots.Physical(machine, "alpha", "1", tmp_path) for machine in ("one", "two")]
    assert roots.listed_from(tmp_path, "alpha#1", found, None, "hub") == found[0]


def notices_of_damage(found):
    """The open inbox entries of journal 0 of alpha about a journal that cannot be read."""
    status, items = api.get_inbox(SimpleNamespace(daemon=found.daemon, loaded=found.loaded), {}, {}, b"")
    assert status == 200
    return [item for item in items if item["ref"] == "alpha#0" and "journal" in item["step"]]


def test_the_notice_closes_when_the_journal_can_be_read_again(world):
    found, damaged = in_work_then_damaged(world)
    path = Journal("alpha", 1, found.state).path
    found.start_core()
    turns(found)
    found.kill_core()
    found.start_core()      # told once, also across a restart
    turns(found)
    [notice] = notices_of_damage(found)
    assert "alpha#1" in notice["step"] and str(path) in str(notice) and notice["options"] == ["seen"]

    path.write_bytes(damaged.replace(b"{damaged\n", b""))
    turns(found, 2)
    assert notices_of_damage(found) == []


def test_a_notice_answered_as_seen_is_not_told_again_until_the_journal_is_damaged_anew(tmp_path):
    journal = broken(tmp_path)
    damaged = journal.path.read_bytes()
    notice = Journal("alpha", 0, tmp_path)

    def look():
        unread = {"1": ("alpha#1", journal.path, why)} if (why := journal.unreadable()) else {}
        return notices.unreadable_journals("alpha", tmp_path, unread, "core", 1, lambda text: None)

    assert look() and not look()
    [ask] = inbox.open_asks(notice.read())
    notice.append(inbox.closing_step(ask, "owner", "seen"))
    assert not look() and inbox.open_asks(notice.read()) == []
    journal.path.write_bytes(damaged.replace(b"{damaged\n", b""))
    assert look()
    journal.path.write_bytes(damaged)
    assert look() and len(inbox.open_asks(notice.read())) == 1


def test_a_journal_notice_is_opened_once_and_closed_when_the_file_is_read():
    asked = {"asked": "x", "token": "journal:1"}
    assert notice_changes([], ["1"]) == (["journal:1"], [])
    assert notice_changes([asked], ["1"]) == ([], [])
    assert notice_changes([asked, {"step": "x", "token": "journal:1", "result": "seen"}], ["1"]) == ([], [])
    assert notice_changes([asked], []) == ([], [asked])
    assert notice_changes([asked, {"step": "x", "token": "journal:1", "result": "readable"}], ["1"]) == (["journal:1"], [])
    assert notice_changes([{"asked": "x", "token": "other"}], []) == ([], [])


@pytest.fixture
def beside(tmp_path, monkeypatch):
    """An engine of alpha with workflow `w`, and the damaged journal of alpha#1."""
    monkeypatch.setattr(refs, "of_name", lambda loaded, repository, name: refs.Ref(repository, "w", name, ""))
    broken(tmp_path)
    loaded = SimpleNamespace(workflow_value=lambda repository, workflow, key, default=None: "task" if key == "works_on" else default,
                             value=lambda key: 1)
    return SimpleNamespace(repository="alpha", state=tmp_path, loaded=loaded, git=SimpleNamespace(contains=lambda *_: True))


def test_the_findings_of_a_command_are_found_beside_a_journal_that_cannot_be_read(beside):
    Journal("alpha", 2, beside.state).append({"finding": {}})
    assert [(ref.id, version) for ref, version in findings.of_command(beside, "w", None)] == [("2", "1")]


def test_a_finding_is_compared_with_the_others_beside_a_journal_that_cannot_be_read(beside):
    record = {"location": "a.py:1", "seen": "s", "why": "w", "status": "unverified"}
    Journal("alpha", 2, beside.state).append({"finding": record, "place": "here"})
    place = SimpleNamespace(file="a.py", key=lambda: "here")
    assert [known.reference for known in findings.covering(beside, "w", refs.Ref("alpha", "w", "3", ""), place)] == ["2"]


def test_a_finding_whose_own_journal_cannot_be_read_is_there_already(beside, monkeypatch):
    monkeypatch.setattr(findings, "workflow_of", lambda *_: "w")
    monkeypatch.setattr(refs, "of_name", lambda loaded, repository, name: refs.Ref(repository, "w", "1", ""))
    path = Journal("alpha", 1, beside.state).path
    before = path.read_bytes()
    ref, entered = findings.enter(beside, findings.make("a.py:1", "s", "w"), again=True)
    assert (ref.id, entered, path.read_bytes()) == ("1", False, before)


def test_the_tasks_in_an_epic_branch_are_told_beside_a_journal_that_cannot_be_read(beside, monkeypatch):
    monkeypatch.setattr(epics, "flow_of", lambda engine: SimpleNamespace(tags=lambda step: {"delivers"}))
    Journal("alpha", 2, beside.state).append({"step": "merge", "result": "ok", "data": {"target": "epic", "merged": "c"}})
    assert epics.members_in(beside, "epic", "head", False) == (2,)


def test_a_member_of_an_epic_whose_journal_cannot_be_read_is_not_taken_as_delivered(beside, monkeypatch):
    monkeypatch.setattr(epics, "flow_of", lambda engine: SimpleNamespace(tags=lambda step: {"delivers"}))
    route = epics.Route(beside, refs.Ref("alpha", "w", "2", ""), "7", ("main", "epic"), (1, 2), False)
    assert not route.delivered(1) and not route.done(1)


def test_the_remainders_of_an_epic_are_told_beside_a_journal_that_cannot_be_read(beside, monkeypatch):
    monkeypatch.setattr(remainders, "workflow_of", lambda *_: "w")
    Journal("alpha", 2, beside.state).append({"remainder": {"text": "t", "task": 5, "epic": "7"}})
    assert [found.task for found in remainders.pending(beside, {5})] == [5]


def test_the_comments_of_a_pr_wait_while_a_journal_of_it_cannot_be_read(beside, monkeypatch):
    monkeypatch.setattr(works_on, "of_name", refs.of_name)
    beside.loaded.workflow_value = lambda *_: "pr"
    beside.host = SimpleNamespace(me=lambda: "me")
    comment = SimpleNamespace(id="c", author="other", bot=False, updated="1")
    assert works_on.comments_needing_work(beside, 1, [SimpleNamespace(id="t", comments=[comment])]) == ()


def test_the_stop_of_a_providers_runs_reaches_the_tasks_beside_a_journal_that_cannot_be_read(tmp_path):
    broken(tmp_path)
    Journal("alpha", 2, tmp_path).append({"started": "work", "runs": "agent", "handle": "h", "model": "p:m"})
    engine = SimpleNamespace(state=tmp_path, loaded=SimpleNamespace(value=lambda key: 1))
    assert run.release_runs(engine, "p") == ["alpha#2"]


def test_the_weekly_report_answers_beside_a_journal_that_cannot_be_read(tmp_path):
    broken(tmp_path)
    assert api.weekly(core_of(tmp_path).cache["alpha"].loaded, tmp_path, {})[0] == 200


def test_the_running_tasks_are_listed_beside_a_journal_that_cannot_be_read(beside):
    assert cli.running_refs(beside.loaded, beside.state, {"alpha": beside}) == []


def test_no_epic_is_found_from_a_journal_that_cannot_be_read(beside, monkeypatch):
    monkeypatch.setattr(epics, "enabled", lambda engine: True)
    monkeypatch.setattr(epics, "journal_name", lambda engine, epic: ("w", epic))
    monkeypatch.setattr(epics, "flow_of", lambda engine: SimpleNamespace(tags=lambda step: set()))
    queue = SimpleNamespace(entries=[SimpleNamespace(kind="epic", epic=SimpleNamespace(id=id, state="open")) for id in ("1", "2")])
    found = works_on.epics_in_queue(beside, "w", None, queue)
    assert [ref.id for ref, _ in found] == ["2"]
