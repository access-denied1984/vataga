"""A journal that cannot be read holds back its own task and no other (#1529)."""
from types import SimpleNamespace

import pytest

from tests.dispatch.unstarted_core import core_of
from tests.product.update_world import UpdateWorld
from vataga.dispatch.adapters import jobs, notices
from vataga.dispatch.application.ready import record_event
from vataga.engine import daemon, refs, run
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
