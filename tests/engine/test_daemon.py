"""`engine daemon`: the queue, the changes that wake one task, the modes, and the give-up after N failures of one step.

The outside is fakes (a tracker with a task list, an agent whose processes the test ends); the steps are a script that
writes the journal the way `run.step` does; the journal is a real one in a temporary folder.
"""
from vataga import shipped
import fcntl
import json
import itertools
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine.numbered import Numbered, read_queue
from tests.engine.older_scheme import pin_older
from tests.engine import test_run
from tests.engine.pr_comments_trim import trimmed
from tests.engine.test_command_node import table
from vataga import cli
from vataga.accounts import endpoint
from vataga.common import versions
from vataga.engine import api, chat, daemon, inbox, isolation, pin, problems, processes, providers, queue_tree, refs, run, settings, store, works_on
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.agent import FINISHED, RUNNING, UNKNOWN
from vataga.engine.decisions import End, Wait, Step
from vataga.engine.fleet import runner
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref
from vataga.engine.ports import Facts, Pr, QueueEntry, Task
from vataga.engine.run import Outcome

REPOSITORY = "demo"
REF1 = Ref(REPOSITORY, "task", "1", "")


class Inline:
    """A pool that runs a step at once, in the caller."""

    def submit(self, function, *args):
        from concurrent.futures import Future
        future = Future()
        try:
            future.set_result(function(*args))
        except BaseException as error:      # the future carries it, as a thread pool's does
            future.set_exception(error)
        return future


class Held:
    """A pool that keeps each step running until the test lets it end."""

    def __init__(self):
        self.waiting = []

    def submit(self, function, *args):
        from concurrent.futures import Future
        future = Future()
        self.waiting.append((future, function, args))
        return future

    def release(self):
        waiting, self.waiting = self.waiting, []
        for future, function, args in waiting:
            future.set_result(function(*args))


class FakeCheckout:
    """The checkout the daemon runs from: its commit, and an update that may be refused."""

    def __init__(self, head="c1", heads=None):
        self.commit, self.refused, self.updates = head, None, []
        self.heads = heads if heads is not None else {}

    def head(self):
        return self.commit

    def resolve(self, remote, ref):
        if ref not in self.heads:
            raise daemon.CannotUpdate(f"{remote} has no branch or tag {ref}")
        return self.heads[ref]

    def update(self, remote, base):
        self.updates.append((remote, base))
        if self.refused:
            raise daemon.CannotUpdate(self.refused)


class FakeAgent:
    def __init__(self):
        self.state, self.stops, self.answers = {}, [], {}
        self.scrubs, self.scrubbing, self.pending = [], True, []

    def poll(self, handle):
        return self.state.get(handle, UNKNOWN)

    def stop(self, handle, force=False):
        """What `stop` answers is the test's: `answers[handle]` (a list, the last one stays), `gone` by default; every call is kept."""
        self.stops.append((handle, force))
        answers = self.answers.get(handle, ["gone"])
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def scrub(self, handle, hidden=None):
        """True when the folder of `handle` is scrubbed: `scrubbing` is False until the test lets it; every call is kept."""
        self.scrubs.append((handle, hidden))
        return self.scrubbing

    def pending_scrubs(self):
        return list(self.pending)


class FakeTracker(Numbered):
    def __init__(self):
        self.tasks = {}                 # number -> Task
        self.blocks = {}                # number -> the numbers that block it
        self.members = {}               # epic number -> the numbers of its tasks

    def add(self, number, status="queue", state="open"):
        self.tasks[number] = Task(number, f"task {number}", state, status, f"https://t/{number}", "")

    def task(self, number):
        return self.tasks[number]

    def queue_candidates(self):
        return [t for t in self.tasks.values() if t.state == "open" and t.status == "queue"]

    def blockers(self, number):
        return [b for b in self.blocks.get(number, []) if self.tasks[b].state == "open"]

    def epic_tasks(self, number):
        return self.members.get(number, [])

    def mentions(self, me, since):
        return []


class FakeHost:
    heads = {}                          # branch -> head, for the branches a test moves

    def pr_for_branch(self, branch): return None
    def branch_head(self, branch): return self.heads.get(branch)
    def default_branch(self): return "main"
    def me(self): return "me"
    def checks(self, head): return "none"
    def open_prs(self): return []
    def me(self): return "me"
    def threads(self, pr): return []


class FakeGit:
    ahead = 0

    def folder(self, number, n=1): return f"/work/sp-{number}"
    def base_ahead(self, branch, base=None, *_): return self.ahead
    def fork_point(self, base, head): return "fork"
    def clean_merge(self, commit, first, second): return False
    def commit(self, branch): return None
    def local_head(self, branch): return self.branch_head(branch, "local")
    def branch_head(self, branch, where): return None
    def unpushed(self, branch): return False
    def holds(self, commit): return True
    def text_at(self, rev, path): return None
    def conflict(self, branch): return False
    def commits_ahead(self, branch, base=None, base_from="remote"): return None


class Machine:
    """A temporary machine: its machine.toml, its engine.toml, the daemon's state and the world the fakes share."""

    def __init__(self, root, engine_toml=""):
        self.root, self.state = root, root / "state"
        self.machine = root / "machine.toml"
        self.machine.write_text("")
        self.engine_file = root / "engine.toml"
        self.set(engine_toml)
        self.tracker, self.agent, self.host, self.git = FakeTracker(), FakeAgent(), FakeHost(), FakeGit()
        self.calls, self.time = [], 1000.0
        self.clock_now = datetime(2026, 12, 4, 12, 0)
        self.behaviour = self.script
        self.refs, self.by_ref = [], None       # the references stepped; a behaviour of the whole reference, when a test has one
        self.engines = []                       # the engine each step was given

    def set(self, text):
        self.engine_file.write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nengine = "new"\ntracker = "github:acme/demo"\n' + text)
        stamp = os.stat(self.engine_file).st_mtime_ns + 10 ** 9      # a rewrite within one clock tick still shows
        os.utime(self.engine_file, ns=(stamp, stamp))

    def connect(self, loaded, repository):
        return run.Engine(loaded, repository, self.tracker, self.host, self.git, self.agent, state=self.state)

    def step(self, engine, ref):
        number = int(ref.id)
        self.calls.append(number)
        self.refs.append(ref.text())
        self.engines.append(engine)
        return self.by_ref(engine, ref) if self.by_ref else self.behaviour(engine, number)

    def script(self, engine, number):
        """A task: a worker agent starts, runs, is recorded `done`; then the owner is waited for."""
        journal = Journal(engine.repository, number, engine.state)
        entries = journal.read()
        begun = run.unfinished(entries)
        if ("worker", "") in begun:
            handle = begun[("worker", "")][-1]["handle"]
            if self.agent.poll(handle) == RUNNING:
                return Outcome(Wait("worker"), None, f"agent {handle} is running")
            journal.append({"step": "worker", "result": "done", "head": "h1", "source": "role"})
            return Outcome(Step("worker"), "done")
        if any(e.get("step") == "worker" for e in entries):
            return Outcome(Wait("owner yes on merge"))
        handle = f"agent-{number}"
        journal.append({"started": "worker", "handle": handle, "source": "engine"})
        self.agent.state[handle] = RUNNING
        return Outcome(Step("worker"), "started")

    def daemon(self, **options):
        options.setdefault("pool", Inline())
        options.setdefault("needs_pool", Inline())
        found = daemon.Daemon(self.machine, state=self.state, connect=self.connect, step=self.step,
                              clock=lambda: self.time, now=lambda: self.clock_now, log=lambda text: None, **options)
        return found

    def core(self, cached=False):
        """The core over this machine; one `tick` is one turn of it, as one `tick` of `daemon()` was one of the loop."""
        from tests.product.core_driver import over_machine
        return over_machine(self, turns=1, cached=cached)

    def journal(self, number):
        return Journal(REPOSITORY, number, self.state)

    def finish(self, number):
        self.agent.state[f"agent-{number}"] = FINISHED


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Machine(tmp_path, "[queue]\nparallel = 1\n")


# ---- the queue: parallel

def test_two_queued_tasks_with_parallel_one_the_second_starts_after_the_first_ends(machine):
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.core()
    found.tick()
    assert machine.calls == [1]                     # the first one runs; the second waits for the slot
    found.tick()
    found.tick()
    assert machine.calls == [1]
    machine.finish(1)
    found.tick()                                    # the agent exit wakes task 1: it is recorded, then it waits for the owner
    found.tick()
    found.tick()
    assert machine.calls == [1, 1, 1, 2]            # task 1 left the slot: task 2 starts
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["worker"]


def test_parallel_two_starts_both_at_once(machine):
    machine.set("[queue]\nparallel = 2\n")
    machine.tracker.add(1)
    machine.tracker.add(2)
    machine.tracker.add(3)
    machine.core().tick()
    assert machine.calls == [1, 2]


def test_the_queue_goes_in_the_owners_order(machine):
    machine.set('[queue]\nparallel = 1\norder = ["demo#3", "demo#1"]\n')
    for number in (1, 2, 3):
        machine.tracker.add(number)
    found = machine.core()
    found.tick()
    assert machine.calls == [3]
    machine.finish(3)
    for _ in range(3):
        found.tick()
    assert machine.calls[-1] == 1


def test_a_task_already_begun_goes_before_a_queued_one_whatever_the_order(machine):
    machine.set("[queue]\nparallel = 1\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.core()
    found.tick()                                    # task 1 runs
    machine.finish(1)
    machine.set('[queue]\nparallel = 1\norder = ["demo#2", "demo#1"]\n')
    found.tick()
    found.tick()
    found.tick()
    assert machine.calls[:3] == [1, 1, 1]           # it is finished before the owner's first queued one is started
    assert machine.calls[3] == 2


def test_a_task_woken_by_its_own_event_goes_before_those_a_sweep_woke(machine):
    machine.set("[queue]\nparallel = 2\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.core()
    found.tick()                                    # both workers run
    machine.finish(1)
    found.tick()                                    # task 1 is recorded and waits for the owner
    machine.set('[queue]\nparallel = 1\norder = ["demo#1", "demo#2"]\n')     # a settings change wakes every task
    machine.finish(2)                               # and the agent of task 2 exits
    del machine.calls[:]
    found.tick()
    assert machine.calls[0] == 2                    # its result is recorded first, not after the owner's earlier idle task


def test_after_a_restart_a_task_asking_the_owner_goes_after_one_that_can_move(machine):
    machine.set("[queue]\nparallel = 2\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.core()
    found.tick()                                    # both workers run
    machine.finish(1)
    found.tick()                                    # task 1 is recorded and asks the owner, as the engine journals it
    machine.journal(1).append({"asked": "owner yes on merge", "options": ["yes", "no", "stop"], "head": "h1", "source": "engine"})
    machine.finish(2)                               # the agent of task 2 exits while the daemon restarts
    machine.set('[queue]\nparallel = 1\norder = ["demo#1", "demo#2"]\n')
    del machine.calls[:]
    machine.core().tick()                         # a restart wakes every task with the same reason
    assert machine.calls[0] == 2


# ---- a start: the results of finished runs are recorded before the queue is read

def asked_queue(machine):
    """The tracker's `queue` notes, with the calls so far, when it is read."""
    reads = []
    queue = machine.tracker.queue
    machine.tracker.queue = lambda: reads.append(list(machine.calls)) or queue()
    return reads


def test_a_start_records_the_result_of_a_finished_run_before_the_queue_is_read(machine):
    machine.tracker.add(1)
    machine.daemon().tick()                         # the worker of task 1 runs
    machine.finish(1)                               # and ends while no daemon runs
    reads = asked_queue(machine)
    found = machine.daemon()
    found.record_first()
    assert [e["step"] for e in machine.journal(1).read() if e.get("result") == "done"] == ["worker"]
    assert reads == []                              # recorded, and the tracker not asked yet
    found.tick()
    assert reads                                    # the poll reads the queue after


def test_a_start_records_more_finished_runs_than_free_slots(machine):
    machine.set("[queue]\nparallel = 3\n")
    for number in (1, 2, 3):
        machine.tracker.add(number)
    machine.daemon().tick()
    for number in (1, 2, 3):
        machine.finish(number)
    machine.set("[queue]\nparallel = 1\n")
    reads = asked_queue(machine)
    machine.daemon().record_first()
    assert [number for number in (1, 2, 3) if any(e.get("result") == "done" for e in machine.journal(number).read())] == [1, 2, 3]
    assert reads == []


def test_a_start_starts_nothing_before_the_queue_is_read(machine):
    machine.set("[queue]\nparallel = 2\n")
    for number in (1, 2):
        machine.tracker.add(number)
    machine.daemon().tick()
    machine.finish(1)                               # task 2's worker still runs: its run is no work
    starts, steps = list(machine.agent.state), len(machine.engines)
    found = machine.daemon()
    found.record_first()
    assert len(machine.engines) == steps + 1        # one step, task 1's recording
    assert all(engine.hold for engine in machine.engines[steps:])   # it records and begins nothing
    assert list(machine.agent.state) == starts      # no new agent run was started
    assert any(e.get("result") == "done" for e in machine.journal(1).read())


def test_a_start_waits_for_a_recording_step_that_takes_long(machine, monkeypatch):
    machine.tracker.add(1)
    machine.daemon().tick()
    machine.finish(1)
    pool, polls = Held(), []
    reads = asked_queue(machine)
    real = daemon.wait

    def slow(futures, timeout=None, return_when=None):
        polls.append(len(pool.waiting))
        if len(polls) == 3:                         # the step ends only at the third poll of the loop
            pool.release()
        return real(futures, timeout=0, return_when=return_when)
    monkeypatch.setattr(daemon, "wait", slow)
    found = machine.daemon(pool=pool)
    found.record_first()
    assert len(polls) >= 3
    assert [e["step"] for e in machine.journal(1).read() if e.get("result") == "done"] == ["worker"]
    assert reads == []


def test_a_start_waits_for_a_recording_step_through_more_polls_than_the_step_guard(machine, monkeypatch):
    machine.tracker.add(1)
    machine.daemon().tick()
    machine.finish(1)
    pool, polls = Held(), []
    monkeypatch.setattr(daemon, "STEPS_AT_MOST", 5)

    def slow(futures, timeout=None, return_when=None):
        polls.append(1)
        if len(polls) == daemon.STEPS_AT_MOST * 3:  # a wait is no step: the deadline alone bounds it
            pool.release()
        return real(futures, timeout=0, return_when=return_when)
    real = daemon.wait
    monkeypatch.setattr(daemon, "wait", slow)
    machine.daemon(pool=pool).record_first()
    assert [e["step"] for e in machine.journal(1).read() if e.get("result") == "done"] == ["worker"]


def test_a_start_waits_for_no_run_that_goes_on(machine):
    machine.tracker.add(1)
    machine.daemon().tick()                         # its worker runs
    found = machine.daemon()
    found.record_first()                            # nothing is finished: nothing to record, no step
    assert machine.calls == [1] and found.woken == {"demo#1": "unfinished"}


def test_start_record_wait_zero_records_nothing_first(machine):
    machine.set("[queue]\nparallel = 1\n[daemon]\nstart_record_wait = 0\n")
    machine.tracker.add(1)
    machine.daemon().tick()
    machine.finish(1)
    machine.daemon().record_first()
    assert not any(e.get("result") == "done" for e in machine.journal(1).read())


def test_a_task_is_known_at_a_start_from_its_journal_and_no_tracker_read(machine):
    machine.tracker.add(1)
    machine.daemon().tick()
    reads = asked_queue(machine)
    found = machine.daemon()
    found.add_unfinished()
    assert list(found.known) == ["demo#1"] and found.woken == {"demo#1": "unfinished"} and reads == []


def test_a_task_with_no_started_step_is_not_added_at_a_start(machine):
    machine.tracker.add(1)
    machine.journal(1).append({"step": "take task", "result": "ok", "source": "engine"})
    found = machine.daemon()
    found.add_unfinished()
    assert found.known == {}


def test_the_classes_of_a_pass(machine):
    machine.set("[queue]\nparallel = 3\n")
    for number in (1, 2, 3, 4):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()                                    # the workers of tasks 1, 2 and 3 run; task 4 waits for a slot
    machine.finish(1)
    machine.finish(2)
    entries = {n: machine.journal(n).read() for n in (1, 2, 3, 4)}
    machine.journal(2).append({"step": "worker", "result": "done", "head": "h1", "source": "role"})
    machine.journal(2).append({"asked": "owner yes on merge", "options": ["yes"], "head": "h1", "source": "engine"})
    entries[2] = machine.journal(2).read()
    classes = {n: found.work_class(f"demo#{n}", entries[n]) for n in (1, 2, 3, 4)}
    assert classes == {1: 0, 2: 2, 3: 1, 4: 3}      # a finished run; the owner is asked; its run goes on; not begun


def test_a_task_with_a_finished_run_goes_before_a_task_that_asks_the_owner_and_one_not_begun(machine):
    machine.set("[queue]\nparallel = 3\n")
    for number in (1, 2, 3):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()
    machine.finish(3)
    machine.journal(1).append({"step": "worker", "result": "done", "head": "h1", "source": "role"})
    machine.journal(1).append({"asked": "owner yes on merge", "options": ["yes"], "head": "h1", "source": "engine"})
    machine.journal(2).append({"step": "worker", "result": "done", "head": "h1", "source": "role"})
    place = daemon.rank([], ["demo#1", "demo#2", "demo#3"])
    found.wake_all(daemon.SWEEPS[1])                # a sweep wakes every task, as a restart does
    keys = {n: found.sort_key(f"demo#{n}", machine.journal(n).read(), place) for n in (1, 2, 3)}
    assert sorted(keys, key=keys.get) == [3, 2, 1]


def test_queued_chat_messages_wait_for_the_first_poll(machine, monkeypatch):
    sent = []
    found = machine.daemon()
    monkeypatch.setattr(found, "flush_chats", lambda sending_only=False: sent.append(sending_only))
    found.record_first()
    assert sent == [True]                           # at the start only the turns that began before
    found.tick()
    assert sent == [True, False]                    # the poll was made: the queued ones are sent now
    found.tick()
    assert sent == [True, False]


# ---- the queue: modes

def test_pause_starts_nothing_new(machine):
    machine.set('[queue]\nmode = "pause"\n')
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    found.tick()
    assert machine.calls == []
    machine.set('[queue]\nmode = "always"\n')
    from tests.product.core_driver import pull
    pull(machine.root, REPOSITORY)
    found.reload()
    found.tick()
    assert machine.calls == [1]


def test_pause_lets_a_running_task_finish_its_step_and_no_more(machine):
    machine.tracker.add(1)
    found = machine.core()
    found.tick()                                    # the worker agent runs
    machine.set('[queue]\nmode = "pause"\n')
    from tests.product.core_driver import pull
    pull(machine.root, REPOSITORY)
    found.reload()
    found.tick()
    assert machine.calls == [1]                     # the settings changed; the agent runs on, nothing is touched
    machine.finish(1)
    found.tick()
    assert machine.calls == [1, 1]                  # its step is finished and recorded ...
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["worker"]
    found.tick()
    assert machine.calls == [1, 1]                  # ... and the next step is not begun
    machine.set('[queue]\nmode = "always"\n')
    pull(machine.root, REPOSITORY)
    found.reload()
    found.tick()
    assert machine.calls == [1, 1, 1]


@pytest.mark.parametrize("hour, started", [(23, True), (3, True), (12, False)])
def test_schedule_starts_work_only_inside_a_window(machine, hour, started):
    machine.set('[queue]\nmode = "schedule"\nschedule = ["22:00-07:00"]\n')
    machine.time = datetime(2026, 12, 4, hour, 30).timestamp()
    machine.tracker.add(1)
    machine.core().tick()
    assert (machine.calls == [1]) is started


def test_a_schedule_window_must_be_hours_and_minutes(machine):
    machine.set('[queue]\nschedule = ["night"]\n')
    with pytest.raises(settings.SettingsError, match="schedule"):
        settings.load(None, machine.machine, shipped=shipped.DIR)


# ---- the changes that wake a task

def test_a_poll_wakes_only_the_task_that_changed(machine):
    machine.set("[queue]\nparallel = 3\n[daemon]\nsafety_interval = 100000000\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    machine.finish(2)
    found.tick()
    before = list(machine.calls)
    found.tick()
    assert machine.calls == before                  # nothing changed: no step
    machine.time += 10 ** 6
    found.tick()
    assert machine.calls == before                  # a poll that finds the same facts wakes nobody
    machine.tracker.add(2, status="blocked")        # task 2's status changes on GitHub
    machine.time += 10 ** 6
    found.tick()
    assert machine.calls == before + [2]


def test_a_base_that_moved_wakes_the_task(machine):
    machine.set("[queue]\nparallel = 3\n[daemon]\nsafety_interval = 100000000\n")
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    found.tick()
    before = list(machine.calls)
    machine.time += 10 ** 6
    found.tick()
    assert machine.calls == before                  # nothing moved
    machine.git.ahead = 1                           # the base got a commit the branch has not
    machine.time += 10 ** 6
    found.tick()
    assert machine.calls == before + [1]


def test_the_poll_waits_for_its_interval(machine):
    machine.set("[queue]\nparallel = 2\n[daemon]\npoll_interval = 60\n")
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    machine.tracker.add(2)
    machine.time += 59
    found.tick()
    assert machine.calls == [1]                     # the new task is not seen yet
    machine.time += 2
    found.tick()
    assert machine.calls == [1, 2]


def test_an_agent_that_exits_wakes_its_task(machine):
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    assert machine.calls == [1]
    machine.finish(1)
    found.tick()
    assert machine.calls[1] == 1 and machine.journal(1).read()[-1]["step"] == "worker"


def test_a_check_that_ends_wakes_its_task_once(machine):
    """Also one that ended before this daemon looked: nobody has to see it running."""
    machine.tracker.add(1)
    ends = {"old": RUNNING}
    connect = machine.connect
    machine.connect = lambda loaded, repository: replace(connect(loaded, repository),
                                                         command=SimpleNamespace(poll=lambda handle: ends.get(handle, UNKNOWN)))
    found = machine.daemon()
    found.tick()
    reference = f"{REPOSITORY}#1"
    machine.journal(1).append({"started": "checks", "handle": "old", "runs": "command", "source": "engine"})
    found.woken.clear()
    found.watch_agents()
    assert reference not in found.woken                             # it runs
    ends["old"] = FINISHED
    found.watch_agents()
    assert found.woken == {reference: "command finished"}
    found.woken.clear()
    found.watch_agents()
    assert found.woken == {}                                        # told once
    machine.journal(1).append({"started": "checks", "handle": "new", "runs": "command", "source": "engine"})
    ends["new"] = FINISHED
    found.watch_agents()
    assert found.woken == {reference: "command finished"}           # it ended between two looks


def test_an_inbox_answer_signals_the_daemon_which_wakes_that_task_only(machine):
    machine.set("[queue]\nparallel = 3\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    machine.finish(2)
    found.tick()
    before = list(machine.calls)
    daemon.wake(machine.state, f"{REPOSITORY}#2")
    found.tick()
    assert machine.calls == before + [2]
    found.tick()
    assert machine.calls == before + [2]            # the signal is used once


def test_a_changed_settings_file_wakes_the_tasks_with_the_new_settings(machine):
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    found.tick()
    before = len(machine.calls)
    machine.set("[queue]\nparallel = 5\n")
    found.tick()
    assert len(machine.calls) == before + 1 and found.loaded.value("queue.parallel") == 5


def test_broken_settings_keep_the_old_ones_and_are_logged(machine):
    machine.tracker.add(1)
    lines = []
    found = machine.daemon()
    found.log = lines.append
    found.tick()
    machine.set("[queue]\nparallel = 0\n")
    found.tick()
    assert found.loaded.value("queue.parallel") == 1 and any("parallel" in line for line in lines)


def test_the_safety_pass_wakes_every_task_after_its_interval(machine):
    machine.set("[queue]\nparallel = 2\n[daemon]\nsafety_interval = 600\n")
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    machine.finish(2)
    found.tick()
    before = list(machine.calls)
    machine.time += 599
    found.tick()
    assert machine.calls == before
    machine.time += 2
    found.tick()
    assert sorted(machine.calls[len(before):]) == [1, 2]


# ---- failing the same step again and again

def older_round(machine, number=1):
    pin_older(machine.journal(number), machine.daemon().loaded, REPOSITORY)


def failing(machine, kind):
    def behaviour(engine, number):
        journal = Journal(engine.repository, number, engine.state)
        journal.append({"started": "merge", "source": "engine"})
        if kind == "raise":
            raise OSError("GitHub is down")
        journal.append({"aborted": "merge", "reason": "the head moved", "source": "engine"})
        return Outcome(Step("merge"), None, "the head moved")
    machine.behaviour = behaviour


@pytest.mark.parametrize("kind", ["aborted", "raise"])
def test_the_same_step_failing_n_times_is_an_inbox_entry_not_a_retry_loop(machine, kind):
    machine.set("[daemon]\nfailures = 3\n")
    machine.tracker.add(1)
    older_round(machine)
    failing(machine, kind)
    found = machine.core()
    for _ in range(10):
        found.tick()
        machine.time += 61                          # a failed step is tried again at the next poll
    assert machine.calls == [1, 1, 1]
    asked = inbox.open_ask(machine.journal(1).read())
    assert asked["asked"] == "merge: gave up" and asked["source"] == "daemon" and asked["reason"]
    machine.time += 10 ** 6
    found.tick()                                    # not even a poll or a safety pass makes it try again
    assert machine.calls == [1, 1, 1]


def github_failing(machine, error):
    def behaviour(engine, number):
        journal = Journal(engine.repository, number, engine.state)
        journal.append({"started": "merge", "source": "engine"})
        raise error()
    machine.behaviour = behaviour


@pytest.mark.parametrize("reason", ["rate_limited", "transient"])
def test_a_transient_github_error_is_not_a_failure_that_asks_the_owner(machine, reason):
    from vataga.adapters.github.issues_transport import GitHubError
    machine.set("[daemon]\nfailures = 3\n")
    machine.tracker.add(1)
    github_failing(machine, lambda: GitHubError("GitHub: down", 503, reason))
    found = machine.core()
    for _ in range(10):
        found.tick()
        machine.time += 10 ** 5
    assert len(machine.calls) == 10
    assert inbox.open_ask(machine.journal(1).read()) is None
    assert daemon.failures(machine.journal(1).read(), "merge") == 0


def test_a_permanent_github_error_still_counts(machine):
    from vataga.adapters.github.issues_transport import GitHubError
    machine.set("[daemon]\nfailures = 3\n")
    machine.tracker.add(1)
    older_round(machine)
    github_failing(machine, lambda: GitHubError("GitHub: no", 403, "scope"))
    found = machine.core()
    for _ in range(10):
        found.tick()
        machine.time += 61
    assert machine.calls == [1, 1, 1]
    assert inbox.open_ask(machine.journal(1).read())["asked"] == "merge: gave up"


def test_a_rate_limited_step_waits_for_the_reset(machine):
    from vataga.adapters.github.issues_transport import GitHubError
    machine.tracker.add(1)
    github_failing(machine, lambda: GitHubError("GitHub: limit", 429, "rate_limited"))
    found = machine.core()
    found.stats.reset = int(machine.time) + 1000
    found.tick()
    assert machine.calls == [1]
    machine.time += 600
    found.tick()
    assert machine.calls == [1]                     # the reset is still to come
    machine.time += 500
    found.tick()
    assert machine.calls == [1, 1]


def test_a_transient_step_backs_off_longer_each_time(machine):
    from vataga.adapters.github.issues_transport import GitHubError
    machine.tracker.add(1)
    github_failing(machine, lambda: GitHubError("GitHub: 503", 503, "transient"))
    found = machine.daemon()
    found.tick()
    machine.time += 61
    found.tick()
    assert machine.calls == [1, 1]
    machine.time += 61                              # the second wait is longer than one poll
    found.tick()
    assert machine.calls == [1, 1]
    machine.time += 120
    found.tick()
    assert machine.calls == [1, 1, 1]


def test_a_failure_after_a_transient_one_is_tried_again_at_the_next_poll(machine):
    from vataga.adapters.github.issues_transport import GitHubError
    machine.tracker.add(1)
    github_failing(machine, lambda: GitHubError("GitHub: limit", 429, "rate_limited"))
    found = machine.daemon()
    found.stats.reset = int(machine.time) + 1000
    found.tick()
    assert machine.calls == [1]
    github_failing(machine, lambda: GitHubError("GitHub: no", 403, "scope"))
    daemon.wake(machine.state, f"{REPOSITORY}#1")   # woken before the reset: the step fails for good
    found.tick()
    assert machine.calls == [1, 1]
    machine.time += 61                              # the old reset must not hold back this retry
    found.tick()
    assert machine.calls == [1, 1, 1]


def test_the_entry_offers_retry_and_stop_and_a_retry_answer_lets_the_daemon_go_on(machine):
    machine.set("[daemon]\nfailures = 2\n")
    machine.tracker.add(1)
    older_round(machine)
    failing(machine, "aborted")
    found = machine.daemon()
    for _ in range(5):
        found.tick()
        machine.time += 61
    engine = machine.connect(found.loaded, REPOSITORY)
    item = inbox.find(engine, REF1)
    assert item.step == "merge: gave up" and item.options == ["retry", "stop", "repin"]      # the older pin may be left
    machine.behaviour = machine.script
    inbox.record(engine, REF1, "retry")
    daemon.wake(machine.state, f"{REPOSITORY}#1")
    found.tick()
    assert machine.calls[-1] == 1 and len(machine.calls) == 3


def test_a_success_between_failures_starts_the_count_again(machine):
    entries = [{"aborted": "merge"}, {"step": "merge", "result": "ok"}, {"aborted": "merge"}, {"started": "merge"}]
    assert daemon.failures(entries, "merge") == 1
    assert daemon.failures(entries + [{"error": "merge"}], "merge") == 2
    assert daemon.failures(entries + [{"step": "merge", "result": "failed"}], "merge") == 2
    assert daemon.failures(entries + [{"step": "x", "result": "answer", "source": "owner"}], "merge") == 0


def test_one_task_failing_does_not_stop_the_others(machine):
    machine.set("[queue]\nparallel = 2\n[daemon]\nfailures = 2\n")
    for number in (1, 2):
        machine.tracker.add(number)
    broken = machine.script

    def behaviour(engine, number):
        if number == 1:
            raise OSError("down")
        return broken(engine, number)
    machine.behaviour = behaviour
    found = machine.core()
    for _ in range(4):
        found.tick()
        machine.time += 61
    assert 2 in machine.calls and machine.journal(2).read()


# ---- the commands

def test_the_unit_runs_the_daemon_of_this_machines_settings():
    text = daemon.unit_text(Path("/home/x/machine.toml"), python="/usr/bin/python3", path="/home/x/.local/bin:/usr/bin")
    assert "ExecStart=/usr/bin/python3 -m vataga --config /home/x/machine.toml engine daemon" in text
    assert "Restart=on-failure" in text and "WantedBy=default.target" in text
    assert "PATH=/home/x/.local/bin:/usr/bin" in text           # the agents' commands (hermes) are found


def test_install_writes_the_unit_and_installs_nothing(machine, tmp_path, capsys, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))
    code = cli.run(["--config", str(machine.machine), "engine", "install", "--unit-dir", str(tmp_path / "units")])
    unit = tmp_path / "units" / "vataga-engine.service"
    assert code == 0 and unit.is_file() and "engine daemon" in unit.read_text()
    assert calls == [] and "systemctl --user" in capsys.readouterr().out


def test_the_answer_signals_the_daemon_instead_of_running_a_step_when_it_runs(machine, monkeypatch, capsys):
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    found.tick()
    machine.journal(1).append({"asked": "owner yes on merge", "options": {}, "head": "h1", "source": "engine"})
    monkeypatch.setattr(cli, "engine_of", lambda args: (machine.connect(found.loaded, REPOSITORY), REF1))
    monkeypatch.setattr(run, "step", lambda *a: pytest.fail("the answer ran a step itself"))
    with daemon.serving(machine.state):             # the daemon holds its lock
        assert daemon.running(machine.state)
        code = cli.run(["--config", str(machine.machine), "engine", "answer", f"{REPOSITORY}#1", "yes"])
    assert code == 0 and "daemon" in capsys.readouterr().out
    assert machine.journal(1).read()[-1]["result"] == "yes"
    assert not daemon.running(machine.state)
    assert daemon.wakes(machine.state) == [f"{REPOSITORY}#1"]


def test_a_second_daemon_is_refused(machine):
    with daemon.serving(machine.state):
        with pytest.raises(daemon.AlreadyRunning):
            with daemon.serving(machine.state):
                pass


def test_tasks_show_the_step_since_when_the_last_agent_output_and_the_pr(machine):
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.daemon()
    found.tick()                                    # parallel 1: task 1 runs, task 2 waits in the queue
    journal = machine.journal(1)
    journal.append({"step": "reviewer", "result": "no_go", "data": {"findings": ["a"]}, "head": "h1", "source": "role"})
    rows = daemon.task_rows(found.loaded, found.engines(), machine.state, found.facts())
    by_ref = {row.reference: row for row in rows}
    one, two = by_ref[f"{REPOSITORY}#1"], by_ref[f"{REPOSITORY}#2"]
    assert one.last_output.startswith("reviewer: no_go") and "findings" in one.last_output
    assert one.since and one.pr == "none" and two.step == "queued" and two.since == ""
    text = "\n".join(daemon.render_tasks(rows))
    assert f"{REPOSITORY}#1" in text and "since" in text and "pr:" in text


def test_the_queue_lists_tasks_in_order_with_the_mode_and_parallel(machine):
    machine.set('[queue]\nparallel = 1\norder = ["demo#2"]\n')
    for number in (1, 2):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()
    lines = daemon.render_queue(found.loaded, daemon.task_rows(found.loaded, found.engines(), machine.state, found.facts()))
    assert lines[0] == "mode: always  parallel: 1  running: 1"
    assert lines[1].split()[:2] == ["1.", "demo#2"] and lines[2].split()[:2] == ["2.", "demo#1"]
    assert "running" in lines[1]


def test_the_shipped_settings_hold_every_number_the_daemon_uses():
    loaded = settings.load(None, "/nonexistent/machine.toml", shipped=shipped.DIR)
    for key in ("daemon.poll_interval", "daemon.safety_interval", "daemon.watch_interval", "daemon.failures"):
        assert isinstance(loaded.value(key), int) and loaded.value(key) >= 1
    assert loaded.value("queue.schedule") == [] and loaded.value("queue.order") == []


# ---- with the real step: a queued task moves to an open PR and stops at the merge question

def test_a_queued_task_moves_to_the_merge_question_with_no_command(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("engine_test_run_fakes", Path(__file__).with_name("test_run.py"))
    fakes = importlib.util.module_from_spec(spec)
    sys.modules["engine_test_run_fakes"] = fakes
    spec.loader.exec_module(fakes)
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    world, agent, engine = fakes.build(tmp_path, fakes.SCRIPT, running=1)
    engine.tracker.queue_candidates = lambda: [engine.tracker.task(fakes.NUMBER)]
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{fakes.REPOSITORY}]\nengine = "new"\ntracker = "github:acme/demo"\n')
    found = daemon.Daemon(tmp_path / "machine.toml", state=tmp_path / "state", connect=lambda loaded, repository: engine,
                          pool=Inline(), log=lambda text: None)
    for _ in range(40):
        found.tick()
        if world.created:
            break
    assert world.created == 1 and world.status == "taken"          # the PR is open, nobody ran a command
    found.tick()
    assert [e["asked"] for e in fakes.journal(tmp_path).read() if "asked" in e][-1] == "owner yes on merge" and not world.merged
    assert [m["role"] for m in agent.started] == ["worker", "reviewer", "worker", "reviewer"]


# ---- the queue: blockers

def test_plain_queued_tasks_are_ordered_by_their_blockers(machine):
    for number in (1, 2, 3):
        machine.tracker.add(number)
    machine.tracker.blocks[1] = [3]
    assert queue_tree.ordered(read_queue(machine.tracker).tree)[0] == [2, 3, 1]


def test_a_task_held_by_a_blocker_without_a_pr_takes_no_slot(machine):
    machine.tracker.add(1)
    machine.tracker.add(2)
    machine.tracker.add(9, status="other")          # open, not queued, no PR
    machine.tracker.blocks[1] = [9]
    found = machine.daemon()
    found.tick()
    assert machine.calls == [2]                     # task 1 is skipped, task 2 has the one slot
    assert machine.journal(1).read() == []


def waits_for_blockers(machine):
    """A step of a task not begun waits while its facts say a blocker holds it, as the shipped workflow's interrupt `blocked` does; a task
    that goes on is recorded in the returned list."""
    from vataga.intake.domain.cache import NeedsFacts
    started = []

    def behaviour(engine, number):
        ref = Ref(REPOSITORY, "task", str(number))
        read = engine.intake.wrap(engine, ref) if engine.intake else engine      # as `run.step` reads: the task is the reader of what it reads
        try:
            if run.read(read, ref).blocked:
                return Outcome(Wait("blocked"), None, "")
        except NeedsFacts as needs:
            return Outcome(Wait(f"waits for facts: {needs.source}"), None, "", tokens=0, retry=False)
        started.append(number)
        return machine.script(engine, number)

    machine.behaviour = behaviour
    return started


def test_a_held_task_starts_once_its_blocker_closes(machine):
    started = waits_for_blockers(machine)
    machine.tracker.add(1)
    machine.tracker.add(9, status="other")
    machine.tracker.blocks[1] = [9]
    found = machine.core(cached=True)       # what tells the core a fact a task waits for changed
    found.tick()
    found.tick()                                    # the pass read what the step waited for: the task is stepped with it
    assert started == []
    machine.tracker.add(9, status="other", state="closed")
    machine.time += 1000                            # what was read is stale
    for _ in range(8):                              # the pass, the facts the step waits for, the step with them
        machine.time += 6
        found.tick()
    assert started == [1]


def test_wait_for_blockers_off_starts_a_held_task(machine):
    started = waits_for_blockers(machine)
    machine.set("[repository_defaults]\nwait_for_blockers = false\n[queue]\nparallel = 1\n")
    machine.tracker.add(1)
    machine.tracker.add(9, status="other")
    machine.tracker.blocks[1] = [9]
    machine.core().tick()
    assert started == [1]


# ---- the restart on new code

CODE = '[daemon]\ncode_repository = "demo"\n'


def moving(machine, text=CODE, **options):
    """A daemon whose code is at `c1` while the base of `code_repository` is at `c1`; the test moves it."""
    machine.set(text + "[queue]\nparallel = 1\n")
    machine.host.heads = {"main": "c1"}
    machine.checkout = FakeCheckout("c1", machine.host.heads)
    return machine.daemon(checkout=machine.checkout, **options)


def test_a_moved_base_stops_new_steps_waits_for_the_running_one_and_exits_75(machine):
    pool = Held()
    found = moving(machine, pool=pool)
    machine.tracker.add(1)
    machine.tracker.add(2)
    found.tick()
    assert machine.calls == []                      # held: the step of task 1 runs
    machine.host.heads["main"] = "c2"
    machine.time += 61
    found.tick()
    assert found.exit_code is None and not machine.checkout.updates     # a step still runs: wait for it
    pool.release()
    found.tick()                                                        # the agent the step started is not waited for
    assert machine.calls == [1] and 2 not in machine.calls              # nothing new started
    assert found.exit_code == daemon.RESTART_CODE == 75
    assert machine.checkout.updates == [("origin", "main")]              # fast-forwarded before the exit


def test_a_checkout_that_cannot_fast_forward_is_an_inbox_entry_and_no_restart(machine):
    found = moving(machine)
    machine.checkout.refused = "diverged"
    machine.host.heads["main"] = "c2"
    machine.time += 61
    found.tick()
    found.tick()
    assert found.exit_code is None
    entries = Journal(REPOSITORY, 0, machine.state).read()
    assert [e["asked"] for e in entries if "asked" in e] == ["daemon: cannot update"]       # once, not at every poll
    assert "diverged" in next(e for e in entries if "asked" in e)["reason"]
    items = inbox.listing(machine.state, lambda repository: None)
    assert [(i.reference, i.step) for i in items] == [("demo#0", "daemon: cannot update")]


def test_restart_on_update_false_does_nothing(machine):
    found = moving(machine, CODE + "restart_on_update = false\n")
    machine.host.heads["main"] = "c2"
    machine.time += 61
    machine.tracker.add(1)
    found.tick()
    assert found.exit_code is None and machine.calls == [1] and not machine.checkout.updates


def test_without_code_repository_nothing_happens(machine):
    found = moving(machine, "")
    machine.host.heads["main"] = "c2"
    machine.time += 61
    found.tick()
    assert found.exit_code is None and not machine.checkout.updates


def test_a_base_equal_to_the_start_commit_changes_nothing(machine):
    found = moving(machine)
    machine.time += 61
    found.tick()
    assert found.exit_code is None and not machine.checkout.updates


def test_a_package_not_in_a_git_checkout_is_logged_and_never_restarts(machine):
    machine.set(CODE)
    machine.host.heads = {"main": "c2"}
    found = machine.daemon(checkout=FakeCheckout(None))
    found.tick()
    assert found.exit_code is None


def test_the_unit_restarts_the_service_on_the_restart_code():
    text = daemon.unit_text(Path("/home/x/machine.toml"), python="/usr/bin/python3", path="/usr/bin")
    assert "RestartForceExitStatus=75" in text


def test_the_checkout_fast_forwards_a_real_repository(tmp_path):
    def git(where, *args):
        return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout.strip()
    origin, mine = tmp_path / "origin", tmp_path / "mine"
    origin.mkdir()
    git(origin, "init", "-b", "main")
    (origin / "a").write_text("1")
    (origin / "__init__.py").write_text("")       # the package's own file, tracked
    git(origin, "add", "a", "__init__.py")
    git(origin, "commit", "-m", "one")
    subprocess.run(["git", "clone", str(origin), str(mine)], check=True, capture_output=True)
    checkout = daemon.Checkout(mine)
    first = checkout.head()
    assert first == git(origin, "rev-parse", "HEAD")
    (origin / "a").write_text("2")
    git(origin, "commit", "-am", "two")
    checkout.update("origin", "main")
    assert checkout.head() == git(origin, "rev-parse", "HEAD") != first
    (mine / "a").write_text("dirty")
    git(origin, "commit", "--allow-empty", "-m", "three")
    with pytest.raises(daemon.CannotUpdate):
        checkout.update("origin", "main")
    git(mine, "checkout", "--", "a")
    git(mine, "commit", "--allow-empty", "-m", "mine")
    with pytest.raises(daemon.CannotUpdate):                # diverged
        checkout.update("origin", "main")
    assert daemon.Checkout(tmp_path).head() is None         # not a checkout


# ---- an idle daemon costs (almost) nothing: no outside call and no journal read between two polls

class Counting:
    """Counts the calls of the named methods of an object (the fakes' reads: tracker, code host, git)."""

    def __init__(self, calls, prefix, target, names):
        for name in names:
            original = getattr(target, name)
            setattr(target, name, self._count(calls, f"{prefix}.{name}", original))

    @staticmethod
    def _count(calls, key, original):
        def counted(*args, **kwargs):
            calls[key] = calls.get(key, 0) + 1
            return original(*args, **kwargs)
        return counted


def test_an_idle_daemon_makes_no_outside_call_and_reads_no_unchanged_journal_between_polls(machine, monkeypatch):
    machine.tracker.add(1)                          # a worker agent runs
    machine.tracker.add(2)                          # recorded and waiting for the owner
    machine.set("[queue]\nparallel = 2\n")
    found = machine.daemon()
    found.tick()
    machine.finish(2)
    found.tick()
    found.tick()
    assert [e["step"] for e in machine.journal(2).read() if "step" in e] == ["worker"]
    reads, calls = [], {}
    original = Journal.read
    monkeypatch.setattr(Journal, "read", lambda self: (reads.append(self.path), original(self))[1])
    Counting(calls, "tracker", machine.tracker, ["task", "queue_candidates", "blockers", "epic_tasks"])
    Counting(calls, "host", machine.host, ["pr_for_branch", "branch_head", "checks", "default_branch"])
    Counting(calls, "git", machine.git, ["folder", "base_ahead", "conflict"])
    machine.time += 1                               # the next poll is some seconds away: only watch passes follow
    found.next_poll = machine.time + 100
    for _ in range(20):
        machine.time += 2
        found.tick()
    assert calls == {}
    assert reads == []
    assert machine.calls == [1, 2, 2, 2]            # nothing was stepped either


def test_a_task_whose_facts_did_not_change_is_read_again_only_every_quiet_poll_interval(machine):
    machine.set("[queue]\nparallel = 1\n[daemon]\npoll_interval = 60\nquiet_poll_interval = 300\nsafety_interval = 100000000\n")
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.daemon()
    found.tick()
    machine.finish(1)
    found.tick()                                    # task 1 is recorded and waits for the owner; task 2 starts
    calls = {}
    Counting(calls, "host", machine.host, ["pr_for_branch"])
    for _ in range(10):                             # ten minutes of polls, nothing changes
        machine.time += 60
        found.tick()
    assert calls["host.pr_for_branch"] <= 2 * 3 + 2     # two tasks, one read each at most 300 s (+ the step's own reads)


def test_a_change_after_a_quiet_stretch_is_noticed_at_the_next_quiet_poll_and_then_polled_fast(machine):
    machine.set("[queue]\nparallel = 1\n[daemon]\npoll_interval = 60\nquiet_poll_interval = 300\nsafety_interval = 100000000\n")
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    machine.finish(1)
    found.tick()
    before = list(machine.calls)
    machine.git.ahead = 1                           # the base moved
    for _ in range(5):
        machine.time += 60
        found.tick()
    assert machine.calls == before + [1]            # seen by the poll at 300 s; one step answers it


def test_woken_tasks_waiting_for_a_slot_do_not_read_their_journals_each_pass(machine, monkeypatch):
    for number in (1, 2, 3):
        machine.tracker.add(number)
    found = machine.daemon()
    found.tick()                                    # task 1 runs, tasks 2 and 3 wait for the slot
    found.tick()                                    # the watch has looked at task 1's new journal once
    reads = []
    original = Journal.read
    monkeypatch.setattr(Journal, "read", lambda self: (reads.append(self.path), original(self))[1])
    for _ in range(10):
        machine.time += 2
        found.tick()
    assert reads == [] and machine.calls == [1]


# ---- the workflows of a repository: starting points, order, slots, new rounds

PR_WORKFLOW = """
[repository_defaults]
workflows = ["task", "pr comments"]
[workflows."pr comments".nodes.worker]
kind = "role"
role = "worker"
next = "done"
on_limit = "worker: round limit"
[workflows."pr comments".edges."worker: owner"]
from = "worker"
to = "@owner"
[workflows."pr comments".nodes."worker: round limit"]
kind = "ask"
options = ["stop"]
[workflows."pr comments".edges."worker: round limit: stop"]
from = "worker: round limit"
to = "done"
when = "result == 'stop'"
""" + trimmed([]) + """
[workflows."pr comments"]
works_on = "fake pr"
starts_from = "fake prs"
start = "worker"
"""        # the shipped scheme of `pr comments` cut down to one role; the table of the workflow is last, tests append its keys


class PrSource:
    """A source of references of the workflow `pr`: what it finds is set by the test; it counts its calls and what it was asked since."""

    def __init__(self):
        self.found, self.since, self.facts = [], [], []

    def find(self, engine, workflow, since):
        self.since.append(since)
        return [(Ref(engine.repository, workflow, str(number), "pr-"), version) for number, version in self.found]

    def read(self, engine, ref, entries):
        self.facts.append(ref.text())
        return Facts(None, None, "main", None, "none", False, title=f"PR {ref.id}")


@pytest.fixture
def prs(machine, monkeypatch):
    source = PrSource()
    monkeypatch.setitem(works_on.WORKS_ON, "fake pr", works_on.WorksOn(
        source.read, lambda engine, facts: facts.title, lambda engine, facts: None, lambda facts: (facts.title,)))
    monkeypatch.setitem(works_on.SOURCES, "fake prs", works_on.Source("fake pr", source.find))
    return source


def poll_again(machine, found):
    machine.time += 61
    found.tick()


def test_a_workflow_the_repository_does_not_list_never_calls_its_source(machine, prs):
    machine.set("[queue]\nparallel = 1\n" + PR_WORKFLOW.replace('["task", "pr comments"]', '["task"]'))
    prs.found = [(3, "v1")]
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    poll_again(machine, found)
    assert prs.since == [] and machine.refs == [f"{REPOSITORY}#1"]


def test_the_first_poll_of_a_workflow_that_starts_from_now_writes_one_starting_point_and_hands_it_to_the_source(machine, prs):
    machine.set(PR_WORKFLOW + "starts_from_now = true\n")
    found = machine.core()
    found.tick()
    poll_again(machine, found)
    points = [e for e in Journal(REPOSITORY, 0, machine.state).read() if "started_from" in e]
    assert [e["started_from"] for e in points] == ["pr comments"]
    assert prs.since == [points[0]["at"]] * 2


def test_a_restarted_daemon_reads_the_starting_point_and_does_not_reset_it(machine, prs):
    machine.set(PR_WORKFLOW + "starts_from_now = true\n")
    first = machine.core()
    first.tick()
    point = prs.since[0]
    prs.since.clear()
    machine.time += 61
    again = machine.core()
    again.tick()
    assert prs.since == [point]
    assert len([e for e in Journal(REPOSITORY, 0, machine.state).read() if "started_from" in e]) == 1


def test_a_workflow_that_does_not_start_from_now_gets_no_since_and_no_starting_point(machine, prs):
    machine.set(PR_WORKFLOW)
    found = machine.core()
    found.tick()
    assert prs.since == [None] and Journal(REPOSITORY, 0, machine.state).read() == []


def holding(machine):
    """A step that starts an agent and keeps its slot."""
    def behaviour(engine, ref):
        handle = f"agent-{ref.name()}"
        Journal(engine.repository, ref.name(), engine.state).append({"started": "worker", "handle": handle, "source": "engine"})
        machine.agent.state[handle] = RUNNING
        return Outcome(Step("worker"), "started")
    return behaviour


def test_workflow_order_steps_a_woken_pr_before_a_task_with_one_slot(machine, prs):
    machine.set('[queue]\nparallel = 1\nworkflow_order = ["pr comments", "task"]\n' + PR_WORKFLOW)
    machine.tracker.add(12)
    prs.found = [(3, "v1")]
    machine.by_ref = holding(machine)
    machine.core().tick()
    assert machine.refs == [f"{REPOSITORY}#pr-3"]


def test_a_workflow_that_takes_no_slot_is_stepped_with_every_slot_busy(machine, prs):
    machine.set('[queue]\nparallel = 1\n' + PR_WORKFLOW + "takes_slot = false\n")
    machine.tracker.add(12)
    prs.found = [(3, "v1")]
    machine.by_ref = lambda engine, ref: holding(machine)(engine, ref) if ref.workflow == "task" else Outcome(Wait("x"))
    found = machine.daemon()
    found.tick()
    assert sorted(machine.refs) == [f"{REPOSITORY}#12", f"{REPOSITORY}#pr-3"]     # task 12 holds the only slot; pr-3 ran beside it
    prs.found = [(3, "v1"), (4, "v1")]
    poll_again(machine, found)                      # task 12 still holds the only slot
    assert f"{REPOSITORY}#pr-4" in machine.refs


def ending(machine):
    machine.by_ref = lambda engine, ref: Outcome(End("done"))


def test_an_ended_reference_found_again_with_a_new_version_is_woken_and_with_the_same_one_is_not(machine, prs):
    machine.set(PR_WORKFLOW)
    ending(machine)
    prs.found = [(3, "v1")]
    found = machine.core()
    found.tick()
    assert machine.refs == [f"{REPOSITORY}#pr-3"]
    poll_again(machine, found)
    assert machine.refs == [f"{REPOSITORY}#pr-3"]       # ended, the same version
    prs.found = [(3, "v2")]
    poll_again(machine, found)
    assert machine.refs == [f"{REPOSITORY}#pr-3"] * 2   # a new round


def test_an_ended_reference_with_a_new_version_is_woken_after_a_daemon_restart(machine, prs):
    machine.set(PR_WORKFLOW)
    ending(machine)
    journal = Journal(REPOSITORY, "pr-3", machine.state)
    journal.append({"step": "worker", "result": "done", "source": "role"})
    journal.append({"ended": "done", "again": "", "source": "engine"})
    journal.append({"step": "cleanup", "result": "ok", "source": "engine"})
    prs.found = [(3, "v2")]
    machine.daemon().tick()
    assert machine.refs == [f"{REPOSITORY}#pr-3"]


def test_a_cleaned_last_round_ends_a_closed_reference_but_a_cleanup_before_a_later_ended_does_not(machine, prs, monkeypatch):
    machine.set(PR_WORKFLOW)
    journal = Journal(REPOSITORY, "pr-3", machine.state)
    for entry in ({"step": "cleanup", "result": "ok"}, {"step": "worker", "result": "done"}, {"ended": "done", "again": ""}):
        journal.append({**entry, "source": "engine"})
    found = machine.daemon()
    engine = found.engine(REPOSITORY)
    ref = Ref(REPOSITORY, "pr comments", "3", "pr-")
    monkeypatch.setattr(run, "read", lambda *a, **k: Facts(None, None, "main", None, "none", True))
    found.add_begun(engine, ref)
    assert not found.known[ref.text()].ended            # its cleanup is of an earlier round


def begin_from(machine, prs, monkeypatch, entries, reads, ref=Ref(REPOSITORY, "pr comments", "3", "pr-")):
    """add_begun over a journal made of `entries` of `ref`; `reads` collects the tracker reads it makes."""
    machine.set(PR_WORKFLOW)
    journal = Journal(REPOSITORY, ref.name(), machine.state)
    for entry in entries:
        journal.append({"source": "engine", **entry})
    found = machine.daemon()
    engine = found.engine(REPOSITORY)

    def read(*a, **k):
        reads.append(1)
        return Facts(None, None, "main", None, "none", True)
    monkeypatch.setattr(run, "read", read)
    found.add_begun(engine, ref)
    return found.known[ref.text()]


def test_ended_journal_not_read(machine, prs, monkeypatch):
    reads = []
    known = begin_from(machine, prs, monkeypatch, [{"step": "merge", "result": "ok"}, {"ended": "done", "again": ""},
                                              {"step": "cleanup", "result": "ok"}], reads, Ref(REPOSITORY, "task", "3"))
    assert known.ended and not reads


def test_cleaned_but_not_ended_is_read_once(machine, prs, monkeypatch):
    reads = []
    known = begin_from(machine, prs, monkeypatch, [{"step": "worker", "result": "done"}, {"ended": "done", "again": ""},
                                              {"step": "cleanup", "result": "ok"}], reads)
    assert known.ended and len(reads) == 1


def test_again_when_ended_entry(machine, prs, monkeypatch):
    reads = []
    known = begin_from(machine, prs, monkeypatch, [{"step": "merge", "result": "ok"}, {"ended": "done", "again": ""},
                                              {"step": "cleanup", "result": "ok"}, {"step": "worker", "result": "done"},
                                              {"ended": "done", "again": ""}], reads, Ref(REPOSITORY, "task", "3"))
    assert not known.ended and not reads        # the merge belongs to an earlier round; no cleanup after the last ended


JOURNALS = Path(__file__).parent / "fixtures" / "journals"


def journal_dirs():
    dirs = [JOURNALS]
    if os.environ.get("VATAGA_JOURNALS"):
        dirs.append(Path(os.environ["VATAGA_JOURNALS"]))
    return dirs


_TAGGED = {"merge": frozenset({"delivers", "final"}), "merge locally": frozenset({"delivers", "final"}), "close task": frozenset({"closes"})}
TASK_TAGS = lambda node: _TAGGED.get(node, frozenset())      # noqa: E731


def test_ended_journals_classified_without_reads(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a tracker call")
    monkeypatch.setattr(run, "read", refuse)
    files = [file for folder in journal_dirs() for file in sorted(folder.rglob("*.jsonl"))]
    assert files
    for file in files:
        entries = [json.loads(line) for line in file.read_text().splitlines() if line.strip()]
        assert daemon.journal_class(entries, "cleanup", TASK_TAGS) in ("ended", "cleaned", "open"), file
    expected = {"ended-task": "ended", "ended-pr": "ended", "cleaned-open": "cleaned"}
    for name, kind in expected.items():
        entries = [json.loads(line) for line in (JOURNALS / f"{name}.jsonl").read_text().splitlines()]
        assert daemon.journal_class(entries, "cleanup", TASK_TAGS) == kind, name


def test_twenty_references_with_unchanged_versions_are_read_once_each_over_two_polls(machine, prs):
    machine.set(PR_WORKFLOW)
    machine.by_ref = lambda engine, ref: Outcome(Wait("x"))
    prs.found = [(n, "v1") for n in range(1, 21)]
    found = machine.daemon()
    found.tick()
    poll_again(machine, found)
    assert len(prs.facts) == 20


def test_tasks_show_the_workflow_of_each_reference(machine, prs):
    machine.set(PR_WORKFLOW)
    prs.found = [(3, "v1")]
    machine.tracker.add(1)
    found = machine.daemon()
    found.poll()
    rows = daemon.task_rows(found.loaded, found.engines(), machine.state, found.facts())
    assert {row.reference: row.workflow for row in rows} == {f"{REPOSITORY}#1": "task", f"{REPOSITORY}#pr-3": "pr comments"}
    assert "workflow: pr" in "\n".join(daemon.render_tasks(rows))


# ---- the epic snapshot (store.EpicEntry)

EPIC_REFERENCE = f"{REPOSITORY}#10"


def with_epic(machine, members=range(11, 18), closed=(11, 12)):
    """An epic #10 in the queue with seven member tasks (the `closed` ones closed); the steps of the members only wait."""
    machine.tracker.add(10)
    for number in members:
        machine.tracker.add(number, "ready", "closed" if number in closed else "open")
    machine.tracker.members[10] = list(members)
    machine.by_ref = lambda engine, ref: Outcome(Wait("owner yes on merge"))
    return machine.daemon()


def snapshot(found):
    return found.epics_stored()[EPIC_REFERENCE]


def test_epic_snapshot_counts(machine):
    found = with_epic(machine)
    assert found.epics_stored() == {}
    found.tick()
    entry = snapshot(found)
    assert entry.progress() == "done 2, all 7" and entry.id == "10" and entry.title == "task 10"
    assert entry.members[11].state == "closed" and entry.members[13].state == "open" and entry.order == tuple(range(11, 18))


def test_a_task_row_taken_as_an_epic_keeps_the_labels(machine):
    found = with_epic(machine)
    task = Task(10, "task 10", "open", "queue", labels=("qa",), subtasks=1)
    engine = SimpleNamespace(tracker=SimpleNamespace(epic_members=lambda id: []))
    entries, _ = found.queue_entries(engine, [QueueEntry("task", task=task)], None)
    assert entries[0].epic.labels == ("qa",)


def test_epic_entry_from_tree(machine):
    found = with_epic(machine)
    found.tick()
    first = snapshot(found)
    closed, _ = queue_tree.closed(found.trees[REPOSITORY], 13)
    found.trees[REPOSITORY] = closed                        # the tree moved: nothing is read, the entry follows it
    entry = snapshot(found)
    assert entry.progress() == "done 3, all 7" and entry.members[13].state == "closed"
    assert entry.order == tuple(range(11, 18)) and entry.read_at == found.trees[REPOSITORY].read_at
    assert entry.first_read == first.first_read and entry.members[13].first_seen == first.members[13].first_seen


def test_no_epic_reads_outside_the_tree(machine):
    found = with_epic(machine)
    asked = []
    original = machine.tracker.epic_members
    machine.tracker.epic_members = lambda id: asked.append(("epic_members", id)) or original(id)
    found.tick()
    machine.time += 1800
    found.tick()
    assert [call for call in asked if call[0] == "epic_members"]
    assert not hasattr(found, "read_epics") and not hasattr(found, "epic_due")


def close_by(machine, found, number, step):
    """The engine's step `step` of member `number` closes it (or delivers it) and is journalled ok."""
    def behave(engine, ref):
        if int(ref.id) == number:
            machine.tracker.tasks[number] = machine.tracker.tasks[number].__class__(number, "task", "closed", None, "u", "")
            return Outcome(Step(step), "ok")
        return Outcome(Wait("owner yes on merge"))
    machine.by_ref = behave
    found.wake(f"{REPOSITORY}#{number}", "test")
    found.tick()
    machine.by_ref = lambda engine, ref: Outcome(Wait("owner yes on merge"))


def test_member_closing_after_first_poll(machine):
    found = with_epic(machine)
    found.tick()
    machine.tracker.add(15, "ready", "closed")              # closed by hand
    machine.time += 120
    found.tick()
    assert snapshot(found).progress() == "done 3, all 7"    # the poll's members read shows it
    close_by(machine, found, 16, "close task")              # the engine's own step: seen at once
    assert snapshot(found).progress() == "done 4, all 7"
    close_by(machine, found, 17, "merge locally")           # delivered: the tracker closes it, the next poll shows it
    machine.time += 120
    found.tick()
    assert snapshot(found).progress() == "done 5, all 7"


def test_dependency_order_change(machine):
    found = with_epic(machine)
    found.tick()
    assert snapshot(found).order == tuple(range(11, 18))
    machine.tracker.blocks[13] = [17]
    machine.time += 1800
    found.tick()
    assert snapshot(found).order.index(17) < snapshot(found).order.index(13)


def test_epic_member_added_first_seen(machine):
    found = with_epic(machine)
    found.tick()
    first = snapshot(found)
    machine.clock_now = datetime(2026, 12, 5, 9, 30)
    machine.tracker.add(18, "ready")
    machine.tracker.members[10].append(18)
    machine.time += 1800
    found.tick()
    entry = snapshot(found)
    assert entry.members[18].first_seen == "2026-12-05T09:30:00" and len(entry.members) == 8
    assert entry.members[13].first_seen == first.members[13].first_seen == "2026-12-04T12:00:00"


def test_epic_snapshot_survives_restart(machine):
    found = with_epic(machine)
    found.tick()
    before = snapshot(found)
    again = machine.daemon()                                # no tick: nothing is read
    assert again.epics_stored() == {EPIC_REFERENCE: before}


def test_first_read_immutable(machine):
    found = with_epic(machine)
    found.tick()
    first = snapshot(found)
    machine.clock_now = datetime(2026, 12, 6, 8, 0)
    machine.time += 1800
    found.tick()
    later = snapshot(found)
    assert later.read_at == first.read_at + 1800 and later.first_read == first.first_read == "2026-12-04T12:00:00"
    again = machine.daemon()
    machine.clock_now = datetime(2026, 12, 7, 8, 0)
    machine.time += 1800
    again.tick()
    assert snapshot(again).first_read == first.first_read and snapshot(again).read_at > later.read_at


def test_an_epic_whose_list_mark_changes_is_read_again_at_once(machine):
    found = with_epic(machine)
    found.tick()
    machine.tracker.add(15, "ready", "closed")
    machine.tracker.tasks[10] = machine.tracker.tasks[10].__class__(10, "task 10", "open", "queue", "u", "", "changed")
    machine.time += 61                                      # the next poll, not the next refresh
    found.tick()
    assert snapshot(found).progress() == "done 3, all 7"


def test_facts_mapping_unchanged(machine):
    from tests.engine.test_store import FLAT
    (machine.state / "daemon").mkdir(parents=True)
    (machine.state / "daemon" / "facts.json").write_text(FLAT.read_text())
    flat = daemon.store.load(machine.state).references
    found = machine.daemon()
    assert found.facts() == flat
    found.save_facts()                                      # nothing differs: the file stays as it was
    found.epic_snap = {"x#e": snapshot_of_nothing()}
    found.save_facts()
    assert machine.daemon().facts() == flat
    assert set(machine.daemon().epics_stored()) == {"x#e"}


def snapshot_of_nothing():
    return daemon.store.EpicEntry("1", "t", {}, (), 1.0, "2026-12-04T12:00:00")


def test_the_shipped_queue_refresh_is_half_an_hour(machine):
    assert machine.daemon().value("daemon.queue_refresh") == 1800


# ---- the listed tasks (store.Listed)

def put_task(machine, number, labels=("bug",), created="2026-11-01T10:00:00Z", status="queue", state="open"):
    machine.tracker.add(number, status, state)
    machine.tracker.tasks[number] = replace(machine.tracker.tasks[number], labels=tuple(labels), created=created)


def listed(found):
    return found.listed()


def test_listed_kept_from_queue(machine):
    put_task(machine, 1)
    found = machine.daemon()
    found.tick()
    entry = listed(found)[f"{REPOSITORY}#1"]
    assert entry == store.Listed("task 1", ("bug",), "2026-11-01T10:00:00Z", "2026-12-04T12:00:00", "2026-12-04T12:00:00")


def test_listed_survives_leaving_list(machine):
    put_task(machine, 1)
    found = machine.daemon()
    found.tick()
    before = listed(found)[f"{REPOSITORY}#1"]
    machine.clock_now = datetime(2026, 12, 5, 9, 0)
    machine.tracker.add(1, "taken")
    machine.time += 1800
    found.tick()
    assert listed(found)[f"{REPOSITORY}#1"] == before


def test_listed_last_listed_moves_while_listed(machine):
    put_task(machine, 1)
    found = machine.daemon()
    found.tick()
    machine.clock_now = datetime(2026, 12, 5, 9, 0)
    machine.time += 1800
    found.tick()
    entry = listed(found)[f"{REPOSITORY}#1"]
    assert entry.first_listed == "2026-12-04T12:00:00" and entry.last_listed == "2026-12-05T09:00:00"


def test_listed_survives_restart(machine):
    put_task(machine, 1)
    found = machine.daemon()
    found.tick()
    assert machine.daemon().listed() == listed(found) != {}


def test_epic_member_listed(machine):
    found = with_epic(machine)
    put_task(machine, 13, status="ready")
    found.tick()
    entry = listed(found)[f"{REPOSITORY}#13"]
    assert entry.labels == ("bug",) and entry.first_listed == "2026-12-04T12:00:00" and entry.created == "2026-11-01T10:00:00Z"
    machine.clock_now = datetime(2026, 12, 5, 9, 0)
    machine.time += 1800
    found.tick()
    assert listed(found)[f"{REPOSITORY}#13"].first_listed == "2026-12-04T12:00:00"


def test_unseen_task_not_counted(machine):
    put_task(machine, 1)
    put_task(machine, 2, status="ready")                # a bug issue never queued, in no epic
    found = machine.daemon()
    found.tick()
    assert list(listed(found)) == [f"{REPOSITORY}#1"]


def test_listed_never_pruned(machine):
    put_task(machine, 1)
    found = machine.daemon()
    found.tick()
    machine.clock_now = datetime(2027, 1, 20, 9, 0)
    machine.tracker.add(1, "taken")
    machine.time += 400 * 86400
    found.tick()
    assert f"{REPOSITORY}#1" in listed(found)
    assert machine.daemon().listed().keys() == listed(found).keys()


# ---- stopping a running task (the owner's Stop; the processes' side is tests/engine/test_agents.py)

def stopping_machine(machine, handles=("agent-1",)):
    """A task whose worker runs under `handles` (one `started` entry each, the last of them the live one)."""
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    for handle in handles[1:]:
        machine.journal(1).append({"started": "reviewer", "handle": handle, "runs": "agent", "source": "engine"})
        machine.agent.state[handle] = RUNNING
    return found, machine.connect(found.loaded, REPOSITORY)


def stop_entries(machine):
    return [e for e in machine.journal(1).read() if "stopping" in e or e.get("action") == "stop"]


def test_stop_intent_first(machine):
    found, engine = stopping_machine(machine, ("agent-1", "agent-2"))
    machine.agent.answers = {"agent-1": ["signalled"], "agent-2": ["signalled"]}
    inbox.stop_task(engine, REF1)
    assert machine.agent.stops == []                                         # nothing is signalled before the entry is in the journal
    [entry] = stop_entries(machine)
    assert entry["stopping"] == [{"step": "worker", "handle": "agent-1"}, {"step": "reviewer", "handle": "agent-2"}] and entry["source"] == "owner"
    found.watch_agents()
    assert [h for h, _ in machine.agent.stops] == ["agent-1", "agent-2"]


def test_scrub_on_stop(machine):
    found, engine = stopping_machine(machine, ("agent-1", "agent-2"))
    machine.agent.scrubbing = False
    inbox.stop_task(engine, REF1)
    found.watch_agents()
    assert [h for h, _ in machine.agent.scrubs] == ["agent-1", "agent-2"]
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"] == []        # no terminal entry before every folder is scrubbed
    machine.agent.scrubbing = True
    found.watch_agents()
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"][-1]["aborted"] == ["worker", "reviewer"]


def test_scrub_after_crash(machine):
    machine.tracker.add(1)
    machine.core().tick()                                       # the worker is started under agent-1 and journalled; this daemon "dies"
    machine.agent.state["agent-1"] = RUNNING
    machine.agent.pending = ["left-over", "agent-1"]
    found = machine.core()
    found.tick()
    assert [h for h, _ in machine.agent.scrubs] == ["left-over"]       # agent-1's step is unfinished: its read scrubs it
    found.tick()
    assert [h for h, _ in machine.agent.scrubs] == ["left-over"]       # once, at start


def test_stop_entry_is_single_line(machine):
    found, engine = stopping_machine(machine, ("agent-1", "agent-2"))
    inbox.stop_task(engine, REF1)
    found.watch_agents()
    lines = [l for l in machine.journal(1).path.read_text().splitlines() if '"action": "stop"' in l]
    assert len(lines) == 1                                           # one line: a crash leaves the whole entry or none
    assert json.loads(lines[0])["aborted"] == ["worker", "reviewer"] and json.loads(lines[0])["reason"] == "stopped by the owner"


def test_no_step_while_stopping(machine):
    found, engine = stopping_machine(machine)
    machine.agent.answers = {"agent-1": ["signalled"]}
    inbox.stop_task(engine, REF1)
    found.watch_agents()
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"] == []
    assert run.stopping_of(machine.journal(1).read()) is not None     # still open: `decide` starts nothing (tests/engine/test_run.py)


def test_two_handles_one_survives(machine):
    found, engine = stopping_machine(machine, ("agent-1", "agent-2"))
    machine.agent.answers = {"agent-2": ["signalled", "signalled", "gone"]}
    inbox.stop_task(engine, REF1)
    found.watch_agents()
    found.watch_agents()
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"] == []       # the second handle is still alive
    found.watch_agents()
    assert len([e for e in machine.journal(1).read() if e.get("action") == "stop"]) == 1


def test_crash_before_signal(machine):
    found, engine = stopping_machine(machine)
    inbox.stop_task(engine, REF1)
    del found                                                    # the daemon dies after the intent, before any signal
    fresh = machine.core()
    fresh.tick()
    fresh.watch_agents()
    assert machine.agent.stops and len([e for e in machine.journal(1).read() if e.get("action") == "stop"]) == 1


def test_crash_during_grace(machine):
    found, engine = stopping_machine(machine)
    machine.agent.answers = {"agent-1": ["signalled"]}
    inbox.stop_task(engine, REF1)
    machine.time = datetime.now().timestamp()
    found.watch_agents()
    assert machine.agent.stops == [("agent-1", False)]                # inside the grace: SIGTERM only
    del found
    machine.time = datetime.now().timestamp() + 11                    # the journal stamps entries with the wall clock
    fresh = machine.daemon()
    fresh.tick()
    machine.agent.answers = {"agent-1": ["gone"]}
    fresh.watch_agents()
    assert ("agent-1", True) in machine.agent.stops                                 # SIGKILL after the grace
    assert len([e for e in machine.journal(1).read() if e.get("action") == "stop"]) == 1


def test_unknown_ownership_keeps_the_stop_open(machine):
    found, engine = stopping_machine(machine)
    machine.agent.answers = {"agent-1": ["unknown"]}
    inbox.stop_task(engine, REF1)
    found.watch_agents()
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"] == []


def test_stop_without_running_agent(machine):
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    machine.finish(1)
    found.tick()                                            # the worker is recorded: nothing is unfinished
    engine = machine.connect(found.loaded, REPOSITORY)
    inbox.stop_task(engine, REF1)
    assert [e for e in machine.journal(1).read() if e.get("action") == "stop"][-1]["aborted"] == []
    assert not [e for e in machine.journal(1).read() if "stopping" in e]


def test_setup_failing_n_times_is_tried_again_then_gave_up(machine):
    machine.set("[daemon]\nfailures = 3\n")
    machine.tracker.add(1)
    older_round(machine)

    def behaviour(engine, number):
        journal = Journal(engine.repository, number, engine.state)
        journal.append({"started": "setup", "source": "engine"})
        journal.append({"step": "setup", "result": "failed", "head": None, "source": "engine", "data": {"tail": "x"}})
        return Outcome(Step("setup"), "failed")
    machine.behaviour = behaviour
    found = machine.core()
    for _ in range(10):
        found.tick()
        machine.time += 61
    assert machine.calls == [1, 1, 1]
    assert inbox.open_ask(machine.journal(1).read())["asked"] == "setup: gave up"


# ---- the queue tree the daemon reads and keeps (read_queue)

class TreeTracker:
    """A tracker that serves rows with the C1 counts (`task_of` of the GitHub adapter: the `issue_dependencies_summary` and
    `sub_issues_summary` of an issues row) and counts every call; a call in `down` fails."""

    def __init__(self):
        self.rows, self.queued, self.members, self.blocked = {}, [], {}, {}
        self.calls, self.down = [], set()

    def add(self, number, open_blockers=0, total=None, subtasks=0, state="open", updated=None):
        self.rows[number] = Task(number, f"task {number}", state, "queue", updated=updated or f"u{number}", open_blockers=open_blockers,
                                 blockers_total=open_blockers if total is None else total, subtasks=subtasks)

    def call(self, name, *arguments):
        self.calls.append((name, *arguments))
        if name in self.down:
            raise RuntimeError(f"{name} is down")

    def count(self, name):
        return sum(call[0] == name for call in self.calls)

    def queue(self):
        from vataga.engine.ports import QueueEntry
        self.call("queue")
        return [QueueEntry("task", task=self.rows[n]) for n in self.queued]

    def epic_members(self, id):
        self.call("epic_members", id)
        return [self.rows[n] for n in self.members.get(int(id), [])]

    def epic_tasks(self, id):
        self.call("epic_tasks", id)
        return list(self.members.get(int(id), []))

    def blockers(self, number):
        self.call("blockers", number)
        return list(self.blocked.get(number, []))

    def task(self, number):
        self.call("task", number)
        return self.rows[number]

    def mentions(self, me, since):
        return []


def tree_world(machine):
    """Tasks 1 (free), 2 (blocked by 3, outside the queue) and the epic 10 with the members 11 (free) and 12 (blocked by 11)."""
    machine.tracker = tracker = TreeTracker()
    tracker.add(1)
    tracker.add(2, 1, 1)
    tracker.add(3)
    tracker.add(10, subtasks=2)
    tracker.add(11)
    tracker.add(12, 1, 1)
    tracker.queued, tracker.members = [1, 2, 10], {10: [11, 12]}
    tracker.blocked = {2: [3], 12: [11]}
    found = machine.daemon()
    return tracker, found, found.engine(REPOSITORY)


def test_read_queue_counts(machine):
    tracker, found, engine = tree_world(machine)
    tree = found.read_queue(engine, REPOSITORY)
    assert tracker.count("queue") == 1 and tracker.count("epic_members") == 1
    assert sorted(c[1] for c in tracker.calls if c[0] == "blockers") == [2, 12]     # no read for a node with no open blocker
    assert [c[1] for c in tracker.calls if c[0] == "task"] == [3]                   # the blocker outside the queue
    assert found.trees[REPOSITORY] == tree and tree.nodes[2].blockers == (3,) and tree.nodes[10].members == (11, 12)


def test_quiet_poll_reads_only_list_and_epics(machine):
    tracker, found, engine = tree_world(machine)
    found.tick()                                            # the first poll reads the whole tree
    tracker.calls.clear()
    machine.time += 120                                     # the next poll, well inside `daemon.queue_refresh`
    found.tick()
    assert tracker.count("queue") == 1 and tracker.count("epic_members") == 1      # one list and one members read per epic
    assert tracker.count("blockers") == 0 and tracker.count("epic_tasks") == 0 and tracker.count("task") == 0


def test_blockers_read_only_when_totals_change(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    found.read_queue(engine, REPOSITORY)
    assert tracker.count("blockers") == 0
    tracker.add(2, 2, 2)                                    # an edge was added
    tracker.blocked[2] = [3, 1]
    found.read_queue(engine, REPOSITORY)
    assert [c for c in tracker.calls if c[0] == "blockers"] == [("blockers", 2)]
    assert found.trees[REPOSITORY].nodes[2].blockers == (3, 1)


def test_outside_blocker_read_once(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    found.read_queue(engine, REPOSITORY)
    assert tracker.count("task") == 1 and found.trees[REPOSITORY].nodes[3].outside


def test_list_failure_keeps_tree(machine):
    tracker, found, engine = tree_world(machine)
    kept = found.read_queue(engine, REPOSITORY)
    for down in ("queue", "epic_members"):
        tracker.down = {down}
        assert found.read_queue(engine, REPOSITORY) == kept and found.trees[REPOSITORY] == kept
        tracker.add(2, 5, 5)                                # the row changes meanwhile: nothing of it is taken
        assert found.read_queue(engine, REPOSITORY).nodes[2].open_blockers == 1
        tracker.add(2, 1, 1)


def test_failed_blockers_read_keeps_old_blockers(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.add(2, 2, 2)
    tracker.down = {"blockers"}
    assert found.read_queue(engine, REPOSITORY).nodes[2].blockers == (3,)


def test_failed_blockers_read_is_tried_again(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.add(2, 2, 2)
    tracker.blocked[2] = [3, 1]
    tracker.down = {"blockers"}
    found.read_queue(engine, REPOSITORY)
    tracker.down = set()
    tracker.calls.clear()
    found.read_queue(engine, REPOSITORY)                    # the edge is still unread: the next poll reads it
    assert [c for c in tracker.calls if c[0] == "blockers"] == [("blockers", 2)]
    assert found.trees[REPOSITORY].nodes[2].blockers == (3, 1)


def test_tree_survives_restart(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    found.save_facts()
    tracker.calls.clear()
    again = machine.daemon()
    assert again.trees == found.trees
    again.read_queue(again.engine(REPOSITORY), REPOSITORY)
    assert tracker.count("blockers") == 0 and tracker.count("task") == 0


def test_queue_refresh_rebuilds(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    machine.time += 1799
    found.read_queue(engine, REPOSITORY)
    assert tracker.count("blockers") == 0
    machine.time += 1
    found.read_queue(engine, REPOSITORY)
    assert sorted(c[1] for c in tracker.calls if c[0] == "blockers") == [2, 12]
    assert found.trees[REPOSITORY].read_at == machine.time


def test_members_are_noted_listed(machine):
    machine.set('[queue]\nparallel = 1\n')
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    assert {f"{REPOSITORY}#11", f"{REPOSITORY}#12"} <= set(found.listed())


def test_epic_answer_kept_until_row_updated(machine):
    tracker, found, engine = tree_world(machine)
    tracker.add(4, subtasks=None)                           # the tracker does not say whether it is an epic
    tracker.queued.append(4)
    tree = found.read_queue(engine, REPOSITORY)
    assert tracker.count("epic_tasks") == 1 and not tree.nodes[4].epic
    found.read_queue(engine, REPOSITORY)
    assert tracker.count("epic_tasks") == 1
    tracker.add(4, subtasks=None, updated="later")
    tracker.members[4] = [11]
    tree = found.read_queue(engine, REPOSITORY)
    assert tracker.count("epic_tasks") == 2 and tree.nodes[4].epic and tree.nodes[4].members == (11,)


# ---- waiting tasks rest; an engine close frees and wakes

def watch_changed(found):
    """The references `changed` is called for."""
    asked, real = [], found.changed
    found.changed = lambda engine, known: (asked.append(known.ref.text()), real(engine, known))[1]
    return asked


def test_waiting_task_rests_without_reads(machine):
    tracker, found, engine = tree_world(machine)
    asked = watch_changed(found)
    found.tick()
    assert f"{REPOSITORY}#2" not in asked and f"{REPOSITORY}#12" not in asked      # blocked in the tree: no read of its facts
    assert f"{REPOSITORY}#1" in asked and f"{REPOSITORY}#11" in asked                # a free one is read as before


def test_engine_close_frees_and_wakes_without_read(machine):
    tracker, found, engine = tree_world(machine)
    tracker.blocked[2] = [1]                                # task 2 waits for task 1, which is in the queue
    found.tick()
    asked, woken = watch_changed(found), []
    found.wake = lambda reference, why: woken.append((reference, why))
    tracker.calls.clear()
    machine.by_ref = lambda engine, ref: Outcome(Step("close task"), "ok") if ref.id == "1" else Outcome(Wait("owner yes on merge"))
    found.known[f"{REPOSITORY}#1"].ended = False
    found.settle(f"{REPOSITORY}#1", Outcome(Step("close task"), "ok"))
    assert (f"{REPOSITORY}#2", "unblocked in the queue") in woken
    assert asked == [] and tracker.calls == []              # nothing was read
    assert found.trees[REPOSITORY].nodes[1].state == "closed" and queue_tree.free(found.trees[REPOSITORY], 2)


def test_live_blockers_read_before_first_step(machine):
    machine.set("[queue]\nparallel = 3\n")
    tracker, found, engine = tree_world(machine)
    tracker.add(5)
    tracker.queued.append(5)
    tracker.blocked[5] = [3]                                # the live blockers say open; the row's counts (stale) say none
    found.tick()
    assert queue_tree.free(found.trees[REPOSITORY], 5)
    assert 5 not in machine.calls                           # the task waits, it does not start


def test_a_waiting_task_starts_on_the_pr_its_begun_blocker_opened(machine):
    machine.set("[queue]\nparallel = 3\n")
    tracker, found, engine = tree_world(machine)
    found.tick()                                            # member 11 begins; 12 waits for it in the tree
    assert 11 in machine.calls and 12 not in machine.calls
    machine.journal(11).append({"step": "branch", "result": "ok", "data": {"name": "feat/sp-11/x"}, "source": "engine"})
    machine.host.pr_for_branch = lambda branch: Pr(7, "open", "h11", "main", branch) if branch == "feat/sp-11/x" else None
    machine.time += 301                                     # past `daemon.quiet_poll_interval`: the facts are read again
    found.tick()
    assert 12 in machine.calls                              # stacked on the open PR of 11, which stays open in the tree


def test_a_blocker_closed_by_hand_wakes_the_freed_task_at_the_poll(machine):
    tracker, found, engine = tree_world(machine)
    found.tick()
    woken = []
    found.wake = lambda reference, why: woken.append((reference, why))
    tracker.add(2)                                          # its blocker closed outside the engine: the row counts none
    tracker.blocked[2] = []
    machine.time += 120
    found.tick()
    assert (f"{REPOSITORY}#2", "unblocked in the queue") in woken


# ---- the hooks that name a node (handle_hook reads that node, not the sources)

def hook(found, event, **payload):
    found.receive(event, f"d-{len(found.hooks)}-{event}", {"repository": {"full_name": "acme/demo"}, **payload})
    found.read_hooks()


def test_issue_hook_rereads_one_node(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    tracker.add(1, 1, 1, updated="later")
    tracker.blocked[1] = [3]
    hook(found, "issues", issue={"number": 1})
    assert tracker.calls == [("task", 1), ("blockers", 1)]
    assert found.trees[REPOSITORY].nodes[1].blockers == (3,) and found.trees[REPOSITORY].nodes[1].updated == "later"


def test_issue_hook_for_a_closed_task_frees_its_dependents(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    tracker.rows[3] = replace(tracker.rows[3], state="closed")
    hook(found, "issues", issue={"number": 3})
    assert tracker.calls == [("task", 3)] and queue_tree.free(found.trees[REPOSITORY], 2)


def test_label_hook_reads_list(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    tracker.add(4)
    tracker.queued.append(4)
    hook(found, "issues", issue={"number": 4})                  # no node for 4: the (conditional) list is read once
    assert tracker.count("queue") == 1 and tracker.count("task") == 0 and 4 in found.trees[REPOSITORY].nodes


def send(found, batch, *hooks):
    for event, payload in hooks:
        found.receive(event, f"{batch}-{len(found.hooks)}", {"repository": {"full_name": "acme/demo"}, **payload})
    found.read_hooks()


def test_a_burst_of_hooks_for_unknown_tasks_reads_the_list_once(machine):
    """Every hook of the batch came before the read, so one read of the list has seen what each is about."""
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    unknown = [("issues", {"issue": {"number": n}}) for n in (97, 98, 99)] + [("issue_dependencies", {"blocked_issue": {"number": 99}})]
    send(found, "first", *unknown, ("issues", {"issue": {"number": 1}}))
    assert tracker.count("queue") == 1
    assert ("task", 1) in tracker.calls                         # a node the tree has is still read on its own
    send(found, "second", unknown[0])                           # a later batch is news again
    assert tracker.count("queue") == 2


def test_a_read_of_the_list_that_failed_is_tried_by_the_next_hook_of_the_burst(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    reads = []

    def discover(repository, engine):
        reads.append(repository)
        if len(reads) == 1:
            raise OSError("no route")
        return {}, set()
    found.discover = discover
    send(found, "burst", *[("issues", {"issue": {"number": n}}) for n in (97, 98, 99)])
    assert len(reads) == 2


def test_sub_issues_hook_reads_members(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    tracker.add(13)
    tracker.members[10] = [11, 12, 13]
    hook(found, "sub_issues", parent_issue={"number": 10}, sub_issue={"number": 13})
    assert tracker.calls == [("epic_members", "10")]
    assert found.trees[REPOSITORY].nodes[10].members == (11, 12, 13) and 13 in found.trees[REPOSITORY].nodes


def test_sub_issues_hook_keeps_the_nodes_an_earlier_hook_updated(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.rows[3] = replace(tracker.rows[3], state="closed")
    hook(found, "issues", issue={"number": 3})
    tracker.add(13)
    tracker.members[10] = [11, 12, 13]
    before = found.trees[REPOSITORY]
    hook(found, "sub_issues", parent_issue={"number": 10}, sub_issue={"number": 13})
    after = found.trees[REPOSITORY]
    assert after.nodes[3].state == "closed" and queue_tree.free(after, 2)
    assert all(after.nodes[n] == before.nodes[n] for n in before.nodes if n not in (10, 11, 12, 13))
    assert after.entries == before.entries


def test_issue_dependencies_hook_rereads_blockers(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    tracker.calls.clear()
    tracker.blocked[2] = [3, 1]
    hook(found, "issue_dependencies", blocked_issue={"number": 2}, blocking_issue={"number": 1})
    assert tracker.calls == [("blockers", 2)]
    assert found.trees[REPOSITORY].nodes[2].blockers == (3, 1)


def test_dependencies_and_sub_issues_hooks_for_an_unknown_node_read_the_sources(machine):
    tracker, found, engine = tree_world(machine)
    found.read_queue(engine, REPOSITORY)
    for event, payload in (("issue_dependencies", {"blocked_issue": {"number": 99}}), ("sub_issues", {"parent_issue": {"number": 98}})):
        tracker.calls.clear()
        hook(found, event, **payload)
        assert tracker.count("queue") == 1 and tracker.count("blockers") == 0


def test_a_failed_node_read_keeps_the_tree(machine):
    tracker, found, engine = tree_world(machine)
    kept = found.read_queue(engine, REPOSITORY)
    tracker.down = {"task", "blockers", "epic_members"}
    for event, payload in (("issues", {"issue": {"number": 1}}), ("issue_dependencies", {"blocked_issue": {"number": 2}}),
                           ("sub_issues", {"parent_issue": {"number": 10}})):
        hook(found, event, **payload)
    assert found.trees[REPOSITORY] == kept


# ---- the queue stands still

def resting(engine, number):
    Journal(engine.repository, number, engine.state).append({"step": "worker", "result": "done", "head": "h1", "source": "role"})
    return Outcome(Wait("owner"), None, "")


def stalled(machine, queue=""):
    """A repository whose tasks, once stepped, rest on an event (no question, no running agent); `lost` makes a task that never starts."""
    machine.set(f"[queue]\nparallel = 1\n{queue}[daemon]\nidle_notice = 900\n")
    machine.behaviour = resting


def lost(found):
    """The daemon forgets to wake what it finds: a task that never began and is never stepped, with a free slot."""
    found.wake = lambda *args: None
    return found


def idle_entries(machine):
    return [e for e in Journal(REPOSITORY, 0, machine.state).read() if e.get("asked", "").startswith(daemon.IDLE)]


def test_stall_posts_one_notice(machine):
    stalled(machine)
    machine.tracker.add(1)
    found = lost(machine.daemon())
    found.tick()
    assert machine.calls == []
    machine.time += 899
    found.tick()
    assert idle_entries(machine) == []              # not yet idle_notice seconds
    machine.time += 2
    found.tick()
    machine.time += 500
    found.tick()
    [entry] = idle_entries(machine)
    assert entry["options"] == {} and entry["head"] is None and entry["source"] == "daemon" and entry["reason"]
    assert inbox.open_ask(Journal(REPOSITORY, 0, machine.state).read()) == entry


def test_start_clears_the_notice(machine):
    stalled(machine)
    machine.tracker.add(1)
    found = lost(machine.daemon())
    found.tick()
    machine.time += 1000
    found.tick()
    assert len(idle_entries(machine)) == 1
    del found.wake
    machine.tracker.add(2)
    machine.time += 100
    found.tick()
    assert machine.calls == [2]
    notices = Journal(REPOSITORY, 0, machine.state).read()
    assert notices[-1] == {**notices[-1], "step": "daemon", "result": "moving", "source": "daemon"}
    assert inbox.open_ask(notices) is None


def test_a_restarted_daemon_neither_repeats_nor_leaves_the_notice(machine):
    stalled(machine)
    machine.tracker.add(1)
    found = lost(machine.daemon())
    found.tick()
    machine.time += 1000
    found.tick()
    again = lost(machine.daemon())
    again.tick()
    machine.time += 1000
    again.tick()
    assert len(idle_entries(machine)) == 1          # the open one is seen, not posted again


def asking(engine, number):
    Journal(engine.repository, number, engine.state).append({"asked": "merge?", "options": {}, "head": "h1", "source": "daemon"})
    return Outcome(Wait("owner"), None, "")


@pytest.mark.parametrize("case", ["blocker", "answer", "slot", "pause", "resting"])
def test_busy_or_waiting_is_no_stall(machine, case):
    stalled(machine, "mode = \"pause\"\n" if case == "pause" else "")
    machine.tracker.add(1)
    if case == "blocker":
        machine.tracker.add(9, status="other")
        machine.tracker.blocks[1] = [9]
    if case == "answer":
        machine.behaviour = asking
    if case == "slot":
        machine.behaviour = machine.script          # the agent of task 1 runs and holds the one slot; task 2 waits
        machine.tracker.add(2)
    found = machine.daemon()
    for _ in range(4):
        found.tick()
        machine.time += 1000
    assert idle_entries(machine) == []


def test_idle_notice_zero_is_off(machine):
    stalled(machine)
    machine.set("[queue]\nparallel = 1\n[daemon]\nidle_notice = 0\n")
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    for _ in range(3):
        machine.time += 5000
        found.tick()
    assert idle_entries(machine) == []


def test_slow_poll_logged(machine):
    from vataga.adapters.github.issues_transport import Stats
    stats = Stats(clock=lambda: machine.time)
    for outcome in ("200", "200", "304"):
        stats.record(outcome)
    logged = []
    found = machine.daemon(stats=stats)
    found.log = logged.append
    original = machine.tracker.queue_candidates

    def slow():
        machine.time += 75
        return original()

    machine.tracker.queue_candidates = slow
    found.tick()
    [line] = [text for text in logged if "poll took" in text]
    assert "75s" in line and "'200': 2" in line and "'304': 1" in line
    machine.tracker.queue_candidates = original
    machine.time += 1000
    found.tick()
    assert len([text for text in logged if "poll took" in text]) == 1     # a quick poll says nothing


# ---- a restart keeps the facts of the tasks whose list row did not change

def restarted_world(machine, count=3):
    """A daemon that read `count` queued tasks and saved its facts, and a new one over that file with an empty tracker call list."""
    machine.tracker = tracker = TreeTracker()
    for number in range(1, count + 1):
        tracker.add(number)
    tracker.queued = list(range(1, count + 1))
    machine.set("[queue]\nparallel = 5\n[daemon]\npoll_interval = 60\nquiet_poll_interval = 300\n")
    first = machine.daemon()
    first.tick()
    machine.time += 61
    first.tick()
    assert all(first.known[f"{REPOSITORY}#{n}"].facts is not None for n in tracker.queued)
    first.save_facts()
    tracker.calls.clear()
    machine.time += 1000                                    # long after every read: the quiet interval is over
    return tracker, machine.daemon()


def task_reads(tracker):
    return [call for call in tracker.calls if call[0] in ("task", "blockers")]


def test_restart_reads_no_unchanged_task(machine):
    tracker, again = restarted_world(machine)
    again.tick()
    assert task_reads(tracker) == []
    assert all(again.known[f"{REPOSITORY}#{n}"].facts is not None for n in (1, 2, 3))


def test_restart_reads_a_changed_row(machine):
    tracker, again = restarted_world(machine)
    tracker.add(2, updated="later")
    again.tick()
    assert {call[1] for call in task_reads(tracker)} == {2}


def test_restart_reads_tasks_waiting_on_checks(machine):
    tracker, again = restarted_world(machine)
    reference = f"{REPOSITORY}#2"
    stored = again.stored.references[reference]
    again.stored.references[reference] = replace(stored, facts=replace(stored.facts, checks="pending"))
    again.tick()
    assert {call[1] for call in task_reads(tracker)} == {2}


def test_restart_does_not_read_every_task_in_one_later_tick(machine):
    tracker, again = restarted_world(machine, count=40)
    again.tick()
    machine.time += 150                                     # half way through the quiet interval after the restart
    again.tick()
    read = {call[1] for call in task_reads(tracker)}
    assert 0 < len(read) < 40


# ---- slots count agents: a fork's branches are agents of one reference

class Fork:
    """Task 1 is a fork of the branches `a` and `b`, answered as `run.step` answers: a finished agent is recorded first (one per call),
    else the next unstarted branch is launched (`more`: another stays launchable), else a wait. A recorded branch of `longer` starts
    one more node. Any other task is `Machine.script`."""

    def __init__(self, machine, longer=()):
        self.machine, self.nodes = machine, {"a": ["a"], "b": ["b"]}
        for branch in longer:
            self.nodes[branch].append(f"{branch} again")
        self.during = lambda: None          # runs inside the step, after it looked at its agents
        machine.by_ref = self

    def __call__(self, engine, ref):
        if ref.id != "1":
            return self.machine.script(engine, int(ref.id))
        journal, agent = Journal(engine.repository, 1, engine.state), self.machine.agent
        entries = journal.read()
        begun, done = run.unfinished(entries), {e["step"] for e in entries if "step" in e}
        for (node, token), started in begun.items():
            if agent.poll(started[-1]["handle"]) != RUNNING:
                journal.append({"step": node, "token": token, "result": "go", "source": "role"})
                done.add(node)
                return Outcome(Step(node), "go", tokens=self.tokens(done))
        left = [(node, branch) for branch, nodes in self.nodes.items() if (branch, branch) not in begun
                for node in [next((n for n in nodes if n not in done), None)] if node and (node, branch) not in begun]
        self.during()
        if not left:
            return Outcome(Wait("agents"), None, "agents are running", tokens=self.tokens(done))
        node, branch = left[0]
        journal.append({"started": node, "token": branch, "handle": node, "source": "engine"})
        agent.state[node] = RUNNING
        return Outcome(Step(node), "started", more=len(left) > 1, tokens=self.tokens(done))

    def tokens(self, done):
        return sum(not set(nodes) <= done for nodes in self.nodes.values()) or 1

    def started(self):
        return [e["started"] for e in self.machine.journal(1).read() if "started" in e]


def forked(machine, parallel, tasks=(1,), **options):
    machine.set(f"[queue]\nparallel = {parallel}\n[daemon]\nsafety_interval = 100000000\n")
    for number in tasks:
        machine.tracker.add(number)
    return Fork(machine, **options), machine.daemon()


def test_two_running_agents_of_one_reference_take_two_slots(machine):
    fork, found = forked(machine, 2)
    found.tick()
    assert fork.started() == ["a", "b"] and found.flying == {f"{REPOSITORY}#1": 2}
    machine.tracker.add(2)
    poll_again(machine, found)
    assert 2 not in machine.calls


def test_a_second_branch_is_started_when_a_slot_is_free(machine):
    fork, found = forked(machine, 3, tasks=(1, 2))
    found.tick()
    assert fork.started() == ["a", "b"] and 2 in machine.calls


def test_with_one_slot_the_second_branch_waits_for_the_first(machine):
    fork, found = forked(machine, 1)
    found.tick()
    found.tick()
    assert fork.started() == ["a"] and machine.calls == [1]
    assert list(found.woken) == [f"{REPOSITORY}#1"]         # the other branch waits for a slot, it is not forgotten
    machine.agent.state["a"] = FINISHED
    found.tick()
    assert fork.started() == ["a", "b"]


def test_the_drop_rule_still_holds_with_one_token(machine):
    machine.set("[queue]\nparallel = 3\n")
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    found.wake(f"{REPOSITORY}#1", "again")
    found.tick()
    assert machine.calls == [1] and not found.woken


def test_an_exit_of_one_of_two_agents_wakes_the_reference(machine):
    fork, found = forked(machine, 2)
    found.tick()
    machine.agent.state["a"] = FINISHED
    found.tick()
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["a"]
    assert found.flying == {f"{REPOSITORY}#1": 1}


def test_a_recorded_branch_goes_on_while_the_other_agent_runs(machine):
    fork, found = forked(machine, 2, longer=("a",))
    found.tick()
    machine.agent.state["a"] = FINISHED
    found.tick()
    assert fork.started() == ["a", "b", "a again"]


def test_an_agent_that_exits_during_a_step_of_its_reference_still_wakes_it(machine):
    fork, found = forked(machine, 2)
    fork.during = lambda: machine.agent.state.update(a=FINISHED) if "a" in machine.agent.state else None
    found.tick()
    found.tick()
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["a"]


def test_after_a_restart_an_exit_of_one_of_two_agents_wakes_the_reference(machine):
    fork, found = forked(machine, 2)
    found.tick()
    restarted = machine.daemon()
    restarted.tick()
    machine.agent.state["a"] = FINISHED
    restarted.tick()
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["a"]


def test_a_second_branch_that_cannot_start_is_not_stepped_over_and_over(machine):
    machine.set("[queue]\nparallel = 3\n")
    machine.tracker.add(1)

    def not_ready(engine, ref):
        machine.journal(1).append({"started": "a", "token": "a", "handle": "a", "source": "engine"}) if len(machine.calls) == 1 else None
        machine.agent.state["a"] = RUNNING
        if len(machine.calls) == 1:
            return Outcome(Step("a"), "started", more=True, tokens=2)
        return Outcome(Wait("b"), None, "no model", more=True, tokens=2)

    machine.by_ref = not_ready
    found = machine.daemon()
    found.tick()
    assert machine.calls == [1, 1]


def test_takes_slot_false_references_run_whatever_the_slots_say(machine, prs):
    machine.set("[queue]\nparallel = 2\n" + PR_WORKFLOW + "takes_slot = false\n")
    machine.tracker.add(1)
    fork = Fork(machine)
    machine.by_ref = lambda engine, ref: fork(engine, ref) if ref.workflow == "task" else Outcome(Wait("x"))
    found = machine.daemon()
    found.tick()
    assert fork.started() == ["a", "b"]
    prs.found = [(3, "v1")]
    poll_again(machine, found)
    assert f"{REPOSITORY}#pr-3" in machine.refs


SCHEDULED = '[queue]\nmode = "schedule"\nschedule = ["09:00-17:00"]\nparallel = 3\n[daemon]\nsafety_interval = 100000000\n'


def held_after_the_first_branch(machine, hold, **options):
    """A fork whose branch `a` is started, while `hold` stops new starts during that very step."""
    fork, found = forked(machine, 3, **options)
    machine.set(SCHEDULED)
    found = machine.daemon()
    fork.during = lambda: hold(machine, found) if not fork.started() else None
    found.tick()
    found.tick()
    found.tick()
    return fork, found


def close_window(machine, found):
    machine.clock_now = datetime(2026, 12, 4, 20, 0)


def pause(machine, found):
    machine.set('[queue]\nmode = "pause"\nparallel = 3\n')
    found.reload()          # as the next tick does before it harvests the step


def test_reload_logs_the_old_key_it_reads_as_the_new_one(machine):
    machine.set('[repository_defaults]\nworkflows = ["task"]\n')
    logs = []
    found = daemon.Daemon(machine.machine, state=machine.state, connect=machine.connect, step=machine.step,
                          pool=Inline(), clock=lambda: machine.time, now=lambda: machine.clock_now,
                          log=logs.append)
    found.reload(force=True)
    assert any("repository_defaults.workflows is read as repository_defaults.enabled_workflows" in text for text in logs)


def test_a_startup_load_logs_the_old_key_it_reads_as_the_new_one(machine):
    machine.set('[repository_defaults]\nworkflows = ["task local"]\n')
    machine.tracker.add(1)
    logs = []
    found = daemon.Daemon(machine.machine, state=machine.state, connect=machine.connect, step=machine.step,
                          pool=Inline(), clock=lambda: machine.time, now=lambda: machine.clock_now,
                          log=logs.append)
    assert found.loaded.value("repository_defaults.enabled_workflows") == ["task local"]
    found.tick()                       # the first tick does not reload: the signature was recorded at the start
    assert machine.calls == [1]        # the old key still drives the daemon
    assert machine.engines[0].loaded.value("repository_defaults.enabled_workflows") == ["task local"]
    reads = [text for text in logs if "is read as repository_defaults.enabled_workflows" in text]
    assert len(reads) == 2             # once at startup and once for the repository load


def test_a_repository_startup_load_logs_the_old_key_it_reads_as_the_new_one(tmp_path, machine, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    repo = tmp_path / "cfg"
    (repo / "engine").mkdir(parents=True)
    (repo / "engine" / "demo.toml").write_text('[repository_defaults]\nworkflows = ["task local"]\n')
    machine.machine.write_text(f'config_repo = "{repo}"\n')
    machine.tracker.add(1)
    logs = []
    found = daemon.Daemon(machine.machine, state=machine.state, connect=machine.connect, step=machine.step,
                          pool=Inline(), clock=lambda: machine.time, now=lambda: machine.clock_now,
                          log=logs.append)
    found.tick()                       # the first tick loads the repository and does not reload
    reads = [text for text in logs if "is read as repository_defaults.enabled_workflows" in text]
    assert len(reads) == 1
    assert str(repo / "engine" / "demo.toml") in reads[0]
    assert machine.calls == [1]
    assert machine.engines[0].loaded.value("repository_defaults.enabled_workflows") == ["task local"]


def test_a_reload_and_the_next_repository_load_each_log_the_old_key(tmp_path, machine, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    repo = tmp_path / "cfg"
    (repo / "engine").mkdir(parents=True)
    (repo / "engine" / "demo.toml").write_text('[repository_defaults]\nworkflows = ["task local"]\n')
    machine.machine.write_text(f'config_repo = "{repo}"\n')
    machine.tracker.add(1)
    logs = []
    found = daemon.Daemon(machine.machine, state=machine.state, connect=machine.connect, step=machine.step,
                          pool=Inline(), clock=lambda: machine.time, now=lambda: machine.clock_now,
                          log=logs.append)
    found.reload(force=True)           # the reload loads every repository and logs its old key once
    reads = [text for text in logs if "is read as repository_defaults.enabled_workflows" in text]
    assert len(reads) == 1
    assert str(repo / "engine" / "demo.toml") in reads[0]
    found.tick()                       # the next tick loads the repository again
    assert len([text for text in logs if "is read as repository_defaults.enabled_workflows" in text]) == 2
    found.cache.clear()
    found.engine("demo")
    assert len([text for text in logs if "is read as repository_defaults.enabled_workflows" in text]) == 3


def drain(machine, found):
    found.moved_to = "c2"


@pytest.mark.parametrize("hold", [pause, close_window, drain])
def test_a_fork_starts_no_further_branch_while_nothing_new_may_start(machine, hold):
    fork, found = held_after_the_first_branch(machine, hold)
    found.wake(f"{REPOSITORY}#1", "inbox answer")
    found.tick()
    assert fork.started() == ["a"] and machine.calls == [1]


def test_the_held_branch_starts_when_the_window_opens(machine):
    fork, found = held_after_the_first_branch(machine, close_window)
    machine.clock_now = datetime(2026, 12, 4, 12, 0)
    found.tick()
    assert fork.started() == ["a", "b"]


def test_a_finished_branch_is_recorded_under_a_hold_and_nothing_is_launched(machine):
    fork, found = held_after_the_first_branch(machine, close_window, longer=("a",))
    machine.agent.state["a"] = FINISHED
    found.tick()
    found.tick()
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["a"]
    assert fork.started() == ["a"] and machine.calls == [1, 1]
    assert [engine.hold for engine in machine.engines] == [False, True]


def test_an_outcome_that_counted_no_tokens_keeps_the_last_count(machine):
    fork, found = forked(machine, 3)
    found.tick()
    found.settle(f"{REPOSITORY}#1", Outcome(Wait("busy"), None, "another step of this reference is running", tokens=0))
    assert found.known[f"{REPOSITORY}#1"].tokens == 2


# ---- the daemon's own clone at `daemon.code_ref`: a real bare remote


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Remote:
    """A bare remote with the branches `main` and `release`, and the clone that pushes to it."""

    def __init__(self, root):
        self.bare, self.work, self.runtime = root / "origin.git", root / "work", root / "runtime"
        git(root, "init", "--bare", "-b", "main", str(self.bare))
        git(root, "clone", str(self.bare), str(self.work))
        git(self.work, "checkout", "-b", "main")
        (self.work / "vataga").mkdir()
        (self.work / "vataga" / "__init__.py").write_text("")
        (self.work / "vataga" / "engine").mkdir()
        (self.work / "vataga" / "engine" / "__init__.py").write_text("")
        (self.work / "vataga" / "engine" / "settings.py").write_text("def load(*args, **kwargs): pass\n")
        (self.work / "vataga" / "shipped.py").write_text("DIR = None\n")
        git(self.work, "add", "vataga")
        git(self.work, "commit", "-m", "one")
        git(self.work, "push", "origin", "main", "main:release")
        self.first = git(self.work, "rev-parse", "HEAD")

    def push(self, *refs):
        """A new commit of `work`, pushed to `refs`; its hash."""
        git(self.work, "commit", "--allow-empty", "-m", "next")
        git(self.work, "push", "origin", *(f"HEAD:{ref}" for ref in refs))
        return git(self.work, "rev-parse", "HEAD")

    def clone(self):
        git(self.work.parent, "clone", "-b", "release", str(self.bare), str(self.runtime))

    def head(self):
        return git(self.runtime, "rev-parse", "HEAD")

    def settings(self, ref="release"):
        # stop_wait: a stop with a step held in flight waits this long, the shipped 60 s are not what these tests check
        return (f'[daemon]\ncode_repository = "demo"\nruntime_path = "{self.runtime}"\ncode_ref = "{ref}"\nstop_wait = 1\n'
                "[queue]\nparallel = 1\n")


@pytest.fixture
def remote(tmp_path):
    return Remote(tmp_path)


def on_ref(machine, remote, ref="release", **options):
    machine.set(remote.settings(ref))
    if not remote.runtime.exists():
        remote.clone()
    return machine.daemon(**options)


def later(machine, found):
    machine.time += 61
    found.tick()


def notices(machine):
    return [e for e in Journal(REPOSITORY, 0, machine.state).read() if "asked" in e]


def test_base_move_does_not_restart_with_code_ref(machine, remote):
    found = on_ref(machine, remote)
    found.tick()
    remote.push("main")
    later(machine, found)
    assert found.exit_code is None and remote.head() == remote.first and not notices(machine)


def test_ref_move_restarts_after_running_steps(machine, remote):
    pool = Held()
    found = on_ref(machine, remote, pool=pool)
    machine.tracker.add(1)
    machine.tracker.add(2)
    found.tick()
    moved = remote.push("release")
    later(machine, found)
    assert found.exit_code is None and remote.head() == remote.first     # the step runs
    pool.release()
    found.tick()                                                         # the agent it started is not waited for
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved and 2 not in machine.calls


@pytest.mark.parametrize("annotated", [False, True])
def test_tag_ref_resolves(machine, remote, annotated):
    tagged = remote.push("main")
    git(remote.work, "tag", *(["-a", "-m", "v1"] if annotated else []), "v1")
    git(remote.work, "push", "origin", "v1")
    remote.clone()
    checkout = daemon.Checkout(remote.runtime / "vataga")
    assert checkout.resolve("origin", "v1") == tagged and checkout.resolve("origin", "release") == remote.first
    checkout.update("origin", "v1")
    assert remote.head() == tagged and git(remote.runtime, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    checkout.update("origin", "release")                                # back to a branch: on it
    assert remote.head() == remote.first and git(remote.runtime, "rev-parse", "--abbrev-ref", "HEAD") == "release"


def test_missing_ref_keeps_commit_with_one_notice(machine, remote):
    machine.tracker.add(1)
    found = on_ref(machine, remote, "nowhere")
    found.tick()
    later(machine, found)
    later(machine, found)
    assert found.exit_code is None and remote.head() == remote.first and machine.calls == [1]
    assert [e["asked"] for e in notices(machine)] == [daemon.NOT_UPDATED]
    assert "nowhere" in notices(machine)[0]["reason"] and "no branch or tag" in notices(machine)[0]["reason"]
    again = machine.daemon()                                            # a restart does not repeat the open notice
    again.tick()
    assert len(notices(machine)) == 1
    machine.set(remote.settings("release"))                             # the ref is right again: the notice is closed
    later(machine, again)
    assert inbox.open_ask(Journal(REPOSITORY, 0, machine.state).read()) is None


def test_a_failed_update_keeps_commit_and_dispatch_goes_on(machine, remote):
    remote.clone()
    (remote.runtime / "vataga" / "__init__.py").write_text("dirty")
    remote.push("release")
    machine.tracker.add(1)
    found = on_ref(machine, remote)
    found.tick()
    later(machine, found)
    later(machine, found)
    assert found.exit_code is None and remote.head() == remote.first and machine.calls == [1]
    assert len(notices(machine)) == 1 and "release" in notices(machine)[0]["reason"]
    assert "uncommitted" in notices(machine)[0]["reason"]


def test_start_on_other_commit_updates_and_restarts_before_dispatch(machine, remote):
    remote.clone()
    moved = remote.push("release")
    machine.tracker.add(1)
    found = on_ref(machine, remote)
    found.tick()
    assert machine.calls == [] and found.exit_code == daemon.RESTART_CODE and remote.head() == moved


def survivor():
    """A real process standing in for a run a previous daemon left."""
    return subprocess.Popen(["sleep", "60"], start_new_session=True)


def test_update_ignores_a_surviving_live_agent(machine, remote):
    process = survivor()

    class Agent(FakeAgent):
        def poll(self, handle):
            return RUNNING if process.poll() is None else FINISHED

    machine.agent = Agent()
    machine.journal(1).append({"started": "worker", "handle": "old", "runs": "agent", "source": "engine"})
    machine.tracker.add(1)
    remote.clone()
    moved = remote.push("release")
    try:
        found = on_ref(machine, remote)
        found.tick()
        assert machine.calls == [] and found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    finally:
        process.kill()


def test_update_ignores_a_surviving_live_check(machine, remote, tmp_path):
    checks = CommandCheck(state=tmp_path / "checks")
    connect = machine.connect
    machine.connect = lambda loaded, repository: replace(connect(loaded, repository), command=checks)
    checks.start("old", tmp_path, "exec sleep 60")
    machine.journal(1).append({"started": "checks", "handle": "old", "runs": "command", "source": "engine"})
    machine.tracker.add(1)
    remote.clone()
    moved = remote.push("release")
    try:
        found = on_ref(machine, remote)
        found.tick()
        assert machine.calls == [] and found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    finally:
        checks.kill("old")


def test_update_exits_after_update_wait_with_a_step_in_flight(machine, remote):
    pool = Held()
    machine.tracker.add(1)
    found = on_ref(machine, remote, pool=pool)
    found.tick()
    moved = remote.push("release")
    later(machine, found)                       # the step runs: waited for, and no new one starts
    assert found.exit_code is None and remote.head() == remote.first
    machine.time += 50
    found.tick()
    assert found.exit_code is None and remote.head() == remote.first
    machine.time += 80                          # 130 s since the move was seen
    found.tick()
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    pool.release()


def test_hub_update_exits_after_update_wait_with_a_step_in_flight(machine, remote):
    pool = Held()
    machine.tracker.add(1)
    found = on_ref(machine, remote, pool=pool)
    found.tick()
    found.tick()
    moved = remote.push("release")
    assert found.update_to(moved) is False      # the step is in flight: waited for
    assert found.exit_code is None
    machine.time += 130
    found.update_to(moved)                      # past `daemon.update_wait`: the exit cuts the step off
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    pool.release()


def test_update_deadline_stays_at_first_move_when_head_moves_again(machine, remote):
    pool = Held()
    machine.tracker.add(1)
    found = on_ref(machine, remote, pool=pool)
    found.tick()
    remote.push("release")
    later(machine, found)
    machine.time += 100
    moved = remote.push("release")
    found.tick()
    assert found.exit_code is None and remote.head() == remote.first
    machine.time += 20
    found.tick()
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    pool.release()


def test_canceled_ref_update_does_not_expire_fleet_update(machine, remote):
    pool = Held()
    machine.tracker.add(1)
    found = on_ref(machine, remote, pool=pool)
    found.tick()
    remote.push("release")
    later(machine, found)
    machine.set(remote.settings().replace("[queue]", "restart_on_update = false\n[queue]"))
    later(machine, found)
    machine.time += 121
    assert found.update_to(remote.first) is False
    pool.release()


def test_serve_wakes_at_update_deadline_and_does_not_sleep_after_exit(machine, remote, monkeypatch):
    pool = Held()
    machine.tracker.add(1)
    found = on_ref(machine, remote, pool=pool)
    found.tick()
    moved = remote.push("release")
    found.look_at_code()
    machine.time += 119
    waits = []

    class Kick:
        def wait(self, timeout):
            waits.append(timeout)
            machine.time += timeout
            if len(waits) > 2:
                raise AssertionError("serve did not exit")
        def clear(self):
            pass
        def set(self):
            pass

    found.kick = Kick()
    found.pool.shutdown = lambda wait: None
    monkeypatch.setattr(api.Server, "start", lambda self: (_ for _ in ()).throw(OSError("port taken")))
    found.serve(threading.Event())
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    assert waits == [1]
    pool.release()


def test_update_wait_is_a_setting(machine, remote):
    pool = Held()
    machine.tracker.add(1)
    machine.set(remote.settings().replace("[queue]", "update_wait = 0\n[queue]"))
    remote.clone()
    found = machine.daemon(pool=pool)
    found.tick()
    moved = remote.push("release")
    later(machine, found)
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    pool.release()


def test_leave_stops_bridges_and_exits_with_the_code(machine, monkeypatch):
    seen = []
    monkeypatch.setattr(daemon.bridge, "stop_all", lambda: seen.append("stopped"))
    monkeypatch.setattr(daemon.os, "_exit", lambda code: seen.append(code))
    machine.daemon().leave(75)
    assert seen == ["stopped", 75]


def test_install_clones_runtime_at_ref(machine, remote, tmp_path, monkeypatch):
    git(remote.work, "tag", "v1")
    git(remote.work, "push", "origin", "v1")
    remote.push("main", "release")
    monkeypatch.setattr(versions, "source_of", lambda root=None: remote.work)
    machine.set(remote.settings("v1"))
    daemon.install(machine.machine, tmp_path / "units")
    assert remote.head() == remote.first and daemon.Checkout(remote.runtime / "vataga").head() == remote.first
    daemon.install(machine.machine, tmp_path / "units")                 # an existing clone is left to the daemon
    assert remote.head() == remote.first


def test_unit_pythonpath_is_runtime_path(machine, remote, tmp_path, monkeypatch):
    monkeypatch.setattr(versions, "source_of", lambda root=None: remote.work)
    machine.set(remote.settings())
    unit = daemon.install(machine.machine, tmp_path / "units").read_text()
    assert f"Environment=PYTHONPATH={remote.runtime}\n" in unit


def test_start_line_and_report_name_running_commit(machine, remote, monkeypatch):
    remote.clone()
    machine.set(remote.settings())
    lines = []
    monkeypatch.setattr(daemon.Daemon, "serve", lambda self, stop: None)
    monkeypatch.setattr(daemon.orphans, "spawn", lambda *args: None)
    monkeypatch.setattr(daemon.signal, "signal", lambda *args: None)
    monkeypatch.setattr(daemon.Daemon, "leave", lambda self, code: None)
    monkeypatch.setenv("HOME", str(machine.root))
    monkeypatch.setenv("XDG_STATE_HOME", str(machine.state))
    daemon.run_daemon(machine.machine, log=lines.append)
    assert any("daemon started" in line and remote.first in line for line in lines)
    found = machine.daemon()
    status, report = api.get_report(SimpleNamespace(daemon=found, loaded=found.loaded), {}, {}, b"")
    assert status == 200 and report["commit"] == remote.first


def test_an_unreachable_remote_is_no_notice(machine, remote, tmp_path):
    found = on_ref(machine, remote)
    lines = []
    found.log = lines.append
    away = remote.bare.rename(tmp_path / "away.git")
    machine.tracker.add(1)
    found.tick()
    assert not notices(machine) and machine.calls == [1] and any("could not be read" in line for line in lines)
    away.rename(remote.bare)
    machine.finish(1)
    moved = remote.push("release")
    later(machine, found)
    later(machine, found)
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved


def test_a_stalled_remote_is_cut_off(remote):
    remote.clone()
    git(remote.runtime, "config", "core.sshCommand", "exec sleep 30 #")
    git(remote.runtime, "remote", "set-url", "origin", "ssh://nowhere/repo")
    checkout = daemon.Checkout(remote.runtime / "vataga")
    checkout.timeout = 0.5
    began = time.monotonic()
    with pytest.raises(daemon.Unreachable, match="longer than 0.5 s"):
        checkout.resolve("origin", "release")
    assert time.monotonic() - began < 10


def test_the_git_timeout_is_a_setting(machine, remote):
    machine.set(remote.settings().replace("[queue]", "code_git_timeout = 7\n[queue]"))
    remote.clone()
    found = machine.daemon()
    found.tick()
    assert found.checkout.timeout == 7


def test_update_proceeds_with_a_chat_reply_in_flight(machine, remote):
    remote.clone()
    moved = remote.push("release")
    found = on_ref(machine, remote)
    found.chatting[f"{REPOSITORY}#1"] = Future()         # a flush that is still running: a turn the next daemon reads
    found.tick()
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved


def test_turning_the_restart_off_releases_a_due_update(machine, remote):
    remote.clone()
    machine.tracker.add(1)
    machine.tracker.add(2)
    pool = Held()
    found = on_ref(machine, remote, pool=pool)
    found.tick()                                         # the step of one task is in flight: the update waits for it
    remote.push("release")
    later(machine, found)
    assert not found.exit_code and len(pool.waiting) == 1
    machine.set(remote.settings().replace("[queue]", "restart_on_update = false\n[queue]").replace("parallel = 1", "parallel = 2"))
    later(machine, found)
    later(machine, found)
    assert len(pool.waiting) == 2 and found.exit_code is None and remote.head() == remote.first      # the other task is dispatched
    pool.release()


def test_a_remote_lost_during_the_update_is_tried_again_at_the_next_poll(machine, remote, tmp_path):
    remote.clone()
    machine.tracker.add(1)
    pool = Held()
    found = on_ref(machine, remote, pool=pool)
    found.tick()                                                 # the step in flight keeps the update due
    moved = remote.push("release")
    lines = []
    found.log = lines.append
    later(machine, found)
    away = remote.bare.rename(tmp_path / "away.git")
    pool.release()
    found.tick()
    found.tick()
    assert not notices(machine) and machine.calls == [1] and found.exit_code is None
    assert len([line for line in lines if "the update failed, trying again" in line]) == 1     # not at every tick
    away.rename(remote.bare)
    later(machine, found)
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved and machine.calls == [1]


def test_a_failed_fetch_is_one_notice_and_dispatch_goes_on(machine, remote):
    remote.clone()
    moved = remote.push("release")
    blocked = remote.runtime / ".git" / "FETCH_HEAD"                    # `ls-remote` answers, `fetch` cannot write
    blocked.unlink(missing_ok=True)
    blocked.mkdir()
    machine.tracker.add(1)
    found = on_ref(machine, remote)
    found.tick()
    found.tick()
    assert machine.calls == [1]
    later(machine, found)
    later(machine, found)
    assert found.exit_code is None and remote.head() == remote.first
    assert [e["asked"] for e in notices(machine)] == [daemon.NOT_UPDATED]
    assert "release" in notices(machine)[0]["reason"] and "FETCH_HEAD" in notices(machine)[0]["reason"]
    machine.finish(1)
    later(machine, found)
    later(machine, found)                                               # no step runs: fetched, and failed, again
    assert found.exit_code is None and [e["asked"] for e in notices(machine)] == [daemon.NOT_UPDATED]
    blocked.rmdir()
    for _ in range(3):
        later(machine, found)
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    assert inbox.open_ask(Journal(REPOSITORY, 0, machine.state).read()) is None


def test_an_error_after_the_update_releases_the_chat_gate(machine, remote, monkeypatch):
    remote.clone()
    moved = remote.push("release")
    found = on_ref(machine, remote)

    def broken(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(found, "close_refusal", broken)
        with pytest.raises(OSError, match="disk full"):
            found.tick()
    assert found.chat_gate is None and found.exit_code is None
    found.tick()
    assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved


@pytest.mark.parametrize("error", [daemon.FetchFailed, daemon.CannotUpdate, daemon.Unreachable, OSError])
def test_a_chat_message_queued_during_a_failed_update_is_sent_when_it_ends(machine, remote, monkeypatch, error):
    remote.clone()
    remote.push("release")
    found = on_ref(machine, remote)
    sent, queued = [], []
    monkeypatch.setattr(chat, "turn", lambda *args, **options: sent.append(args) or ("hello", None))
    monkeypatch.setattr(inbox, "chat_target", lambda *args: ("model", "session", None))
    monkeypatch.setattr(isolation, "required", lambda *args: False)
    engine = found.engine(REPOSITORY)
    ref = refs.parse(engine.loaded, f"{REPOSITORY}#1")

    def update(*args):
        done = found.chatting[ref.text()] = Future()        # an earlier flush that ended and is not yet harvested
        done.set_result(None)
        queued.append(chat.send(engine, ref, "hi"))
        raise error("failed")

    monkeypatch.setattr(found.checkout, "update", update)
    if error is OSError:
        with pytest.raises(OSError, match="failed"):
            found.tick()
    else:
        found.tick()
    assert [message["state"] for message in queued] == ["queued"] and found.exit_code is None
    assert len(sent) == 1 and chat.get(engine, ref, queued[0]["id"])["state"] == "replied"


class Deferred:
    """A pool that keeps the work until the test runs it: a chat flush in flight."""

    def __init__(self):
        self.waiting = []

    def submit(self, function, *args):
        future = Future()
        self.waiting.append((future, function, args))
        return future

    def run(self):
        waiting, self.waiting = self.waiting, []
        for future, function, args in waiting:
            try:
                future.set_result(function(*args))
            except BaseException as error:
                future.set_exception(error)


def chat_of(machine, found, monkeypatch, number=7):
    """The reference `demo#<number>` with a session to talk to and the turn answered `hello`; `(engine, ref, sent)`."""
    sent = []
    monkeypatch.setattr(chat, "turn", lambda *args, **options: sent.append(args) or ("hello", None))
    monkeypatch.setattr(inbox, "chat_target", lambda *args: ("model", "session", None))
    monkeypatch.setattr(isolation, "required", lambda *args: False)
    engine = found.engine(REPOSITORY)
    return engine, refs.parse(engine.loaded, f"{REPOSITORY}#{number}"), sent


def test_chat_takes_slot(machine, monkeypatch):
    pool = Deferred()
    found = machine.daemon(pool=pool)
    engine, ref, sent = chat_of(machine, found, monkeypatch)
    message = chat.send(engine, ref, "hi", flush_now=False)
    assert message["state"] == "queued" and sent == [] and found.held_slots() == 0
    found.ask_chat(ref)
    found.flush_waiting_chats()
    assert found.held_slots() == 1 and found.held_slots(REPOSITORY) == 1 and found.free_for(REPOSITORY) == 0     # `parallel` is 1
    pool.run()
    assert found.held_slots() == 0 and chat.get(engine, ref, message["id"])["state"] == "replied"


def test_chat_waits_for_slot(machine, monkeypatch):
    machine.tracker.add(1)
    found = machine.daemon()
    engine, ref, sent = chat_of(machine, found, monkeypatch)
    found.tick()
    assert machine.calls == [1] and found.free_for(REPOSITORY) == 0         # the only slot is the task's
    message = chat.send(engine, ref, "hi", flush_now=False)
    found.ask_chat(ref)
    found.tick()
    found.tick()
    assert chat.get(engine, ref, message["id"])["state"] == "queued" and sent == []
    machine.finish(1)
    found.tick()                                                            # the agent exit frees the slot: the message goes
    assert chat.get(engine, ref, message["id"])["state"] == "replied" and len(sent) == 1 and found.chat_waiting == {}


def test_chat_and_dispatch_never_exceed_parallel(machine, monkeypatch):
    machine.tracker.add(1)
    pool = Deferred()
    found = machine.daemon(pool=pool)
    engine, ref, sent = chat_of(machine, found, monkeypatch)
    chat.send(engine, ref, "hi", flush_now=False)
    found.ask_chat(ref)
    found.tick()                                                            # one free slot, a dispatch and a chat flush ask for it
    assert len(machine.calls) + len(found.chatting) == 1 and found.held_slots() == 1
    pool.run()
    found.tick()
    pool.run()                                                              # the step the tick dispatched
    assert machine.calls == [1] and len(sent) == 1


def slow_chat(machine, found, monkeypatch):
    """A chat message of task 1 sent as the API and the hub's relay send it, not by the daemon; `(thread, reply event)`."""
    replying, reply = threading.Event(), threading.Event()

    def turn(*args, **options):
        args[7]()                                   # the run is started: the send gate is let go
        replying.set()
        reply.wait(30)
        return "hello", None

    monkeypatch.setattr(chat, "turn", turn)
    monkeypatch.setattr(inbox, "chat_target", lambda *args: ("model", "session", None))
    monkeypatch.setattr(isolation, "required", lambda *args: False)
    engine = found.engine(REPOSITORY)
    thread = threading.Thread(target=chat.send, args=(engine, refs.parse(engine.loaded, f"{REPOSITORY}#1"), "hi"), daemon=True)
    thread.start()
    assert replying.wait(10)
    return thread, reply


def test_update_proceeds_while_a_chat_turn_the_daemon_did_not_start_runs(machine, remote, monkeypatch):
    remote.clone()
    moved = remote.push("release")
    found = on_ref(machine, remote)
    thread, reply = slow_chat(machine, found, monkeypatch)
    try:
        found.tick()
        assert found.exit_code == daemon.RESTART_CODE and remote.head() == moved
    finally:
        reply.set()
        thread.join(10)


def test_no_chat_message_is_sent_once_the_code_is_updated(machine, remote, monkeypatch):
    remote.clone()
    remote.push("release")
    found = on_ref(machine, remote)
    found.tick()
    assert found.exit_code == daemon.RESTART_CODE
    sent = []
    monkeypatch.setattr(chat, "turn", lambda *args, **options: sent.append(args) or ("hello", None))
    monkeypatch.setattr(inbox, "chat_target", lambda *args: ("model", "session", None))
    engine = found.engine(REPOSITORY)
    message = chat.send(engine, refs.parse(engine.loaded, f"{REPOSITORY}#1"), "hi")
    assert message["state"] == "queued" and not sent                    # the next daemon sends it, once


@pytest.mark.parametrize("annotated", [False, True])
def test_a_failed_checkout_leaves_head(remote, annotated):
    remote.clone()
    (remote.work / "new").write_text("pushed")
    git(remote.work, "add", "new")
    remote.push("release")
    git(remote.runtime, "checkout", "--detach")
    if annotated:                                       # on a commit that is not the local branch's
        git(remote.runtime, "commit", "--allow-empty", "-m", "elsewhere")
    before = remote.head()
    (remote.runtime / "new").write_text("untracked, in the way")
    with pytest.raises(daemon.CannotUpdate):
        daemon.Checkout(remote.runtime / "vataga").update("origin", "release")
    assert remote.head() == before and git(remote.runtime, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"


@pytest.mark.parametrize("ending", ["dropped", "failed"])
def test_chat_messages_held_at_start_are_sent_when_the_update_ends_without_a_restart(machine, remote, monkeypatch, ending):
    remote.clone()
    machine.tracker.add(1)
    pool = Held()
    found = on_ref(machine, remote, pool=pool)
    found.tick()                                         # a step in flight: the update is due at start and stays due
    remote.push("release")
    if ending == "failed":
        (remote.runtime / "vataga" / "__init__.py").write_text("dirty")
    flushed, seen, stop, tick = [], [], threading.Event(), found.tick
    found.flush_chats = lambda: flushed.append(True)

    def ticking():
        tick()
        seen.append(len(flushed))
        if len(seen) == 1 and ending == "dropped":
            machine.set(remote.settings().replace("[queue]", "restart_on_update = false\n[queue]"))
        elif len(seen) == 1:
            pool.release()
        machine.time += 61
        if len(seen) == 4:
            stop.set()
        found.kick.set()

    def taken(self):
        raise OSError("the port is taken")

    monkeypatch.setattr(api.Server, "start", taken)
    found.tick, found.pool.shutdown = ticking, lambda wait: None
    found.serve(stop)
    assert seen[0] == 0 and flushed == [True] and found.exit_code is None


# ---- per repository: mode, schedule, slot cap

OTHER = "other"


class Two(Machine):
    """`demo` and `other`, each with its own tracker. Numbers are unlike in the two, so `calls` tells them apart."""

    def __init__(self, root, queue="parallel = 4", demo="", other=""):
        super().__init__(root)
        self.other = FakeTracker()
        self.configure(queue, demo, other)

    def configure(self, queue="parallel = 4", demo="", other=""):
        self.set(f'{demo}\n[repositories.{OTHER}]\nengine = "new"\ntracker = "github:acme/other"\n{other}\n[queue]\n{queue}\n'
                 '[daemon]\nsafety_interval = 100000000\n')

    def connect(self, loaded, repository):
        engine = super().connect(loaded, repository)
        return replace(engine, tracker=self.other) if repository == OTHER else engine


def running(found):
    return found.slots_in_use(REPOSITORY), found.slots_in_use(OTHER)


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Two(tmp_path)


def test_paused_repository_starts_nothing_other_starts(two):
    two.configure(demo='mode = "pause"')
    two.tracker.add(1)
    two.other.add(11)
    found = two.daemon()
    found.tick()
    assert two.calls == [11]
    assert not found.may_start(REPOSITORY) and found.may_start(OTHER)


def test_a_repositorys_own_mode_wins_over_the_queues(two):
    two.configure(queue='parallel = 4\nmode = "pause"', demo='mode = "always"')
    two.tracker.add(1)
    two.other.add(11)
    two.daemon().tick()
    assert two.calls == [1]


def test_paused_repository_finishes_running_step_holds_next(two):
    two.tracker.add(1)
    found = two.daemon()
    found.tick()
    two.configure(demo='mode = "pause"')
    found.tick()
    two.finish(1)
    found.tick()
    found.tick()
    assert two.calls == [1, 1]
    assert [e["step"] for e in two.journal(1).read() if "step" in e] == ["worker"]


@pytest.mark.parametrize("hour, started", [(23, [1]), (12, [11]), (20, [])])
def test_two_schedules_each_start_in_own_window(two, hour, started):
    two.configure(demo='mode = "schedule"\nschedule = ["22:00-07:00"]', other='mode = "schedule"\nschedule = ["09:00-17:00"]')
    two.clock_now = datetime(2026, 12, 4, hour, 30)
    two.tracker.add(1)
    two.other.add(11)
    two.daemon().tick()
    assert two.calls == started


def test_a_repositorys_schedule_window_must_be_hours_and_minutes(two):
    two.configure(demo='schedule = ["night"]')
    with pytest.raises(settings.SettingsError, match="repositories.demo.schedule"):
        settings.load(None, two.machine, shipped=shipped.DIR)


def test_caps_3_and_2_under_4_never_exceeded_free_slot_shared(two):
    two.configure(demo="parallel = 3", other="parallel = 2")
    for number in (1, 2, 3, 4):
        two.tracker.add(number)
    for number in (11, 12, 13):
        two.other.add(number)
    found = two.daemon()
    seen = []
    found.tick()
    for number in (1, 2, 3, 4, 11, 12, 13):
        demo, other = running(found)
        seen.append((demo, other))
        assert demo <= 3 and other <= 2 and demo + other <= 4
        two.finish(number)
        found.tick()
        found.tick()
    assert seen[0] == (3, 1)
    assert (2, 2) in seen or (1, 2) in seen             # what `demo` leaves free `other` takes, up to its cap


def test_a_capped_repository_leaves_the_rest_to_the_other(two):
    two.configure(demo="parallel = 1")
    for number in (1, 2):
        two.tracker.add(number)
    for number in (11, 12, 13, 14):
        two.other.add(number)
    found = two.daemon()
    found.tick()
    assert running(found) == (1, 3)
    assert found.free_for(REPOSITORY) == 0 and found.free_for(OTHER) == 0 and found.free_slots() == 0


def test_fleet_heartbeat_free_slots_unchanged(two):
    two.configure(demo="parallel = 1")
    two.tracker.add(1)
    found = two.daemon()
    found.tick()
    heartbeat = runner.Runner(found.loaded, found.state, two.engine_file)
    heartbeat.publish(found)
    assert (heartbeat.snapshot["slots_free"], heartbeat.snapshot["slots_total"]) == (3, 4)      # no repository cap in it
    assert found.free_slots() == 3 and found.free_for(REPOSITORY) == 0 and found.free_for(OTHER) == 3


def test_multi_agent_reference_counts_each_slot(machine):
    fork, found = forked(machine, 4)
    found.tick()
    assert fork.started() == ["a", "b"]
    assert found.slots_in_use(REPOSITORY) == 2 and found.free_slots() == 2


def test_pending_launch_reserves_slot_against_other_reference(machine):
    machine.set("[queue]\nparallel = 2\n[daemon]\nsafety_interval = 100000000\n")
    machine.tracker.add(1)
    Fork(machine)
    pool = Held()
    found = machine.daemon(pool=pool)
    found.tick()
    pool.release()
    found.tick()                                        # `a` runs, the step that launches `b` is dispatched
    assert found.flying == {f"{REPOSITORY}#1": 1} and len(pool.waiting) == 1
    assert found.slots_in_use(REPOSITORY) == 2 and found.free_slots() == 0
    machine.tracker.add(2)
    poll_again(machine, found)
    assert len(pool.waiting) == 1


def test_the_queue_header_names_each_repository(two):
    two.configure(demo='mode = "schedule"\nschedule = ["22:00-07:00"]\nparallel = 3', other="")
    two.tracker.add(1)
    two.other.add(11)
    found = two.daemon()
    found.tick()
    rows = found.repository_rows()
    assert rows == [{"name": "demo", "mode": "schedule", "schedule": ["22:00-07:00"], "parallel": 3, "in_use": 0},
                    {"name": "other", "mode": "always", "schedule": [], "parallel": 4, "in_use": 1}]
    lines = daemon.render_queue(found.loaded, [], {"repositories": rows})
    assert lines[1:3] == ["demo  mode: schedule (22:00-07:00)  parallel: 3  in use: 0", "other  mode: always  parallel: 4  in use: 1"]
    without = [{key: value for key, value in row.items() if key != "in_use"} for row in rows]      # no daemon answers
    assert daemon.render_queue(found.loaded, [], {"repositories": without})[2] == "other  mode: always  parallel: 4"


# ---- the two waits for a model: a closed pool, and settings that leave none at or above the floor

POOLS = """[queue]
parallel = 1
[providers.box]
kind = "local"
url = "http://127.0.0.1:1/v1"
timeout = 2
[providers.paid]
kind = "api_key"
budget = 1
spent = 0
"""


def choosing(machine):
    """The daemon's steps are real ones of the engine up to the worker: its own settings and `providers.choose`."""
    stepped = {}

    def step(engine, ref):
        if ref.id not in stepped:
            folder = machine.root / f"world-{ref.id}"
            folder.mkdir()
            world = test_run.World(folder)
            stepped[ref.id] = world, test_run.Agent(world, {"worker": [("done", {})]}, running=99)
        world, agent = stepped[ref.id]
        inner = run.Engine(engine.loaded, engine.repository, test_run.Tracker(world), test_run.Host(world), test_run.Git(world),
                           agent, state=engine.state)
        return run.step(inner, ref)

    machine.by_ref = step


def agent_starts(machine):
    return [e for e in machine.journal(1).read() if e.get("runs") == "agent"]


def test_pool_wait_starts_after_pool_reopens_on_poll(machine, monkeypatch):
    up = [False]
    monkeypatch.setitem(providers.READERS, "local", lambda pool: endpoint.Reading(up[0], "ok" if up[0] else "refused"))
    machine.set(POOLS + '[roles.worker]\nmodels = ["box:q"]\n')
    choosing(machine)
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    assert [e["waiting_for"] for e in machine.journal(1).read() if "waiting" in e] == ["pool"] and not agent_starts(machine)
    up[0] = True
    machine.time += found.value("daemon.poll_interval")
    found.tick()
    assert [e["model"] for e in agent_starts(machine)] == ["box:q"]


def test_settings_wait_ignores_poll_and_starts_after_reload(machine):
    role = '[roles.worker]\ntier_min = "standard"\nmodels = ["paid:sonnet"]\n'
    machine.set(POOLS + role + '[model_rules.cheap]\nroles = ["worker"]\naction = "replace"\nmodels = ["box:q"]\n')
    choosing(machine)
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    assert [e["waiting_for"] for e in machine.journal(1).read() if "waiting" in e] == ["settings"]
    before = len(machine.calls)
    for _ in range(3):
        machine.time += found.value("daemon.poll_interval")
        found.tick()
    assert len(machine.calls) == before and not agent_starts(machine)
    machine.set(POOLS + role)
    found.tick()
    assert [e["model"] for e in agent_starts(machine)] == ["paid:sonnet"]


def test_a_lost_run_is_woken_at_once_not_at_the_next_poll(machine):
    machine.tracker.add(1)
    older_round(machine)

    def losing(engine, number):
        Journal(engine.repository, number, engine.state).append({"aborted": "merge", "lost": "process gone", "source": "engine"})
        return Outcome(Step("merge"), None, "lost")

    machine.behaviour = losing
    found = machine.core()
    found.tick()
    found.tick()                                    # the clock has not moved: no poll
    assert len(machine.calls) > 1


def test_what_cannot_be_told_is_charged_to_the_step_whose_recover_raised(machine, monkeypatch):
    machine.tracker.add(1)

    def raising(ctx, node, started):
        if node == "worker":
            raise processes.LeftoverUnknown("a process is left")
        return None

    def recovering(engine, number):
        journal = Journal(engine.repository, number, engine.state)
        if not journal.read():
            journal.append({"started": "worker", "handle": "a", "source": "engine"})
            journal.append({"started": "reviewer", "handle": "b", "source": "engine"})
        monkeypatch.setattr(run, "executor", lambda ctx, node: SimpleNamespace(recover=raising))
        run.recover(SimpleNamespace(entries=journal.read(), token=""))

    machine.behaviour = recovering
    found = machine.daemon(checkout=SimpleNamespace(head=lambda: "c1", folder=None))
    found.tick()
    [error] = [e for e in machine.journal(1).read() if "error" in e]
    assert error["error"] == "worker" and error["engine"] == found.started_at == "c1"


class StopFlow:
    tags = staticmethod(TASK_TAGS)

    @staticmethod
    def on_end():
        return "cleanup"


def test_a_round_ended_by_the_owners_stop_stays_work_while_the_task_is_open_and_ends_with_the_tracker_closing_it():
    stopped = [{"step": "worker", "result": "ok"}, {"action": "stop", "aborted": [], "reason": "stopped by the owner", "source": "owner"},
               {"ended": "stopped by the owner"}, {"step": "cleanup", "result": "ok"}]
    stored, ref = store.load(None), SimpleNamespace(text=lambda: "o/r#1")
    assert not daemon.work_ended(ref, stopped, StopFlow, SimpleNamespace(closed=False), stored)
    assert daemon.work_ended(ref, stopped, StopFlow, SimpleNamespace(closed=True), stored)


# ---- an idle watch pass costs a bounded amount of work per task (SP-1277)

def test_an_idle_watch_pass_looks_once_at_each_journal_and_asks_the_slots_once_per_repository(machine, monkeypatch):
    for number in range(1, 31):
        machine.tracker.add(number)
    machine.set("[queue]\nparallel = 1\n")
    found = machine.daemon()
    for _ in range(3):
        found.tick()
        machine.time += 61
    found.next_poll = machine.time + 10 ** 6
    assert len(found.woken) > 5                     # tasks wait for the only slot: every pass looks at them
    stats, slots = [], []
    original = Path.stat
    monkeypatch.setattr(Path, "stat", lambda self, **kw: (stats.append(str(self)) if self.suffix == ".jsonl" else None, original(self, **kw))[1])
    held = daemon.Daemon.held_slots
    monkeypatch.setattr(daemon.Daemon, "held_slots", lambda self, *a: (slots.append(1), held(self, *a))[1])
    machine.time += 2
    found.tick()
    assert len(stats) <= len(found.known) + 2         # one look at each journal (and a few of the daemon's own), not one for each of the three passes over the tasks
    assert len(slots) <= 4                          # not one count of the held slots for each woken task


def test_a_read_of_a_task_asks_the_tracker_for_it_once(machine):
    from tests.engine.test_lists_read_nothing import counted
    calls = counted(machine)
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    calls.clear()
    known = found.known[f"{REPOSITORY}#1"]
    found.changed(found.engine(REPOSITORY), known)
    assert calls.count("task") == 1                 # the facts' read gives the task; nothing asks it again


def test_a_wake_in_a_watch_pass_makes_the_next_step_look_at_the_journal_again(machine):
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    reference = f"{REPOSITORY}#1"
    engine, known = found.engine(REPOSITORY), found.known[reference]
    found.looks = {}
    before = list(found.looked_at(engine, reference, known.ref)[0])
    machine.journal(1).append({"started": "worker", "handle": "h-late", "source": "engine"})
    assert list(found.looked_at(engine, reference, known.ref)[0]) == before         # the pass looked at it already
    found.wake(reference, "stopped by the owner")           # what a step of the pass that wrote to the journal does
    assert "h-late" in found.looked_at(engine, reference, known.ref)[0]


# ---- a task that waits for repair

def repairing(machine, keys):
    """A step of task N records that it comes to wait for the cause `keys[N]`, or, once `keys[N]` is None, that its step passed."""
    def behaviour(engine, number):
        journal = Journal(engine.repository, number, engine.state)
        if keys[number] is None:
            journal.append({"step": "push", "result": "ok", "source": "engine"})
            return Outcome(Wait("owner yes on merge"))
        journal.append({"repair": "push", "cause": "error", "key": keys[number], "source": "engine"})
        return Outcome(Wait("wait for repair"))
    machine.behaviour = behaviour


def repair_problems(machine):
    return {found.key: found.waiting for found in problems.open_problems(machine.state)}


def look_again(machine, found, *numbers):
    for number in numbers:
        found.wake(f"{REPOSITORY}#{number}", "a test")
    machine.time += 61
    found.tick()


def test_tasks_that_wait_for_repair_for_one_cause_are_one_problem(machine):
    machine.set("[queue]\nparallel = 3\n")
    for number in (1, 2, 3):
        machine.tracker.add(number)
    keys = {1: "OSError:run.push", 2: "OSError:run.push", 3: "stands down:refused"}
    repairing(machine, keys)
    found = machine.daemon()
    found.tick()
    assert repair_problems(machine) == {"repair:OSError:run.push": (f"{REPOSITORY}#1", f"{REPOSITORY}#2"),
                                        "repair:stands down:refused": (f"{REPOSITORY}#3",)}
    keys[1] = None
    look_again(machine, found, 1)
    assert repair_problems(machine)["repair:OSError:run.push"] == (f"{REPOSITORY}#2",)     # task 2 waits on
    keys[2] = None
    look_again(machine, found, 2)
    assert list(repair_problems(machine)) == ["repair:stands down:refused"]


def test_the_notice_of_a_cause_an_earlier_engine_left_is_closed(machine):
    machine.journal(0).append({"asked": "waits for repair: k: x#1", "token": "repair:k", "tasks": ["x#1"], "options": {}, "head": None,
                               "reason": "r", "source": "daemon"})
    machine.core().tick()
    assert inbox.open_asks(machine.journal(0).read()) == []


@pytest.mark.parametrize("text, named", [("", []), ("[daemon]\nfailures = 10\n", ["daemon.failures"]),
                                         ("[daemon]\nlost_limit = 10\nfailures = 10\n", ["daemon.failures", "daemon.lost_limit"])])
def test_the_load_says_once_that_new_rounds_do_not_read_a_set_failure_limit(tmp_path, text, named):
    machine, lines = Machine(tmp_path, text), []
    found = daemon.Daemon(machine.machine, state=machine.state, connect=machine.connect, step=machine.step, pool=Inline(), log=lines.append)
    found.engine(REPOSITORY)        # the repository's own load reads the same file
    found.reload(force=True)
    found.engine(REPOSITORY)
    said = [line for line in lines if "new rounds do not read" in line]
    assert [line.split(": ")[2].split()[0] for line in said] == named
    assert all(str(machine.engine_file) in line for line in said)
