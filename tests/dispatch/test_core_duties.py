"""What the daemon's loop did (`Daemon.tick`) that stays: each duty by name, and that a turn of the core does it."""
from types import SimpleNamespace

from tests.dispatch.test_jobs import LOCAL, Now
from tests.dispatch.test_door import machine
from vataga.dispatch.application.ready import found
from vataga.engine import store
from vataga.engine.ports import Facts
from vataga.dispatch.adapters import facts, jobs, notices, serve
from vataga.engine import inbox, machine_check, run, runtimes, stands
from vataga.engine.journal import Journal

# `Daemon.tick`'s duty -> who does it in the core: `(owner, name)`, called by a turn of a core that serves alone.
# Left out, as they are the loop itself: the clock jump check (the core's due times are of the clock, so what a sleep passed
# is due), the poll's duration log, the kick of the sleeping loop.
DUTIES = {
    "reload": (serve.Core, "look_at_settings"),
    "migrate": (serve.Core, "migrate"),
    "connect_notifier, fleet.tick, notify_owner, update_code": (serve.Core, "tend_door"),
    "read_adapter_events, watch_agents": (serve.Core, "watch_runs"),
    "read_wakes, read_hooks": (serve.Core, "read_events"),
    "poll": (serve.Core, "run_passes"),
    "poll: the reads a step waits for": (serve.Core, "read_what_is_waited_for"),
    "poll: check_machine, notice_machine": (serve.Core, "check_machines"),
    "poll: look_at_code": (serve.Core, "look_at_code"),
    "close_newer": (jobs.daemon, "close_newer"),
    "recheck_writes": (serve.Core, "recheck_writes"),
    "notice_writes": (serve.Core, "notice_writes"),
    "keep_needs": (jobs, "keep_needs"),
    "tend_models": (runtimes, "tend_all"),
    "reconcile_stands": (stands, "tend"),
    "watch_agents: scrub_leftovers": (jobs, "scrub_leftovers"),
    "watch_agents: finish_stops, release_rounds": (serve.Core, "finish_rounds"),
    "flush_waiting_chats": (serve.Core, "flush_chats"),
    "wake_all (the safety sweep)": (serve.Core, "sweep"),
    "try_again, dispatch, record finished runs while paused": (serve.Core, "dispatch"),
    "harvest": (serve.Core, "harvest"),
    "watch_repairs": (serve.Core, "watch_repairs"),
    "watch_idle": (serve.Core, "watch_idle_queues"),
    "watch_holds": (serve.Core, "watch_holds"),
    "watch_rules_waits": (serve.Core, "watch_rules_waits"),
    "show_problems": (serve.Core, "show_problems"),
    "poll: save_facts": (facts, "record"),
    "poll: read_queue": (facts, "record_queue"),
}


def a_core(tmp_path, monkeypatch, *, engine_extra="", **options):
    file = machine(tmp_path)
    engine = tmp_path / "engine.toml"
    engine.write_text(engine.read_text() + '[queue]\nmode = "always"\n' + engine_extra)
    said = []
    agent = SimpleNamespace(pending_scrubs=lambda: [], poll=lambda handle: "finished", scrub=lambda handle, hidden: True)
    monkeypatch.setattr(run, "settle_legacy", lambda engine: None)
    core = serve.Core(file, state=tmp_path / "state", pool=Now(), log=said.append, checkout=SimpleNamespace(head=lambda: None),
                      connect=lambda loaded, repository: SimpleNamespace(loaded=loaded, repository=repository, agent=agent, command=None,
                                                                         state=tmp_path / "state"), **options)
    core.said = said
    return core


def test_every_duty_of_the_loop_that_stays_is_done_by_the_core(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch, engine_extra=LOCAL)
    done = set()
    for duty, (owner, name) in DUTIES.items():
        real = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *args, duty=duty, **kw: done.add(duty))
        assert callable(real), duty
    core.start()
    core.work()
    assert set(DUTIES) - done == {"poll: save_facts", "poll: read_queue"}, "every duty but those a finished pass does"
    core.record_facts(SimpleNamespace(repository="a"), set())
    core.keep_queue("a", SimpleNamespace(tree=None))
    assert set(DUTIES) == done


def test_a_pass_reads_no_task_whose_kept_facts_say_it_is_closed(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.start()
    found(core.store, "a", [("a#1", "task", True), ("a#2", "task", True)], 0)
    closed, open_ = (Facts(task=None, head=None, base="main", pr=None, checks="none", closed=is_closed) for is_closed in (True, False))
    facts.save(core.state, {"a#1": store.Entry(closed, None, 1.0), "a#2": store.Entry(open_, None, 1.0)})
    asked = []
    monkeypatch.setattr(facts, "record", lambda state, engine, refs, now, log: asked.extend(ref.text() for ref in refs))
    core.record_facts(SimpleNamespace(repository="a"), set())
    assert asked == ["a#2"]


# ---- the machine's causes: a repository takes nothing while there is one

def causes_of(found):
    return lambda loaded, repository, state, now: list(found.get(repository, []))


def open_tokens(core, repository):
    return [ask["token"] for ask in inbox.open_asks(Journal(repository, 0, core.state).read())]


def test_a_repository_takes_no_task_while_the_machine_is_not_ready_and_the_owner_is_told_once(tmp_path, monkeypatch):
    found = {"a": [machine_check.Cause("disk:state", "the disk is full")]}
    core = a_core(tmp_path, monkeypatch, machine_check=causes_of(found))
    core.check_machines(0)
    assert not core.may_start("a") and core.may_start("b")
    core.check_machines(core.value("daemon.poll_interval"))
    assert open_tokens(core, "a") == ["machine:disk:state"]
    found.clear()
    core.check_machines(2 * core.value("daemon.poll_interval"))
    assert core.may_start("a") and open_tokens(core, "a") == []


def test_the_machine_is_not_checked_again_before_the_poll_interval(tmp_path, monkeypatch):
    asked = []
    core = a_core(tmp_path, monkeypatch, machine_check=lambda loaded, repository, state, now: asked.append(repository) or [])
    core.check_machines(0)
    core.check_machines(core.value("daemon.poll_interval") - 1)
    assert asked == ["a", "b"]


def test_a_check_that_fails_stops_nothing(tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("no probe")

    core = a_core(tmp_path, monkeypatch, machine_check=broken)
    core.check_machines(0)
    assert core.may_start("a") and any("not checked" in line for line in core.said)


class Refused(Exception):
    status = 401


def test_a_tracker_that_refuses_the_token_stops_its_repository(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch, machine_check=causes_of({}))
    core.note_token("a", Refused("no"))
    assert not core.may_start("a") and core.may_start("b")
    core.check_machines(0)          # the next check is before the next pass, which says it again when it is still so
    assert core.may_start("a")


def test_a_failure_that_is_no_refused_token_stops_nothing(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    core.note_token("a", RuntimeError("timed out"))
    assert core.may_start("a")


# ---- the needs of the machine

NEED = '[[machine.needs]]\nname = "tool"\ncheck = "command"\ncommand = ["false"]\nfix = "true"\n'


def test_the_needs_of_the_machine_are_mended_and_the_tasks_that_waited_are_woken(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    kept, woken = [], []
    monkeypatch.setattr(machine_check, "needs", lambda loaded: [SimpleNamespace(name="tool", every=60, check="command")])
    monkeypatch.setattr(machine_check, "hold", lambda state, names: kept.append(set(names)))
    monkeypatch.setattr(core.keeper, "due", lambda needs, store, in_use, now: list(needs))
    monkeypatch.setattr(core.keeper, "keep", lambda due, known, machine, store, now, commit: {"a#1"})
    monkeypatch.setattr(jobs.daemon, "wake", lambda state, reference, loaded: woken.append(reference))
    jobs.keep_needs(core, {}, 0)
    assert kept == [{"tool"}] and woken == ["a#1"], "held until it is looked at, then its tasks are woken"


def test_a_check_of_the_needs_that_fails_holds_nothing(tmp_path, monkeypatch):
    core = a_core(tmp_path, monkeypatch)
    kept = []

    def broken(*args):
        raise RuntimeError("no store")

    monkeypatch.setattr(machine_check, "needs", lambda loaded: [SimpleNamespace(name="tool", every=60, check="command")])
    monkeypatch.setattr(machine_check, "hold", lambda state, names: kept.append(set(names)))
    monkeypatch.setattr(core.keeper, "due", lambda needs, store, in_use, now: list(needs))
    monkeypatch.setattr(core.keeper, "keep", broken)
    jobs.keep_needs(core, {}, 0)
    assert kept[-1] == set() and any("needs" in line for line in core.said)
