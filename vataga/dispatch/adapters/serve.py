"""The core: the process that steps the repositories whose settings say `core = "pull"`.

One per machine (`<state>/core/lock`). It finds the tasks of a pulled repository with a discovery pass, makes a task ready by an event, takes the
ready tasks into free slots under a lease, steps them on its own pool and applies each outcome in one transaction of its store. Its loop makes no
outside call: a step and a pass run on the pool, and the work that polls an agent or connects (`work`) runs on a thread of its own (`turns`), so
that the loop goes on finding the steps that hang (`hang_the_slow`) while a poll blocks. The journals stay the truth: a store that is gone is made again from them,
and a restart of the core stops nothing (a new epoch takes back the leases of the machine's earlier ones at once).

`Core.tick` is `hang_the_slow` and `work` in turn; `serve` runs `work` on its own thread and `hang_the_slow` on the asyncio loop until it is told to stop.
The first step of a task reads the queue once more (`Core.begin`), on a runner too.
A told stop ends within `daemon.stop_wait`, whatever still runs (`serve_until_stopped`).
"""
import asyncio
import errno
import fcntl
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from vataga import shipped
from vataga.dispatch.adapters.store import HELD_SLOTS, NO_GENERATION, Store
from vataga.dispatch.adapters import facts, front, hub, jobs, notices, remote as hub_link, runs
from vataga.dispatch.adapters.door import Door
from vataga.dispatch.adapters.listened import Listened
from vataga.dispatch.application import ready as events
from vataga.dispatch.application.restore import restore
from vataga.dispatch.application.leases import inherit_leases, renew_leases, return_expired, take_ready
from vataga.dispatch.application import failures as failed_steps
from vataga.dispatch.application import problems as problem_cases
from vataga.dispatch.application import needs as need_cases
from vataga.dispatch.domain.lease import Executor, Lease
from vataga.dispatch.domain.ready import after, order
from vataga.engine import bridge, chat, daemon, findings, inbox, migrations, orphans, processes, problems, queue_tree, refs, run, settings, stopping, take, trackers, webhooks, works_on
from vataga.intake.application.hooks import record_hook
from vataga.intake.start import open_intake
from vataga.engine import machine_check as machines
from vataga.engine.adapters import github
from vataga.engine.agent import FAILED
from vataga.engine.writes import context
from vataga.engine.decisions import Ask, Step, Wait
from vataga.engine.fleet import channel
from vataga.engine.journal import Journal, state_root
from vataga.engine.ports import Epic, QueueEntry
from vataga.engine.writes import held, ledger, verify

LOCK_HELD = 3           # the exit of `vataga engine core` when another core holds the lock
HUNG = "step hung"      # the kind of the notice of a step past `core.step_timeout`
POOL = "pool hung"      # the token of the notice that every thread of the pool is hung
READ_HOLD = 60          # seconds a slot is kept for a task whose step waits for the facts it asked for, so a source that does not answer holds nothing long
LEFT = object()         # the end of a flight that began nothing: its task left the queue (`Core.begin`)


class AlreadyRunning(Exception):
    """Another core holds the lock of this state."""


def folder(state) -> Path:
    return (Path(state) if state is not None else state_root()) / "core"


@contextmanager
def serving(state):
    """Hold the core's lock; `AlreadyRunning` when another core holds it. Holding it proves that no earlier core of this machine runs."""
    path = folder(state) / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning(f"engine: a core is already running (lock {path})") from None
        yield


def running(state) -> bool:
    """Whether a core serves the state now."""
    try:
        with serving(state):
            return False
    except AlreadyRunning:
        return True


def read_queue(engine, now):
    """The tracker's queue as `works_on.QueueRead`, read from its port directly (no cache, no budget); None when no
    workflow of the repository starts from the queue. A read that fails raises: the pass fails and is made again at the next interval."""
    loaded, repository, tracker = engine.loaded, engine.repository, engine.tracker
    if not any(loaded.workflow_value(repository, w, "starts_from") in ("tracker queue", "epics") for w in refs.enabled(loaded, repository)):
        return None
    rows = tracker.queue()
    members = {}

    def entries_of(listed):
        found = []
        for entry in listed:
            if entry.kind == "task":
                task = entry.task
                is_epic = bool(tracker.epic_tasks(str(task.number))) if task.subtasks is None else task.subtasks > 0
                if is_epic:
                    entry = QueueEntry("epic", epic=Epic(str(task.number), task.title, task.state, task.status, task.url, task.body, task.updated, task.labels))
            if entry.kind == "epic":
                members[entry.epic.id] = tracker.epic_members(entry.epic.id)
            found.append(entry)
        return found

    if take.mode(loaded, repository) == take.ORDER:
        repairs = findings.repair_tasks(engine)
        named, unresolved = take.named(loaded, repository, tracker, repairs)
        entries = entries_of(named)
        unnamed = take.not_named(loaded, repository, rows, members, repairs)
        unresolved += take.without_tasks(loaded, repository, entries, members, repairs)
    else:
        entries, unnamed, unresolved = entries_of(rows), [], []
    tree = queue_tree.build(entries, members, None, now)
    for number in queue_tree.blockers_due(tree):
        tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
    for number in queue_tree.outside_due(tree):
        tree = queue_tree.with_outside(tree, tracker.task(number))
    return works_on.QueueRead(replace(tree, unnamed=tuple(unnamed), unresolved=tuple(unresolved)), entries, members)


def member_tasks(engine, queue) -> dict:
    """`{reference: Task}` of the members of the epics of the read `queue`, closed ones too."""
    rows = [task for members in (queue.members or {}).values() for task in members] if queue is not None else []
    return {reference: task for task in rows if (reference := works_on.member_text(engine, task.number)) is not None}


def tried_again(outcome, at):
    """A step that failed is tried again at `at` (`daemon.poll_interval` later), however long its repository waits between two passes."""
    if outcome.retry_at is not None or outcome.more:
        return outcome
    return replace(outcome, retry_at=at)


@dataclass
class Flight:
    """A step in flight on the pool, under its lease."""
    lease: object
    ref: object
    engine: object
    future: object
    started: float
    hung: bool = False


class Core:
    """`connect(loaded, repository)` makes the engine of a repository, `step(engine, ref)` is one step of one task (`run.step`); `pool` and `clock` are
    the tests' to set. `remote(what, body)` is the hub of a runner (`remote.client`): a runner takes, renews and reports its leases there, and
    looks for no work by itself."""

    def __init__(self, machine_file, *, state=None, connect=run.connect, step=run.step, pool=None, clock=time.time, log=print,
                 load=lambda *args, **kw: settings.load(*args, shipped=shipped.DIR, others_stop=True, **kw), machine=None, checkout=None, remote=None,
                 door=None, machine_check=None, local_time=datetime.now, lists_task=None):
        self.local_time = local_time      # the date and time the epics and the listed tasks are stamped with
        self.machine_file, self.state, self.connect, self.step = Path(machine_file), state, connect, step
        self.lists_task = lists_task or self.listed_now      # `(engine, ref)` -> whether the queue lists the task now
        self.check_machine_with = machine_check or (lambda *args: machines.causes(*args))     # `(loaded, repository, state, now)` -> the causes
        self.machine_causes, self.token_causes, self.next_check = {}, {}, {}      # by repository: what stops it from taking a task; when it is next looked at
        self.keeper = need_cases.Keeper()     # the needs of the machine (`jobs.keep_needs`)
        self.make_door, self.door = door, None     # `door(core)` makes the front door the core opens while it serves alone
        self.clock, self.log, self.load = clock, log, load
        self.loaded = load(None, self.machine_file)
        self.unread_said = set()     # the failure limits no round reads, said once
        daemon.report_old_keys(self.loaded, self.unread_said, log, "core")
        self.machine = machine or settings.machine_name(self.loaded)
        self.remote = remote or (hub_link.client(lambda: self.loaded, self.machine_file) if self.loaded.value("hub.url") else None)
        self.unreported = {}     # a runner's steps whose outcome the hub does not have yet: reference -> the body of `done`
        self.dropped = {}        # the tasks a runner lost, whose runs are being stopped: reference -> since when
        self.pool = pool or ThreadPoolExecutor(max_workers=self.loaded.value("queue.parallel") + self.loaded.value("core.spare_threads"),
                                               thread_name_prefix="core")
        self.workers = self.loaded.value("queue.parallel") + self.loaded.value("core.spare_threads")
        self.store, self.executor = None, None
        self.repair_order = {}      # repository -> the tasks of a repair its last pass joined to the order the queue is read in
        self.intake = None          # the cache of what the sources showed (`vataga.intake`): a step reads it, a pass fills it
        self.reading = {}           # the read of what a step waits for, by repository, in flight
        self.cache, self.flights, self.flying = {}, {}, {}      # engines by repository; steps in flight by reference; running agents of a held task
        self.unloaded = {}       # the repositories whose settings did not load at the last try
        self.connected = {}      # repository -> its last engine: the runs of a repository that stops meanwhile are watched through it
        self.failed_pass = set()        # the repositories whose last pass failed: an event does not bring the next one forward
        self.listened = {}              # repository -> what its tracker answered in its last pass, or the one under way (`Listened`)
        self.busy_until = {}            # by repository, when the source that ended its last pass may be asked: no pass starts before
        self.passing, self.next_pass, self.versions = {}, {}, {}      # the discovery pass in flight by repository, when each is next due, the version last found
        self.seen, self.next_look, self.next_renew, self.next_watch = daemon.settings_signature(self.machine_file, self.loaded), 0.0, 0.0, 0.0
        self.next_run_check = 0.0
        self.watching, self.reported, self.reaped = {}, {}, set()      # the runs of the held tasks: reference -> {handle: kind of run}; the handles whose end was an event; the leaders reaped
        self.pulled = set(self.pulled_in(self.loaded))
        self.turns, self.guard = ThreadPoolExecutor(max_workers=1, thread_name_prefix="core-turn"), threading.Lock()
        self.exit_code, self.pooled = None, None        # `pooled`: the repository whose journal 0 holds the notice that every thread is hung
        runtime = daemon.runtime_path(self.loaded)
        self.checkout = checkout or daemon.Checkout(runtime / "vataga" if runtime else None)
        self.started_at, self.moved_to, self.moved_at, self.next_head, self.chat_gate = self.checkout.head(), None, None, 0.0, None   # the commit the code runs at
        self.newer = set()      # the tasks that wait on a run of a newer release: they are stepped while it counts as running
        self.cursor, self.rounds, self.chat_wait, self.chatting = 0, set(), {}, {}      # the last event of the front door read; tasks whose stop or release goes on; chats to flush
        self.base_heads = {}     # repository -> {base branch: its head at the last pass}
        self.blocker_marks = {}  # repository -> {blocker: the length of its journal at the last pass}
        self.asked_facts = {}    # reference -> since when its step waits for the facts it asked a source for
        self.jobs, self.job_due, self.migrated, self.unmigrated = {}, {}, set(), {}       # the timed jobs in flight and when each is next due; the migrations
        self.leftovers_done = False     # the folders left unscrubbed are scrubbed once (`jobs.scrub_leftovers`)
        self.repairs, self.stepped = daemon.RepairProblems(), []     # as the daemon's: the causes tasks wait for, and the tasks stepped since
        self.next_holds, self.next_rules_waits, self.holds_closed = 0.0, 0.0, set()
        self.next_journals = 0.0
        self.started, self.idle_open = {}, set()        # per repository: when a step of it last started; whether journal 0 holds an open idle notice
        self.moved = set()       # the repositories where a step has started since the core began (`moving`)
        self.paused, self.pause_shown = set(), {}       # the repositories whose reads are paused; by repository, the reset its notice tells (None: no notice)
        self.next_safety = self.clock() + self.value("daemon.safety_interval")
        self.record_until = None        # while the finished runs found at a start are recorded and no queue is read: when that wait ends

    # ---- the start

    def pulled_in(self, loaded):
        return [name for name in loaded.names("repositories") if settings.handed_over(loaded, name)]

    def start(self):
        """End the watcher an earlier release left (it would stop the runs, as no daemon holds its lock), take the epoch, open the store, make it again from the journals when it is gone, and take back the leases of the machine's earlier
        epochs at once (holding the lock proves no earlier core runs)."""
        orphans.end_watcher(daemon.folder(self.state))
        base = folder(self.state)
        state = self.state if self.state is not None else state_root()
        self.store = Store(base / "core.db", ttl=self.loaded.value("lease.ttl"), keep=self.loaded.value("core.events_keep"),
                           **({"generation": hub.generations(state, self.loaded)} if hub.is_hub(self.loaded) else {}))
        if hub.is_hub(self.loaded) or self.remote:
            context.set_generation_source(self.generation_of)       # a step's writes carry its lease's generation
        self.intake = open_intake(base / "core.db", self.clock, self.log)
        now = self.clock()
        self.store.connection().execute("DELETE FROM hung")     # the threads of an earlier epoch died with its process
        self.executor = Executor(self.machine, self.store.take_epoch(self.machine, base / "epoch"))
        self.migrate()      # before any step, and before the store is made again from the journals
        if self.store.meta("restored") is None:
            count = restore(self.store, self.journals(self.pulled), bool(self.loaded.value("hub.port")), now)
            self.log(f"core: the store is made again from the journals: {count} tasks ready")
        if self.remote:
            inherit_leases(self.store, self.executor)
        else:
            held = [(lease.reference, lease.generation) for lease in self.store.leases() if lease.executor.machine == self.machine and lease.executor != self.executor]
            for item in renew_leases(self.store, self.executor, held, lambda reference: NO_GENERATION, now):
                self.log(f"core: the lease of {item.reference} is lost")
        self.watch_all()
        for lease in self.store.leases():
            if lease.executor == self.executor:
                self.look_at_runs(lease.reference, now, 1)      # a run it held may have ended while no core ran
        self.find_unrecorded(now)
        self.cursor = self.store.last_event()
        self.look_for_unfinished(self.pulled)
        self.log(f"core started: epoch {self.executor.epoch}, repositories {', '.join(sorted(self.pulled)) or 'none'}")

    def find_unrecorded(self, now):
        """Each task with a finished run its journal does not have is ready. Until they are stepped, for `daemon.start_record_wait` seconds at
        most, the queue is not read and nothing new starts (`records_only`, `end_recording`). A runner reads no queue."""
        if self.remote:
            return
        for reference, _entries in self.journals(self.pulled):
            if self.held_unmigrated(reference) or self.class_of(reference) != 0:
                continue
            lease = self.store.lease(reference)
            if lease is None or lease.executor == self.executor:        # another machine's task is its to record
                events.run_ended(self.store, reference, now)
                self.record_until = now + self.value("daemon.start_record_wait")

    def records_only(self):
        """Whether a step may only record what has finished: at a start, and while an update of the code waits."""
        return self.record_until is not None or self.holds_for_update()

    def end_recording(self, now):
        """After a dispatch: the records of the start are over when it left no step or read to wait for, or their time has passed."""
        if self.record_until is None:
            return
        if events.records_over(now, self.record_until, bool(self.reading), any(not flight.hung for flight in self.flights.values())):
            self.record_until = None

    def watch_all(self):
        """The runs of every task of the pulled repositories are watched: a core that starts finds the runs an earlier one left."""
        for reference, entries in self.journals(self.pulled):
            engine = self.engine(reference.rpartition("#")[0])
            if engine is not None:
                self.watch(reference, entries)
                self.say_newer(reference, engine, entries)

    def say_newer(self, reference, engine, entries):
        """A run a newer release started counts as running and nothing of it is read: its task is stepped once, to say why it waits."""
        ref = self.parsed(reference)
        if ref is not None and (run.newer_handles(engine, ref, entries) or chat.newer_turns(engine, ref)):
            self.newer.add(reference)
            self.run_is_over(reference, self.clock())      # its lease is let go, or no step would take it

    def journals(self, repositories):
        """`(reference, entries)` of every journal of the repositories."""
        found = []
        for repository, name in Journal.all(self.state):
            if repository not in repositories:
                continue
            try:
                ref = refs.of_name(self.loaded_of(repository), repository, name)
            except ValueError:      # a journal of no workflow of the settings: not the core's
                continue
            engine = self.engine(repository)
            if engine is not None and getattr(engine, "workflow", None) is None and engine.loaded.scheme(repository, ref.workflow) is None:
                continue        # a workflow of old `steps` only runs nothing: its leftover journal is no task
            try:
                found.append((ref.text(), Journal(repository, name, self.state).read()))
            except (ValueError, OSError) as error:      # one journal that cannot be read must not stop the others
                self.log(f"core: {ref.text()}: the journal is not read: {error}")
        return found

    def generation_of(self, reference):
        lease = self.store.lease(reference)
        return lease.generation if lease is not None and lease.executor == self.executor else NO_GENERATION

    def shutdown(self):
        if hub.is_hub(self.loaded) or self.remote:
            context.set_generation_source(None)
        self.close_door()
        jobs.stop_models(self)
        self.pool.shutdown(wait=False)
        self.turns.shutdown(wait=False)
        if self.store is not None:
            self.store.close()
        if self.intake is not None:
            self.intake.store.close()

    # ---- the engines

    def loaded_of(self, repository):
        return self.engine(repository).loaded if self.engine(repository) is not None else self.loaded

    def engine(self, repository):
        if repository not in self.cache:
            said = None
            try:
                try:
                    loaded = self.load(repository, self.machine_file)
                except settings.SettingsError as error:
                    said, self.unloaded[repository] = self.unloaded.get(repository), str(error)
                    daemon.tell_unloaded(repository, self.state, error, "core", datetime.fromtimestamp(self.clock(), timezone.utc))
                    raise
                self.unloaded.pop(repository, None)
                daemon.report_old_keys(loaded, self.unread_said, self.log, "core")
                daemon.report_unrepairable(loaded, repository, self.log)
                daemon.close_unloaded(repository, self.state, "core", datetime.fromtimestamp(self.clock(), timezone.utc))
                self.cache[repository] = self.connected[repository] = found = self.connect(loaded, repository)
                if hasattr(found, "intake"):        # a step reads the cache, a pass fills it
                    found.intake = self.intake
                found.commit = self.started_at or ""
                found.noted = lambda engine, ref, read: facts.note(self.state, engine, ref, read, self.clock())
            except Exception as error:      # a repository that cannot be reached must not stop the others
                if not isinstance(error, settings.SettingsError) or str(error) != said:     # settings that do not load are logged once
                    self.log(f"core: {repository}: {error}")
                return None
        return self.cache[repository]

    def engine_of_runs(self, repository):
        """The engine the runs of the repository are watched through, never stepped: its last one when its settings no longer load."""
        return self.engine(repository) or self.connected.get(repository)

    def value(self, key):
        return self.loaded.value(key)

    def unfinished(self):
        """The futures of the pool that still run: the interpreter's exit would wait for each of them."""
        found = (*(flight.future for flight in self.flights.values()), *self.passing.values(), *self.reading.values(), *self.jobs.values(),
                 *self.chatting.values())
        return [future for future in found if not future.done()]

    # ---- one turn

    def tick(self):
        self.hang_the_slow(self.clock())
        self.work()

    def work(self):
        """The part of a turn that may call outside (a poll of an agent, a connection): `serve` runs it on the `turns` thread."""
        now = self.clock()
        self.look_at_settings(now)
        self.tend_door(now)
        self.migrate()
        self.read_events(now)
        self.read_changes(now)
        self.harvest(now)
        self.watch_journals(now)
        self.watch_repairs()
        self.watch_holds(now)
        self.watch_rules_waits(now)
        self.show_problems(now)
        self.finish_rounds()
        self.look_at_code(now)
        self.watch_runs(now)
        self.check_machines(now)
        self.run_passes(now)
        self.read_what_is_waited_for(now)
        self.run_jobs(now)
        self.sweep(now)
        self.send_reports()
        self.renew(now)
        self.stop_lost(now)
        self.expire(now)
        self.flush_chats(now)
        self.dispatch(now)
        self.end_recording(now)
        self.watch_paused_reads()
        self.watch_idle_queues(now)      # after the dispatch: what starts in this turn has not stood still
        self.record_held()

    async def serve(self, stop):
        """Turn until `stop` (an Event) is set. `work` runs on its own thread; the loop only looks for the steps that hang, so a blocked poll
        never stops it."""
        loop = asyncio.get_running_loop()
        step = min(self.value("core.watch_interval"), 1)
        while not stop.is_set() and self.exit_code is None:
            turn = loop.run_in_executor(self.turns, self.work)
            while not turn.done():
                try:
                    self.hang_the_slow(self.clock())
                except Exception as error:
                    self.log(f"core: {error!r}")
                await asyncio.wait({turn}, timeout=step)
            try:
                turn.result()
            except Exception as error:      # the core outlives any one failing turn
                self.log(f"core: {error!r}")
            await loop.run_in_executor(None, stop.wait, step)

    # ---- the front door

    def tend_door(self, now):
        """The core answers the API, the bot and the chats itself."""
        if self.make_door is None:
            return
        try:
            if self.door is None:
                self.door = self.make_door(self)
            self.door.turn(now)
            asked = self.door.front.exit_code
            # code another process moved is `look_at_code`'s, after the steps; the door's own update has waited for them
            if asked is not None and (not self.flights or self.holds_for_update() or self.checkout.head() == self.started_at):
                self.exit_code = asked
        except Exception as error:      # the door failing must not stop the queue
            self.log(f"core: the front door: {error!r}")

    def holds_for_update(self):
        """Whether an update of the code is due, so that no step and no chat turn starts: the checkout moved, or the door is to move it."""
        front = self.door.front if self.door is not None else None
        return self.moved_to is not None or (front is not None and (front.moved_to is not None or front.update_asked is not None))

    def close_door(self):
        if self.door is not None:
            self.door.close()
            self.door = None

    # ---- the settings

    def look_at_settings(self, now):
        """Every `core.watch_interval` seconds: a change of the settings files is a `settings` event of every pulled repository, and a repository the
        owner took back (no `core = "pull"` any more) is let go: its leases released, its runs' marks removed."""
        if now < self.next_look:
            return
        self.next_look = now + self.value("core.watch_interval")
        found = daemon.settings_signature(self.machine_file, self.loaded)
        if found == self.seen:
            return
        self.seen = found
        try:
            loaded = self.load(None, self.machine_file)
            for repository in loaded.names("repositories"):
                try:
                    self.load(repository, self.machine_file)
                except settings.SettingsError as error:     # broken workflows stop their repository, which `engine` tells
                    if not settings.of_workflows(error, repository):
                        raise
        except (settings.SettingsError, OSError) as error:
            self.log(f"core: the settings changed but are not valid, the old ones stay: {error}")
            return
        before, self.loaded, self.cache = self.pulled, loaded, {}
        self.pulled = set(self.pulled_in(loaded))
        for repository in sorted(before - self.pulled):
            self.take_back(repository)
        added = self.pulled - before
        if added:
            restore(self.store, self.journals(added), bool(loaded.value("hub.port")), now)
            self.look_for_unfinished(added)
            self.watch_all()
        for repository in sorted(self.pulled - added):
            events.record_event(self.store, "settings", repository, None, {}, now)
        self.wait_for_the_queue()
        self.log("core: the settings changed: every task is ready")

    def wait_for_the_queue(self):
        """A task not begun was ready by what the old settings listed: it waits until a pass under the new ones lists it. A runner makes no
        pass, so its tasks are its hub's to choose."""
        if self.remote or self.store is None:       # no store: a core not started has made nothing ready
            return
        for item in self.store.ready():
            if item.repository not in self.pulled or self.begun(item.reference):
                continue
            with self.store.transaction() as tx:
                tx.drop_ready(item.reference)
            self.versions[item.reference] = None        # no version of a source equals it: listed again, it counts as changed
            self.next_pass[item.repository] = self.busy_until.get(item.repository, 0.0)

    def take_back(self, repository):
        """The repository is handed over no longer: no lease of it is held, no run is marked as the core's."""
        for reference, ref_repository, _workflow, _ended in self.store.refs(repository):
            self.unmark(reference)
        for reference in [r for r in (*self.flights, *self.flying) if r.rpartition("#")[0] == repository]:
            self.unmark(reference)
            self.flying.pop(reference, None)
        events.release(self.store, repository)
        for reference in [r for r in self.watching if r.rpartition("#")[0] == repository]:
            self.reaped -= self.watching.pop(reference).keys()
            self.reported.pop(reference, None)
        self.next_pass.pop(repository, None)
        self.busy_until.pop(repository, None)
        self.migrated.discard(repository)
        self.unmigrated.pop(repository, None)
        self.moved.discard(repository)
        self.paused.discard(repository)
        self.pause_shown.pop(repository, None)
        self.rounds = {reference for reference in self.rounds if reference.rpartition("#")[0] != repository}
        self.chat_wait = {reference: ref for reference, ref in self.chat_wait.items() if ref.repository != repository}
        self.log(f"core: {repository} is handed over no longer")

    # ---- the marks

    def mark(self, reference, engine, ref):
        """The runs of the task are the core's: `<run folder>/core`, which the watcher an earlier release left spares."""
        runs.mark(engine, Journal(ref.repository, ref.name(), self.state).read())

    def unmark(self, reference):
        try:
            repository = reference.rpartition("#")[0]
            engine = self.engine_of_runs(repository)
            if engine is None:
                return
            ref = refs.parse(engine.loaded, reference)
            runs.unmark(engine, Journal(repository, ref.name(), self.state).read())
        except (ValueError, OSError) as error:
            self.log(f"core: the marks of {reference} are not removed: {error}")

    # ---- the passes

    def pass_interval(self, repository):
        loaded = self.loaded_of(repository)
        provider = webhooks.provider_of(loaded, repository)
        on = provider is not None and loaded.repository_value(repository, f"webhooks.{provider}")
        return loaded.source_value(trackers.source_name(loaded, repository, "tracker"), "webhook_poll_interval" if on else "poll_interval")

    def check_machines(self, now):
        """On the pass interval of each pulled repository: what stops it from taking a task as the machine is now, and the notice of each cause.
        A check that fails itself stops nothing. A token the tracker refused stands until now: the next pass says it again when it is still so."""
        for repository in sorted(self.pulled):
            engine = self.engine(repository)
            if engine is None or now < self.next_check.get(repository, 0.0):
                continue
            self.next_check[repository] = now + self.pass_interval(repository)
            state = engine.state if engine.state is not None else state_root()
            self.token_causes.pop(repository, None)
            try:
                self.machine_causes[repository] = list(self.check_machine_with(engine.loaded, repository, state, datetime.fromtimestamp(now, timezone.utc)))
            except Exception as error:
                self.machine_causes[repository] = []
                self.log(f"core: {repository}: the machine was not checked: {error}")
            self.tell_machine(repository, state)

    def note_token(self, repository, error):
        """A failed pass that says the tracker refused the token is a cause (`machine_check.token_cause`): the repository takes nothing."""
        if (cause := machines.token_cause(error)) is not None:
            self.token_causes[repository] = cause
            self.tell_machine(repository, self.state if self.state is not None else state_root())

    def tell_machine(self, repository, state):
        causes = [*self.machine_causes.get(repository, ()), *filter(None, [self.token_causes.get(repository)])]
        try:
            if notices.machine(repository, state, causes, "core", lambda text: self.log(f"core: {text}")) and self.door is not None:
                self.door.front.inbox_changed = True
        except OSError as error:
            self.log(f"core: {repository}: the notices of the machine were not kept: {error}")

    def run_passes(self, now):
        """A discovery pass of each pulled repository on its interval, on the pool: `find` through the ports directly. A finished pass makes
        the references it found new or changed ready. A runner makes none: its hub does."""
        if self.remote:
            return
        for repository, future in list(self.passing.items()):
            if not future.done():
                continue
            del self.passing[repository]
            if repository not in self.pulled:
                continue
            try:
                items, titles, readied = future.result()
            except Exception as error:      # a tracker may fail in any way: the others are still read
                self.log(f"core: {repository}: the pass failed: {error}")
                self.waits_for_sources(repository, now, error)
                self.note_pass(repository, now, error)
                self.note_token(repository, error)
                self.failed_pass.add(repository)
                continue
            if self.intake is not None and (until := self.intake.retry_at.pop(repository, None)) is not None:
                self.next_pass[repository] = self.busy_until[repository] = until       # a busy source: the pass comes again then
            self.waits_for_sources(repository, now)
            if items is None:
                self.note_pass(repository, now)
                self.ready_after_read(repository, readied, now)
                continue
            self.failed_pass.discard(repository)
            self.note_pass(repository, now)
            self.job_due.pop(("close newer", repository), None)        # after each pass
            self.leave_queue(repository, {ref.text() for ref, _ in items})     # before an event of this pass makes one of them ready
            self.ready_after_read(repository, readied, now)
            changed = [(ref.text(), ref.workflow, self.versions.get(ref.text(), version) != version) for ref, version in items]
            for ref, version in items:
                self.versions[ref.text()] = version
            for reference in events.found(self.store, repository, changed, now, titles):
                self.log(f"core: {reference}: found")
        if self.record_until is not None and now < self.record_until:
            return      # the finished runs of a start are recorded before a queue is read
        for repository in sorted(self.pulled):
            if repository in self.passing:
                continue
            engine = self.engine(repository)
            if engine is None:
                continue
            if now < self.next_pass.get(repository, 0.0) and not self.brought_forward(repository, engine, now):
                continue
            self.next_pass[repository] = now + self.pass_interval(repository)
            self.passing[repository] = self.pool.submit(self.discover, engine)
            with self.store.transaction() as tx:
                tx.release_held(repository, now)

    def leave_queue(self, repository, listed):
        """The tasks a pass of `repository` no longer lists, removed on the page or in the tracker before they were begun, are not begun."""
        if (engine := self.engine(repository)) is None:
            return
        starts_from = lambda workflow: engine.loaded.workflow_value(repository, workflow, "starts_from")
        begun = lambda reference: reference in self.flights or self.begun(reference)
        for reference in events.leave_queue(self.store, repository, listed, starts_from, begun):
            self.asked_facts.pop(reference, None)      # no slot is kept for it
            self.log(f"core: {reference}: left the queue")

    def due_at_next_pass(self, reference, repository, now):
        """When a task that only the next read may help is due. While a pass runs, the next one has not begun and its time is not known:
        the task is held in the store until it begins, by this core or a restarted one; the time given here is the safety sweep's."""
        due = self.next_pass.get(repository, now)
        if repository not in self.passing:
            return due
        far = max(due, now) + self.value("daemon.safety_interval")
        with self.store.transaction() as tx:
            tx.put_held(reference, repository, far)
        return far

    def brought_forward(self, repository, engine, now):
        """An event marked a list of the repository stale: its pass comes at once, unless the last one failed (it waits its interval)
        or a busy source ended it (it waits for the source). The marked list of a busy source brings none either."""
        if repository in self.failed_pass or now < self.busy_until.get(repository, 0.0):
            return False
        return getattr(engine, "intake", None) is not None and self.intake.lists_marked(engine)

    def discover(self, engine):
        """What the sources of the repository find, `([(Ref, version)], {reference: title}, [(reference, "changed" | "read")])` (a thread of the pool): the pass reads its
        lists whole, the discovery reads from what they answered, then the stale facts a task waits for are read, and the git remote is fetched once."""
        listened = self.listened[engine.repository] = Listened(engine.tracker)
        engine = replace(engine, tracker=listened)

        def find(through):
            self.repair_order[through.repository] = findings.repair_tasks(through)
            queue = read_queue(through, self.clock())
            if queue is not None:
                self.keep_queue(through.repository, queue)
            found = daemon.find(through, create=True, queue=queue)
            facts.record_listed(self.state, through.repository, found.marks, {**member_tasks(through, queue), **found.tasks}, self.stamp())
            self.record_facts(through, {ref.text() for ref, _ in found})
            return [(ref, version) for ref, version in found], {reference: task.title for reference, task in found.tasks.items()}
        if self.intake is None or getattr(engine, "intake", None) is None:
            return (*find(engine), [*self.moved_under(engine), *self.freed_by(engine)])
        found, readied = self.intake.source_pass(engine, find)
        if found is None:       # a busy source ended the pass: what it did not read is no answer, and it comes again when the source may be asked
            return None, None, readied
        items, titles = found
        readied = [*readied, *self.intake.git_pass(engine)]
        return items, titles, [*readied, *self.moved_under(engine), *self.freed_by(engine)]      # after the fetch

    def moved_under(self, engine):
        """`[(reference, "changed")]` of the begun tasks whose base branch moved since the last pass: nothing a waiting task reads says so
        without a push delivery. The heads are the fetched ones, read from the local repository."""
        known, waiting = facts.load(self.state), {}
        for reference, _repository, _workflow, over in self.store.refs(engine.repository):
            entry = known.get(reference)
            if not over and entry is not None and entry.facts is not None and self.begun(reference):
                waiting[reference] = entry.facts.base
        heads = {}
        for base in set(waiting.values()):
            try:
                heads[base] = engine.git.branch_head(base, "remote")
            except Exception as error:      # one base that cannot be read must not stop the pass
                self.log(f"core: {engine.repository}: the head of {base} is not read: {error}")
        seen = self.base_heads.setdefault(engine.repository, {})
        moved = events.base_moved(waiting, seen, heads)
        seen.update({base: head for base, head in heads.items() if head is not None})
        return [(reference, "changed") for reference in moved]

    def freed_by(self, engine):
        """`[(reference, "changed")]` of the tasks the core knows whose blocker went on since the last pass: a waiting task has read nothing
        that says its blocker opened a branch and a PR to stack on."""
        tree = facts.queues(self.state).get(engine.repository)
        if tree is None:
            return []
        blocked = {f"{engine.repository}#{number}": [f"{engine.repository}#{blocker}" for blocker in node.blockers]
                   for number, node in tree.nodes.items() if node.blockers}
        marks = {blocker: len(Journal(engine.repository, blocker.rpartition("#")[2], self.state).read())
                 for blockers in blocked.values() for blocker in blockers if not self.unreadable(blocker)}
        seen = self.blocker_marks.setdefault(engine.repository, {})
        moved = events.blockers_moved(blocked, seen, marks)
        seen.update(marks)
        going = {reference for reference, _repository, _workflow, over in self.store.refs(engine.repository) if not over}
        return [(reference, "changed") for reference in moved if reference in going]      # a node the queue starts nothing on stays so

    def keep_queue(self, repository, queue):
        facts.record_queue(self.state, repository, queue.tree)

    def stamp(self):
        return self.local_time().isoformat(timespec="seconds")

    def close_in_tree(self, flight, outcome):
        """A step that closes its task (a node tagged `closes`) was journalled ok: the epic of the task shows it before the next pass."""
        name = flight.ref.name()
        if outcome.result != "ok" or not name.isdigit():
            return
        if "closes" in run.workflow_of(flight.engine, flight.ref).tags(getattr(outcome.decision, "name", None)):
            facts.close_in_tree(self.state, flight.ref.repository, int(name), self.stamp())

    def record_facts(self, engine, listed):
        """The facts of the tasks the core knows that the pass did not list (closed, or taken from the queue), for the task list: no step reads
        those of a task the sources no longer show. Those of a task kept as closed are not read again. A task whose read failed is its step's
        to read again."""
        closed = {reference for reference, entry in facts.stored(self.state).references.items() if entry.facts is not None and entry.facts.closed}
        gone = []
        known = [reference for reference, _repository, _workflow, _ended in self.store.refs(engine.repository)]
        for reference in events.unlisted_to_read(known, listed, closed):
            if reference in self.flights or (ref := self.parsed(reference)) is None or self.unreadable(reference):
                continue
            if not failed_steps.unread(Journal(ref.repository, ref.name(), self.state).read()):
                gone.append(ref)
        facts.record(self.state, engine, gone, self.clock(), self.log)

    def ready_after_read(self, repository, readied, now):
        """A task whose fact a read changed, or that waited for one, is ready: a `changed` or a `read` event."""
        for reference, kind in readied:
            if reference.partition("#")[0] == repository:
                events.record_event(self.store, kind, repository, reference, {}, now)
                if reference in self.newer and reference not in self.flights:      # held for a run that is not looked at: let go to be stepped
                    self.run_is_over(reference, now)

    def read_what_is_waited_for(self, now):
        """The facts a step waits for are read at once, a pass of only those keys: on the pool, once per repository at a time, whether or not
        a discovery pass of the repository runs. A task whose fact such a pass read itself is made ready here too, before the pass ends."""
        for repository, future in list(self.reading.items()):
            if not future.done():
                continue
            del self.reading[repository]
            try:
                self.ready_after_read(repository, future.result(), now)
                self.waits_for_sources(repository, now)
            except Exception as error:
                self.log(f"core: {repository}: the read failed: {error}")
                self.waits_for_sources(repository, now, error)
        if self.intake is None:
            return
        self.give_unread(now)
        for repository in sorted(self.pulled):
            self.ready_after_read(repository, self.intake.take_passed(repository), now)      # what a pass still running has read
            engine = self.engine(repository)
            if engine is None or repository in self.reading or getattr(engine, "intake", None) is None:
                continue
            if any(reference.partition("#")[0] == repository for key, reference in self.intake.store.wanted()):
                self.reading[repository] = self.pool.submit(self.intake.read_waited, engine)

    def waits_for_sources(self, repository, now, error=None):
        """A pass or a read that met a service that does not answer (`error`, or an account its source refused) opens the problem for
        the tasks that wait for its keys."""
        engine = self.engine(repository)
        if engine is None or self.intake is None:
            return
        failed, moment = run.service_error(error), datetime.fromtimestamp(now, timezone.utc)
        for key, reference in self.intake.store.wanted():
            if reference.partition("#")[0] != repository or key.port not in ("tracker", "host"):
                continue
            source = trackers.source_name(engine.loaded, repository, key.port)
            if failed is None:
                problems.busy_source(engine, self.intake, source, reference, moment)
            elif getattr(failed, "source", "github") == source:
                problems.failed_call(engine, failed, reference, moment)

    def note_pass(self, repository, now, error=None):
        """What a pass says of the tracker. No answer from it is a problem also when no task waits for it. It ends with a pass in which the
        tracker answered, however the pass itself ended."""
        moment, listened = datetime.fromtimestamp(now, timezone.utc), self.listened.get(repository)
        try:
            failed = None if error is None or listened is None else run.service_error(error)
            if failed is not None and failed is run.service_error(listened.failed) and (engine := self.engine(repository)) is not None:
                problems.unanswered_pass(engine, failed, moment)
            elif listened is not None and listened.answered:
                problems.heard(self.state, repository, moment)
        except OSError as unkept:      # a problem that cannot be written must not stop the passes
            self.log(f"core: {repository}: the problem of the tracker was not kept: {unkept}")

    def give_unread(self, now):
        """A read a task waits for failed: the failure is the task's, written to its journal, and the task is stepped again."""
        unanswered = getattr(self.intake, "unanswered", [])
        while unanswered:       # a service that does not answer a read is told as one that fails a call
            reference, failed = unanswered.pop(0)
            repository = reference.rpartition("#")[0]
            if repository in self.pulled and (engine := self.engine(repository)) is not None:
                problems.failed_call(engine, failed, reference, datetime.fromtimestamp(now, timezone.utc))
        while self.intake.unread:
            reference, key, error = self.intake.unread.pop(0)
            repository = reference.rpartition("#")[0]
            engine = self.engine(repository) if repository in self.pulled else None
            lease = self.store.lease(reference)
            if engine is None or lease is not None and lease.executor.machine != self.machine:      # its holder has its journal
                continue
            try:
                ref = refs.parse(engine.loaded, reference)
            except ValueError as invalid:       # a workflow gone from the settings
                self.log(f"core: {reference}: the failed read is given to no task: {invalid}")
                continue
            if Journal(repository, ref.name(), self.state).unreadable():     # nothing is written there
                continue
            self.intake.store.drop_wanted(key, reference)      # the task asks again if its step still wants it
            run.record_unread(engine, ref, Journal(repository, ref.name(), self.state), error)
            if failed := run.service_error(error):      # a service that does not answer a read is told as one that fails a call
                problems.failed_call(engine, failed, reference, datetime.fromtimestamp(now, timezone.utc))
            events.record_event(self.store, "read", repository, reference, {}, now)

    # ---- the slots

    def takes_slot(self, repository, ref):
        engine = self.engine_of_runs(repository)
        loaded = engine.loaded if engine is not None else self.loaded
        return loaded.workflow_value(repository, ref.workflow, "takes_slot", True)

    def held_slots(self, repository=None):
        """The slots taken: one per step in flight that is not hung, one per running agent of a held task, and one per chat turn that has not ended."""
        total = sum(1 for reference, future in dict(self.chatting).items()
                    if not future.done() and (repository is None or reference.rpartition("#")[0] == repository))
        for reference, flight in dict(self.flights).items():
            if (repository is None or flight.ref.repository == repository) and self.takes_slot(flight.ref.repository, flight.ref):
                total += (0 if flight.hung else 1) + (self.flying.get(reference, 0))
        for reference, count in dict(self.flying).items():
            if reference in self.flights:
                continue
            ref_repository = reference.rpartition("#")[0]
            if repository is None or ref_repository == repository:
                total += count
        return total

    def record_held(self):
        """The slots taken, in the store: another process reads there how many of the machine's slots are free."""
        if (found := str(self.held_slots())) != self.store.meta(HELD_SLOTS):
            self.store.set_meta(HELD_SLOTS, found)

    def free_for(self, repository):
        cap = self.loaded_of(repository).value(f"repositories.{repository}.parallel", self.value("queue.parallel"))
        return min(self.value("queue.parallel") - self.held_slots(), cap - self.held_slots(repository))

    def may_start(self, repository):
        if self.machine_causes.get(repository) or repository in self.token_causes:
            return False
        loaded = self.loaded_of(repository)
        mode = loaded.value(f"repositories.{repository}.mode", self.value("queue.mode"))
        schedule = loaded.value(f"repositories.{repository}.schedule", self.value("queue.schedule"))
        return mode == "always" or (mode == "schedule" and daemon.in_window(datetime.fromtimestamp(self.clock()), schedule))

    # ---- the order

    def class_of(self, reference):
        """0 a finished run or a step to record, 1 another begun task, 2 a task that waits for the owner, 3 a task not begun."""
        repository = reference.rpartition("#")[0]
        engine = self.engine(repository)
        try:
            entries = Journal(repository, refs.parse(self.loaded_of(repository), reference).name(), self.state).read()
            if not entries:
                return 3
            if inbox.open_ask(entries) is not None:
                return 2
            return 0 if engine is not None and daemon.to_finish(engine, entries) else 1
        except (ValueError, OSError):
            return 3

    def named_order(self):
        """`queue.order`, joined by the tasks of a repair as the last passes found them, with each epic replaced by its tasks (`take.expanded`)."""
        trees, epics = facts.queues(self.state), {}
        for repository in sorted(self.pulled):
            if (engine := self.engine(repository)) is not None:
                epics.update(take.groups(engine.loaded, repository, trees.get(repository)))
        repairs = [reference for found in list(self.repair_order.values()) for reference in found]
        return take.expanded(take.order_of(self.loaded, repairs), epics, lambda name: self.loaded_of(name) if name in self.pulled else None)

    def sort_key(self, reference, named=None):
        named = self.named_order() if named is None else named
        workflow_order = self.value("queue.workflow_order")
        try:
            workflow = refs.parse(self.loaded_of(reference.rpartition("#")[0]), reference).workflow
        except ValueError:
            workflow = None
        return (reference not in named, named.index(reference) if reference in named else 0,
                workflow_order.index(workflow) if workflow in workflow_order else len(workflow_order))

    def rank(self, items):
        named = self.named_order() if items else []
        return order(items, self.class_of, lambda reference: self.sort_key(reference, named))

    def unheld_rank(self, items):
        """`rank` of the ready tasks that are not `held`: a held task stays ready, and waits."""
        return self.rank([item for item in items if not self.held(item.reference)])

    # ---- the steps

    def dispatch(self, now):
        """Take the ready tasks into the free slots, under a lease each, and step them on the pool. While `records_only` only the tasks with
        something to record are taken."""
        if self.exit_code is not None or sum(1 for flight in self.flights.values() if flight.hung) >= self.workers:
            return
        free = {repository: max(0, self.free_for(repository)) for repository in self.pulled
                if self.engine(repository) is not None}
        found = problems.open_problems(self.state)
        self.drop_held(now)
        if self.remote:
            self.dispatch_leased(free, found, now)
            return
        on_hub = hub.is_hub(self.loaded)
        state = self.state if self.state is not None else state_root()

        def may(reference, taken):
            return (self.may_take_up(reference)
                    and problem_cases.may_ask(found, reference, {*self.flights, *taken})
                    and (not on_hub or hub.may_take(state, self.loaded, self.store, self.machine, reference)))

        def takes_slot(reference):
            ref = self.parsed(reference)
            return ref is None or self.takes_slot(ref.repository, ref)

        total = max(0, self.value("queue.parallel") - self.held_slots())
        asked = {reference: since for reference, since in self.asked_facts.items() if reference not in self.flights and takes_slot(reference)}
        named = self.named_order() if asked else []
        reads = [events.Read(reference, self.class_of(reference), self.sort_key(reference, named), since,
                             not self.held(reference) and self.may_take_up(reference)) for reference, since in asked.items()]

        def may_take(reference, taken):
            if reads and takes_slot(reference):
                slots = [other for other in taken if takes_slot(other)]
                if events.yields_to_a_read(self.class_of(reference), self.sort_key(reference, named), total - len(slots), free, reads, slots,
                                           now, READ_HOLD):
                    return False
            return may(reference, taken)

        taken = take_ready(self.store, self.executor, free, now, rank=self.unheld_rank, may=may_take, total=total, takes_slot=takes_slot)
        if on_hub:
            hub.raise_fences(self.state, self.loaded, taken, self.log)
            hub.note_waits(state, self.loaded, self.store, free, now)
        for lease in taken:
            self.start_step(lease, now)

    def drop_held(self, now):
        """A ready task with an open question that holds it is not stepped (`daemon.gave_up`): the answer is an event that makes it ready again."""
        for item in self.store.ready(now):
            ref = self.parsed(item.reference) if item.repository in self.pulled else None
            if ref is not None and not self.held(item.reference) and daemon.gave_up(Journal(ref.repository, ref.name(), self.state).read()):
                with self.store.transaction() as tx:
                    tx.drop_ready(item.reference)

    def may_take_up(self, reference):
        """Whether the task's step may be taken now: its repository may start, or the step records what has finished."""
        repository = reference.rpartition("#")[0]
        if not self.records_only() and self.may_start(repository):
            return True
        return not self.machine_causes.get(repository) and repository not in self.token_causes and self.class_of(reference) == 0

    def dispatch_leased(self, free, found, now):
        """A runner steps the ready tasks whose lease it holds and that did not expire, then takes new ones from its hub into the slots left."""
        total = self.value("queue.parallel") - self.held_slots()
        for item in self.unheld_rank(self.store.ready(now)):
            lease = self.store.lease(item.reference)
            if (lease is None or lease.executor != self.executor or lease.until <= now or item.reference in self.flights
                    or item.reference in self.unreported or total <= 0 or free.get(item.repository, 0) <= 0
                    or not self.may_take_up(item.reference)
                    or not problem_cases.may_ask(found, item.reference, self.flights)):
                continue
            with self.store.transaction() as tx:
                tx.drop_ready(item.reference)
            total, free[item.repository] = total - 1, free[item.repository] - 1
            self.start_step(lease, now)
        if self.records_only():
            return
        slots = {}
        for repository, count in sorted(free.items()):
            if self.may_start(repository) and (count := min(count, total)) > 0:
                slots[repository], total = count, total - count
        if not slots:
            return
        try:
            _, answer = self.remote("take", {"executor": self.as_executor(), "slots": slots, "capabilities": {"repositories": sorted(free)}})
        except hub_link.Unreachable:
            return
        for row in answer.get("leases") or []:
            lease = Lease(row["reference"], self.executor, tuple(row["generation"]), now, self.hub_expiry(row, now))
            if lease.reference in self.flights or lease.reference in self.unreported or lease.until <= self.clock():
                continue
            with self.store.transaction() as tx:
                tx.put_lease(lease)
                tx.drop_ready(lease.reference)
            self.dropped.pop(lease.reference, None)
            self.start_step(lease, now)

    def hub_expiry(self, row, asked):
        """When a lease the hub granted or renewed ends on this machine's clock: the hub's `ttl` from the moment it was asked, which is
        not after the hub's own expiry, however the two clocks or `lease.ttl` settings differ. It is renewed three times in that time."""
        self.next_renew = min(self.next_renew, asked + row["ttl"] / 3)
        return asked + row["ttl"]

    def as_executor(self):
        return {"machine": self.executor.machine, "epoch": self.executor.epoch}

    def applied(self, lease, outcome, now, running=0, next_pass=None):
        """The outcome of a step. A runner keeps a lease it goes on holding, and tells its hub of one it lets go."""
        decision = type(outcome.decision).__name__.lower()
        if not self.remote or after(decision, outcome.result, outcome.more, outcome.retry_at, outcome.retry, outcome.note, now, running, next_pass).keep:
            events.settle(self.store, lease, outcome, now, running=running, next_pass=next_pass)
            return
        self.unreported[lease.reference] = {"reference": lease.reference, "generation": list(lease.generation), "outcome": {
            "decision": decision, "result": outcome.result, "more": outcome.more, "retry_at": outcome.retry_at, "retry": outcome.retry,
            "note": outcome.note, "running": running, "own_failure": outcome.own_failure}}
        self.send_reports()

    def send_reports(self):
        """The lease is kept, and renewed, until the hub has the outcome."""
        for reference, body in list(self.unreported.items()):
            try:
                self.remote("done", {"executor": self.as_executor(), **body})
            except hub_link.Unreachable:
                return
            del self.unreported[reference]
            with self.store.transaction() as tx:
                tx.drop_lease(reference)
                tx.drop_hung(reference)

    def run_is_over(self, reference, now):
        """A run of a held task ended. A runner keeps its lease and steps the task under it."""
        if self.remote and self.store.lease(reference) is not None:
            events.record_event(self.store, "run ended", reference.rpartition("#")[0], reference, {}, now)
        elif not self.remote:
            events.run_ended(self.store, reference, now)

    def lose(self, reference, now):
        """The hub gave the task away (decision 8): its runs are stopped, nothing is written in its journal, its worktree is left."""
        with self.store.transaction() as tx:
            tx.drop_lease(reference)
            tx.drop_ready(reference)
            tx.drop_hung(reference)
        self.unreported.pop(reference, None)
        self.flying.pop(reference, None)
        self.rounds.discard(reference)
        self.chat_wait.pop(reference, None)
        self.reaped -= self.watching.pop(reference, {}).keys()
        self.reported.pop(reference, None)
        self.dropped[reference] = now
        self.log(f"core: the lease of {reference} is lost")

    def stop_lost(self, now):
        """Signal the runs of the lost tasks until they are gone."""
        for reference, since in list(self.dropped.items()):
            ref, engine = self.parsed(reference), self.engine_of_runs(reference.rpartition("#")[0])
            if ref is None or engine is None or self.unreadable(reference):
                continue
            entries = Journal(ref.repository, ref.name(), self.state).read()
            force = now - since > engine.loaded.value("daemon.stop_grace")
            found = run.stop_handles(engine, entries, {"stopping": run.running_handles(entries)}, force)
            found += chat.stop_turns(engine, ref, force)
            if reference not in self.flights and all(state == "gone" for state in found):
                self.unmark(reference)
                del self.dropped[reference]

    def start_step(self, lease, now):
        reference, repository = lease.reference, lease.reference.rpartition("#")[0]
        self.asked_facts.pop(reference, None)
        engine = self.engine(repository)
        try:
            ref = refs.parse(engine.loaded, reference) if engine is not None else None
        except ValueError as error:
            self.log(f"core: {reference} is dropped: {error}")
            ref = None
        if ref is None or self.unreadable(reference):
            self.release(lease, now)
            return
        if hub.is_hub(self.loaded):
            hub.adopt_journal(self.state, repository, ref.name())
        self.log(f"core: {reference}: step")
        self.moving(repository)
        self.mark(reference, engine, ref)
        starts = not self.records_only() and self.may_start(repository)
        stepped = engine if starts else replace(engine, hold=True)      # held: it records a finished run and starts nothing
        call = self.begin if starts and not self.begun(reference) else self.step
        self.flights[reference] = Flight(lease, ref, engine, self.pool.submit(call, stepped, ref), now)

    def begin(self, engine, ref):
        """The first step of a task, made only when the tracker's queue, read now, still lists it (a thread of the pool): a task removed
        since the last pass is not begun, and `LEFT` is returned. A read that fails raises, so nothing is begun."""
        starts_from = engine.loaded.workflow_value(ref.repository, ref.workflow, "starts_from")
        return LEFT if events.left_before_start(starts_from, lambda: self.lists_task(engine, ref)) else self.step(engine, ref)

    def listed_now(self, engine, ref):
        """Whether the queue, read now, lists the task, by the rule a pass finds it by."""
        starts_from = engine.loaded.workflow_value(ref.repository, ref.workflow, "starts_from")
        found = works_on.SOURCES[starts_from].find(engine, ref.workflow, None, read_queue(engine, self.clock()))
        return ref.text() in {one.text() for one, _version in found}

    def not_begun(self, lease, now):
        """The task of `lease` left the queue: it is let go until a pass finds it again. A runner has its hub ready it at the next pass
        interval, and the hub's pass or the next read decides."""
        repository = lease.reference.rpartition("#")[0]
        self.log(f"core: {lease.reference}: left the queue")
        if self.remote:
            self.applied(lease, run.Outcome(Wait("none"), None, "", retry=False, retry_at=now + self.pass_interval(repository)), now)
        else:
            events.take_off(self.store, lease.reference)

    def release(self, lease, now):
        self.applied(lease, run.Outcome(Wait("none"), None, "", retry=False), now)

    def harvest(self, now):
        """Apply the outcome of every step that ended, in one transaction; a step that raised is journalled as the daemon journals it."""
        for reference, flight in list(self.flights.items()):
            if not flight.future.done():
                continue
            with self.guard:
                del self.flights[reference]
                if flight.hung:
                    self.close_notice(flight.ref.repository, reference)
                    self.notify_pool()
            if reference in self.dropped:       # the lease went to another machine while the step ran
                continue
            if flight.ref.repository not in self.pulled:        # the owner took it back meanwhile
                self.store.connection().execute("DELETE FROM hung WHERE reference = ?", (reference,))
                continue
            if self.unreadable(reference):      # damaged while the step ran: nothing of its end is written
                self.release(flight.lease, now)
                continue
            try:
                outcome = flight.future.result()
            except Exception as error:
                outcome = self.failed(flight, error, now)
            else:
                if outcome is LEFT:
                    self.not_begun(flight.lease, now)
                    continue
                outcome = self.count_refusal(flight, outcome)
                problems.stepped(flight.engine, self.intake, reference, outcome, datetime.fromtimestamp(now, timezone.utc))
                self.close_in_tree(flight, outcome)
            self.stepped.append(flight.ref)
            self.log(f"core: {reference}: {run.render(outcome)}")
            if isinstance(outcome.decision, Wait) and outcome.decision.step.startswith(run.WAITS_FOR_FACTS) and outcome.retry_at is None:
                self.asked_facts[reference] = now
            entries = Journal(flight.ref.repository, flight.ref.name(), self.state).read()
            running = daemon.agents_running(flight.engine, daemon.handles_of(entries))
            if running:
                self.flying[reference] = running
            else:
                self.flying.pop(reference, None)
            if run.stopping_of(entries) or run.open_releases(entries):
                self.rounds.add(reference)
            self.chat_wait[reference] = flight.ref        # after each step the messages of the task are sent
            self.watch(reference, entries)
            self.mark(reference, flight.engine, flight.ref)
            self.applied(flight.lease, outcome, now, running=running, next_pass=self.due_at_next_pass(reference, flight.ref.repository, now))

    def watch_repairs(self):
        """The problems of the causes tasks of the pulled repositories wait for repair, as `Daemon.watch_repairs` keeps them."""
        engines = {repository: engine for repository in self.pulled if (engine := self.engine(repository)) is not None}
        if not (self.stepped or self.repairs.due(engines)):
            return
        stepped, self.stepped = self.stepped, []
        try:
            name = self.loaded.value("repairs.repository")
            target = self.engine(name) if name in self.loaded.names("repositories") and settings.handed_over(self.loaded, name) else None
            served = [repository for repository in self.loaded.names("repositories") if settings.handed_over(self.loaded, repository)]
            self.repairs.sync(engines, served, stepped, self.state, "core", datetime.fromtimestamp(self.clock(), timezone.utc), target,
                              lambda text: self.log(text))
        except Exception as error:      # a problem that cannot be written must not stop the core
            self.log(f"core: the problems of the waits for repair were not kept: {error}")

    def tasks(self):
        """`(reference, ref)` of every journal of the pulled repositories whose task has not ended; no journal is read."""
        ended = {reference for reference, _repository, _workflow, over in self.store.refs() if over}
        found = []
        for repository, name in Journal.all(self.state):
            if repository not in self.pulled:
                continue
            try:
                ref = refs.of_name(self.loaded_of(repository), repository, name)
            except ValueError:      # a journal of no workflow of the settings: not the core's
                continue
            if ref.text() not in ended:
                found.append((ref.text(), ref))
        return found

    def entries_of(self, ref):
        """The entries of the task for the notices and the waits; [] while its journal cannot be read."""
        if self.unreadable(ref.text()):
            return []
        return Journal(ref.repository, ref.name(), self.state).read()

    def watch_journals(self, now):
        """Every `core.watch_interval` seconds, per pulled repository: the notices of the journals that cannot be read
        (`notices.unreadable_journals`)."""
        if now < self.next_journals:
            return
        self.next_journals = now + self.value("core.watch_interval")
        state = self.state if self.state is not None else state_root()
        unread = {repository: {} for repository in self.pulled}
        for repository, name in Journal.all(self.state):
            journal = Journal(repository, name, self.state)
            if repository not in unread or not (why := journal.unreadable()):
                continue
            try:
                ref = refs.of_name(self.loaded_of(repository), repository, name)
            except ValueError:      # a journal of no workflow of the settings: not the core's
                continue
            unread[repository][name] = (ref.text(), journal.path, why)
        for repository, found in sorted(unread.items()):
            try:
                if notices.unreadable_journals(repository, state, found, "core", self.value("inbox.answer_wait"),
                                               lambda text: self.log(f"core: {text}")) and self.door is not None:
                    self.door.front.inbox_changed = True
            except inbox.AnswerError:       # journal 0 is busy with an answer: looked at again at the next turn
                pass
            except Exception as error:      # a notice that cannot be written must not stop the queue
                self.log(f"core: {repository}: the notices of the journals that cannot be read were not kept: {error}")

    def watch_holds(self, now):
        """While the core serves alone, every `core.watch_interval` seconds: one problem of the store for each provider whose hold tasks wait for
        (`notices.held_providers`), and the notices of holds an earlier engine left are closed once."""
        if now < self.next_holds:
            return
        self.next_holds = now + self.value("core.watch_interval")
        state = self.state if self.state is not None else state_root()
        waits, held, tasks = [], {}, None
        for repository in sorted(self.pulled):
            engine = self.engine(repository)
            if engine is None:
                continue
            try:
                if repository not in self.holds_closed:
                    notices.close_hold_notices(repository, state)
                    self.holds_closed.add(repository)
                tasks = self.tasks() if tasks is None else tasks
                found, models = notices.waits_for_held(engine, state, ((reference, self.entries_of(ref)) for reference, ref in tasks
                                                                       if ref.repository == repository))
                waits += found
                held.update(models)
            except Exception as error:      # one repository that cannot be read must not stop the problems of the others
                self.log(f"core: {repository}: the waits for held providers were not read: {error}")
        try:
            moment = datetime.fromtimestamp(now, timezone.utc)
            if notices.held_providers(self.state, self.loaded, waits, held, moment) and self.door is not None:
                self.door.front.inbox_changed = True
        except Exception as error:      # a problem that cannot be kept must not stop the queue
            self.log(f"core: the problems of the held providers were not kept: {error}")

    def watch_rules_waits(self, now):
        """Every `core.watch_interval` seconds, per pulled repository: the notices of the long waits for the tracker (`notices.RulesWaits`) and
        of the waits that say why (`notices.reason_waits`)."""
        if now < self.next_rules_waits:
            return
        self.next_rules_waits = now + self.value("core.watch_interval")
        state = self.state if self.state is not None else state_root()
        tasks = self.tasks()
        live = {reference for reference, _ref in tasks}

        def waits(engine, reference, ref):
            return run.tracker_waits(self.entries_of(ref))

        watch = notices.RulesWaits(waits, lambda reference: reference not in live, "core", self.value("inbox.answer_wait"),
                                   lambda text: self.log(f"core: {text}"), unknown=self.unreadable)
        for repository in sorted(self.pulled):
            engine = self.engine(repository)
            if engine is None:
                continue
            try:
                mine = [(reference, ref) for reference, ref in tasks if ref.repository == repository]
                changed = watch.watch(repository, engine, state, mine, now)
                unknown = [ref for reference, ref in mine if self.unreadable(reference)]
                changed |= notices.reason_waits(repository, state, ((reference, ref, self.entries_of(ref)) for reference, ref in mine), unknown,
                                                "core", self.value("inbox.answer_wait"), lambda text: self.log(f"core: {text}"))
                if changed and self.door is not None:
                    self.door.front.inbox_changed = True
            except inbox.AnswerError:       # journal 0 is busy with an answer: looked at again at the next turn
                pass
            except Exception as error:      # a notice that cannot be written must not stop the queue
                self.log(f"core: {repository}: the notices of the waits were not kept: {error}")

    def show_problems(self, now):
        """On a hub, take in the problems its runners report; mark the places each open problem has reached (`problems.show_by`), which
        the queue, the inbox and Telegram read, and let go of the repositories no longer served."""
        moment = datetime.fromtimestamp(now, timezone.utc)
        try:
            if self.door is not None and problems.reported(self.state, self.loaded, self.door.front.fleet.runner_problems(), moment):
                self.door.front.inbox_changed = True
            problems.keep_served(self.state, self.pulled, moment)
            if problems.show_by(self.state, self.loaded, moment) and self.door is not None:
                self.door.front.inbox_changed = True
        except OSError as error:
            self.log(f"core: the problems were not marked: {error}")

    def failed(self, flight, error, now):
        """A step that raised: journalled as an error of its step, and counted as the daemon counts it; a failure of a service is waited out
        instead (`daemon.service_wait`)."""
        journal = Journal(flight.ref.repository, flight.ref.name(), self.state)
        raised = getattr(error, "failed_step", None)
        begun = [raised] if raised else list(run.unfinished(journal.read()))
        self.log(f"core: {flight.lease.reference}: the step raised: {error!r}")
        node = getattr(error, "start", None) or (begun[-1] if begun else None)
        if node is None:
            return run.Outcome(Wait("none"), None, "the step raised before it began", retry=True)
        name, token = node
        if getattr(error, "errno", None) == errno.ENOSPC:
            try:
                daemon.wait_for_disk(self.loaded, self.state, journal, flight.lease.reference, name, token, error,
                                     datetime.fromtimestamp(now, timezone.utc), "core")
            except OSError as failed:
                self.log(f"core: {flight.lease.reference}: the wait for the disk was not kept: {failed}")
            return run.Outcome(Wait("none"), None, repr(error), retry_at=now + self.value("daemon.poll_interval"))
        found = daemon.service_wait(journal.read(), error, name, token, now, self.value("daemon.poll_interval"), github.STATS.reset)
        if found:
            entry, retry_at = found
            journal.append({**entry, "source": "core"})
            problems.failed_call(flight.engine, run.service_error(error), flight.lease.reference, datetime.fromtimestamp(now, timezone.utc))
            return run.Outcome(Wait(entry["reason"]), None, repr(error), retry_at=retry_at)
        problems.leave(self.state, flight.lease.reference, datetime.fromtimestamp(now, timezone.utc))
        journal.append({"error": name, "reason": repr(error), "source": "core", **({"token": token} if token else {}),
                        **({"engine": self.started_at} if self.started_at else {}),
                        **run.place_fields(flight.engine, error)})
        if self.give_up(flight, journal, name, repr(error)):
            return run.Outcome(Ask(name, {}), None, "gave up", own_failure=True)
        return tried_again(run.Outcome(Step(name), None, repr(error), own_failure=True), now + self.value("daemon.poll_interval"))

    def count_refusal(self, flight, outcome):
        """A step that was refused or lost, or a `failed` result of a node tagged `retries`, is counted as `Daemon.settle` counts it."""
        decision = outcome.decision
        if not isinstance(decision, Step) or outcome.result not in (None, FAILED):
            return outcome
        journal = Journal(flight.ref.repository, flight.ref.name(), self.state)
        entries = journal.read()
        if outcome.result == FAILED and not run.retries_of(flight.engine, flight.ref, entries)(decision.name):
            return outcome
        lost = outcome.result is None and daemon.just_again(entries, decision.name)
        if self.give_up(flight, journal, decision.name, outcome.note or outcome.result or "refused"):
            return run.Outcome(Ask(decision.name, {}), None, "gave up")
        return replace(outcome, more=True) if lost else tried_again(outcome, self.clock() + self.value("daemon.poll_interval"))      # a lost run is run again at once

    def give_up(self, flight, journal, name, reason):
        """For a round whose scheme says nothing of a failure: at `daemon.failures` failures of the step in a row (`daemon.lost_limit` runs of
        it that ended outside the model) the owner is asked; True when the question was written now. Nothing is written while a step or an answer holds the task."""
        try:
            with inbox.step_lock(journal, self.value("inbox.answer_wait")):     # the same lock an answer takes
                entries = journal.read()
                if run.waits_out_failures(flight.engine, flight.ref, entries):
                    return False        # the scheme holds the task, and nobody is asked
                lost = daemon.just_again(entries, name)
                count = daemon.again_in_a_row(entries, name) if lost else daemon.failures(entries, name, run.retries_of(flight.engine, flight.ref, entries))
                if count < self.value("daemon.lost_limit" if lost else "daemon.failures") or daemon.gave_up(entries):
                    return False
                head = next((e["head"] for e in reversed(entries) if e.get("head")), None)
                journal.append({"asked": f"{name}: {daemon.GAVE_UP}", "options": {}, "head": head, "reason": reason, "source": "daemon"})
                self.log(f"core: {flight.lease.reference}: {name} failed {count} times in a row: in the inbox")
                return True
        except inbox.AnswerError:       # busy: the next failure of the step asks
            return False

    # ---- a step that hangs

    def hang_the_slow(self, now):
        """A step in flight past `core.step_timeout` is hung: its slot is freed, its lease kept (renewed), the owner told once. A thread is never killed."""
        limit = self.value("core.step_timeout")
        with self.guard:        # `harvest` takes the same lock: a step that ended is not marked hung, nor its notice left open
            for reference, flight in list(self.flights.items()):
                if flight.hung or flight.future.done() or now - flight.started < limit:
                    continue
                flight.hung = True
                node = self.node_of(flight)
                events.hang(self.store, flight.lease, node, now)
                minutes = int((now - flight.started) // 60)
                text = f"step {node} of {reference} hung for {minutes} min"
                self.notify(flight.ref.repository, reference, text, text)
                self.log(f"core: {reference}: {text}")
            self.notify_pool()

    def notify(self, repository, token, text, reason):
        """One inbox notice in journal 0 of the repository, of its own `token`, so that the notices of several hung steps are open together."""
        Journal(repository, 0, self.state).append({"asked": text, "options": {}, "head": None, "reference": token, "reason": reason,
                                                   "source": "core", "kind": HUNG, "token": token})

    def close_notice(self, repository, token):
        """Close the notice of `token` in journal 0 of the repository, when it is open."""
        notices = Journal(repository, 0, self.state)
        if any(ask.get("kind") == HUNG and ask.get("reference") == token for ask in inbox.open_asks(notices.read())):
            notices.append({"step": HUNG, "result": "ended", "token": token, "reference": token, "source": "core"})

    def notify_pool(self):
        """With every thread of the pool hung the core starts no step, and one notice says so; it is closed when a thread ends."""
        hung = [flight for flight in self.flights.values() if flight.hung]
        repository = hung[0].ref.repository if hung else self.pooled
        if len(hung) >= self.workers and self.pooled is None:
            self.pooled = repository
            self.notify(repository, POOL, f"every thread of the core's pool is hung: no step starts ({self.workers} of {self.workers})",
                        "the core starts no step until a hung step ends")
        elif len(hung) < self.workers and self.pooled is not None:
            self.close_notice(self.pooled, POOL)
            self.pooled = None

    def node_of(self, flight):
        """The step the task is at: the last it began and did not finish, else the last it ran, else `queued`."""
        entries = Journal(flight.ref.repository, flight.ref.name(), self.state).read()
        begun = list(run.unfinished(entries))
        if begun:
            return begun[-1][0]
        return next((e["step"] for e in reversed(entries) if e.get("step")), "queued")

    # ---- the front door: what the daemon's API and commands told

    def read_events(self, now):
        """The events another process wrote since the last look: a `stop` carries the stop or the release of the task on, a
        `chat` sends its messages; an `answered` made the task ready, which its step does with the answer, and may also be the owner's stop of
        another branch's agent, which is carried on as a stop is."""
        for number, _at, kind, reference, repository, _body in self.store.events_after(self.cursor):
            self.cursor = max(self.cursor, number)
            if repository not in self.pulled or reference is None:
                continue
            if kind in ("stop", "answered"):
                self.rounds.add(reference)
                self.wake_holder(kind, reference)
            elif kind == "chat":
                ref = self.parsed(reference)
                if ref is not None:
                    self.chat_wait[reference] = ref

    def wake_holder(self, kind, reference):
        """A hub tells the runner that holds the lease of the task of what happened to it."""
        lease = self.store.lease(reference)
        if lease is not None and lease.executor.machine != self.machine and hub.is_hub(self.loaded):
            channel.tell_wake(self.state if self.state is not None else state_root(), lease.executor.machine, reference, kind)

    def read_changes(self, now):
        """The `changed` events the adapter programs sent (C4) are events of the core like a delivery: what a task they name read is stale, the task
        is ready, and a repository named whole is read by a pass at once. What names a repository the core does not pull is dropped."""
        for process, params in bridge.take_changes():
            repository = process.repository
            if (named := params.get("repository")) is not None and (named != repository or repository not in self.pulled):
                self.log(f"core: adapter {process.name}: the poll of {named!r} is dropped: the process does not serve it")
            found = []
            for reference in map(str, params.get("refs") or ()):
                if reference.rpartition("#")[0] != repository or repository not in self.pulled:
                    self.log(f"core: adapter {process.name}: the reference {reference!r} is dropped: the process does not serve it")
                else:
                    found.append(reference)
            if repository not in self.pulled:
                continue
            loaded = self.loaded_of(repository)
            scopes = [f"issue:{reference.rpartition('#')[2]}" for reference in found] + (["repo"] if params.get("repository") == repository else [])
            sources = [trackers.source_name(loaded, repository, port) for port in ("tracker", "host")]
            readers = record_hook(self.intake.store, sources, scopes, repository=repository)
            known = {reference for reference, *_ in self.store.refs(repository)}
            woken = [*dict.fromkeys([*found, *(reference for reference in readers if reference in known)])]     # a named task may be new to the core
            for reference in woken:
                events.record_event(self.store, "changed", repository, reference, {"adapter": process.name}, now)
            if scopes and not woken:
                events.record_event(self.store, "changed", repository, None, {"adapter": process.name}, now)

    def parsed(self, reference):
        """The `Ref` of a reference of a pulled repository, None when its settings do not name it."""
        try:
            return refs.parse(self.loaded_of(reference.rpartition("#")[0]), reference)
        except ValueError as error:
            self.log(f"core: {reference} is dropped: {error}")
            return None

    def look_for_unfinished(self, repositories):
        """At the start, and when a repository is pulled: the stops and the releases an earlier core left unfinished, and the messages left unsent
        (queued, or sending without a reply), are carried on."""
        for reference, repository, _workflow, ended in self.store.refs():
            if repository not in repositories or ended or (ref := self.parsed(reference)) is None:
                continue
            try:
                entries = Journal(repository, ref.name(), self.state).read()
            except (OSError, ValueError):
                self.rounds.add(reference)      # not known whether one goes on: `finish_rounds` looks once the journal is read
                continue
            if run.stopping_of(entries) or run.open_releases(entries):
                self.rounds.add(reference)
        self.look_for_chats(repositories=repositories)

    def send_unsent(self, sending_only=False):
        """An update ended without a restart: the messages left unsent are flushed now, also when it is to be tried again later.
        `sending_only` is the daemon's word for a part of them; the core flushes them all."""
        self.harvest_chats()        # a flush that ended is not to keep its task from a new one
        self.look_for_chats()
        for ref in list(self.chat_wait.values()):
            self.flush_chat(ref)

    def look_for_chats(self, repositories=None):
        """The outboxes of `repositories`, else of every pulled one, are looked at for messages left unsent (queued, or sending without a reply)."""
        repositories = self.pulled if repositories is None else repositories
        for repository, name in chat.outboxes(self.state):
            if repository in repositories:
                try:
                    ref = refs.of_name(self.loaded_of(repository), repository, name)
                except ValueError:      # an outbox of no workflow of the settings
                    continue
                self.chat_wait[ref.text()] = ref

    def finish_rounds(self):
        """Each task whose stop or release goes on: its processes are signalled until gone, then the entry that ends the round is written and the
        task is ready for the step that goes on (`stopping`). A task whose step is in flight is left to it."""
        for reference in sorted(self.rounds - self.flights.keys()):
            ref, engine = self.parsed(reference), self.engine(reference.rpartition("#")[0])
            if ref is None or ref.repository not in self.pulled:
                self.rounds.discard(reference)
                continue
            if engine is None or self.unreadable(reference):      # the round goes on when the settings load and the journal is read
                continue
            try:
                entries = Journal(ref.repository, ref.name(), self.state).read()
            except OSError:
                continue
            if run.stopping_of(entries) is None and not run.open_releases(entries):
                self.rounds.discard(reference)
                continue
            written = stopping.finish_stops(engine, [ref], self.log, self.clock) + stopping.release_rounds(engine, [ref], self.log, self.clock)
            if written:
                self.flying.pop(reference, None)
                self.run_is_over(reference, self.clock())

    def flush_chats(self, now):
        """The messages the owner wrote to the tasks that wait (`chat` events, a step that ended, the start): each is sent on the pool under the
        slot check, once the role of the task is not running."""
        self.harvest_chats()
        if not self.holds_for_update() and self.exit_code is None:
            for ref in list(self.chat_wait.values()):
                self.flush_chat(ref)

    def harvest_chats(self):
        for reference, future in list(self.chatting.items()):
            if future.done():
                del self.chatting[reference]
                if future.exception() is not None:
                    self.log(f"core: {reference}: the chat flush failed: {future.exception()!r}")

    def flush_chat(self, ref):
        reference, engine = ref.text(), self.engine(ref.repository)
        if engine is None or ref.repository not in self.pulled or reference in self.chatting:
            return
        if Journal(ref.repository, ref.name(), self.state).unreadable():     # the message waits until the journal is read
            return
        try:
            if not chat.pending(engine, ref) or chat.running(engine, ref):
                self.chat_wait.pop(reference, None)
                return
            resuming = chat.resuming(engine, ref)
        except (OSError, ValueError) as error:
            self.log(f"core: {reference}: the chat outbox is not read: {error}")
            return
        if not resuming and self.free_for(ref.repository) <= 0:     # a turn is a run: the message stays queued until a slot frees
            return
        self.chat_wait.pop(reference, None)
        self.chatting[reference] = self.pool.submit(chat.flush, engine, ref)

    # ---- the duties of the loop

    def migrate(self):
        """The journals of each pulled repository are migrated before a task of it is stepped (once; a journal that failed is tried again at each
        turn, and its task, or with no one journal to blame the whole repository, is held)."""
        for repository in sorted(self.pulled - self.migrated):
            engine = self.engine(repository)
            if engine is None:
                continue
            before = self.unmigrated.get(repository) or {}
            try:
                changed, failed = migrations.run(engine, only=set(before) or None), {}
            except migrations.Unmigrated as error:
                changed, failed = error.changed, {reference: str(why) for reference, why in error.failed.items()}
                for reference, why in failed.items():
                    if before.get(reference) != why:        # logged once while the reason stays
                        self.log(f"core: {reference}: the journal is not migrated: {why}")
            except Exception as error:
                self.log(f"core: {repository}: the journals are not migrated: {error}")
                self.unmigrated.setdefault(repository, None)
                continue
            for reference in changed:
                self.log(f"core: {reference}: journal migrated")
            if failed:
                self.unmigrated[repository] = failed
            else:
                self.unmigrated.pop(repository, None)
                self.migrated.add(repository)

    def held_unmigrated(self, reference):
        """Whether the task waits for the migration of its journal."""
        failed = self.unmigrated.get(reference.rpartition("#")[0], False)
        return failed is None or (failed is not False and reference in failed)

    def unreadable(self, reference):
        """Whether the journal of the task cannot be read (`Journal.unreadable`): nothing is started for it and nothing is written there."""
        ref = self.parsed(reference)
        return ref is not None and Journal(ref.repository, ref.name(), self.state).unreadable() is not None

    def held(self, reference):
        """Whether the task waits: for the migration of its journal, or until its journal can be read."""
        return self.held_unmigrated(reference) or self.unreadable(reference)

    def sweep(self, now):
        """Every `daemon.safety_interval` seconds: the begun tasks of each pulled repository are ready, whatever changed."""
        if now < self.next_safety:
            return
        self.next_safety = now + self.value("daemon.safety_interval")
        for repository in sorted(self.pulled):
            for reference in events.sweep(self.store, repository, lambda reference: self.begun(reference), now):
                self.log(f"core: {reference}: ready by the safety sweep")

    def begun(self, reference):
        ref = self.parsed(reference)
        if ref is None:
            return False
        if self.unreadable(reference):
            return True     # it has a journal, so it was begun
        return bool(Journal(ref.repository, ref.name(), self.state).read())

    def start_job(self, kind, repository, now, every, work):
        """`work(engine)` on the pool, at most one of the kind for the repository at a time, again after `every` seconds."""
        key = (kind, repository)
        if key in self.jobs or now < self.job_due.get(key, 0.0) or (engine := self.engine(repository)) is None:
            return
        self.job_due[key] = now + every
        self.jobs[key] = self.pool.submit(work, engine)

    def start_machine_job(self, kind, now, every, work):
        """`work()` on the pool, a job of the whole machine: at most one of the kind at a time, again after `every` seconds."""
        key = (kind, None)
        if key in self.jobs or now < self.job_due.get(key, 0.0):
            return
        self.job_due[key] = now + every
        self.jobs[key] = self.pool.submit(work)

    def run_jobs(self, now):
        """The timed jobs, each on the pool: of each pulled repository, the open writes rechecked every
        `writes.recheck_after` and noticed, the runs without isolation swept, the newer runs closed after each pass;
        of the machine, while the core serves alone, what `jobs.tend_machine` starts."""
        for key, future in list(self.jobs.items()):
            if future.done():
                del self.jobs[key]
                if future.exception() is not None:
                    self.log(f"core: {key[1] or 'the machine'}: {key[0]} failed: {future.exception()!r}")
        watch = self.value("core.watch_interval")
        jobs.tend_machine(self, now)
        for repository in sorted(self.pulled):
            self.start_job("sweep legacy", repository, now, daemon.LEGACY_EVERY, lambda engine: jobs.sweep_legacy(self, engine))
            self.start_job("recheck writes", repository, now, self.value("writes.recheck_after"), lambda engine, now=now: self.recheck_writes(engine, now))
            self.start_job("notice writes", repository, now, watch, lambda engine: self.notice_writes(engine))
            if self.remote:     # its hub closes the newer runs
                continue
            self.start_job("close newer", repository, now, self.value("daemon.poll_interval"), lambda engine: daemon.close_newer(engine))

    def recheck_writes(self, engine, now):
        """The writes of the repository open longer than `writes.recheck_after`: those a read proves are settled (`writes/verify.py`)."""
        after = self.value("writes.recheck_after")
        try:
            old = [found.op.id for found in ledger.open_ops(self.state, engine.repository)
                   if verify.verifiable(found.op) and now - datetime.fromisoformat(found.at).timestamp() > after]
            if old:
                verify.recheck(engine, self.state, engine.repository, old, log=self.log)
        except (ledger.LedgerError, OSError) as error:
            self.log(f"core: {engine.repository}: the open writes were not rechecked: {error}")

    def notice_writes(self, engine):
        """One inbox notice in journal 0 per write open longer than `writes.notice_after`; that of a settled one is closed (`writes/held.py`)."""
        try:
            held.sync(self.state, engine.repository, self.value("writes.notice_after"), self.clock(), problems.writes_count_from(engine))
        except (ledger.LedgerError, OSError) as error:
            self.log(f"core: {engine.repository}: the notices of the open writes were not written: {error}")

    def notice_all_writes(self):
        """The notices of the open writes of every pulled repository, now."""
        for repository in sorted(self.pulled):
            if (engine := self.engine(repository)) is not None:
                self.notice_writes(engine)
        if self.door is not None:
            self.door.front.inbox_changed = True

    def watch_paused_reads(self):
        """One inbox notice for each GitHub account whose reads are paused (`daemon.rate_reserve`), in journal 0 of the first pulled repository
        that reads through it, closed when the reads go on. The first look at a repository closes the notice an earlier daemon left, and asks
        again when the pause goes on."""
        if self.intake is None:
            return
        def not_kept(repository, error):     # a notice that cannot be written must not stop the queue
            self.log(f"core: {repository}: the notice of the paused reads was not kept: {error}")

        paused = []
        for repository in sorted(self.pulled):
            engine = self.engine(repository)
            if engine is None:
                continue
            try:
                found = self.intake.paused_reads(engine)
            except Exception as error:
                not_kept(repository, error)
                continue
            if found is None:
                self.paused.discard(repository)
            else:
                self.paused.add(repository)
            paused.append((repository, found))
        for repository, reserve in events.pause_notices(paused).items():
            if not events.tell_again(self.pause_shown, repository, reserve):
                continue
            try:
                self.tell_pause(repository, reserve)
                self.pause_shown[repository] = None if reserve is None else reserve.reset
            except Exception as error:
                not_kept(repository, error)

    def tell_pause(self, repository, reserve):
        """Close the notice of a paused read in journal 0 of the repository, and ask it anew for the `reserve` GitHub told (None: not)."""
        notices = Journal(repository, 0, self.state)
        ask = inbox.open_ask_of(notices.read(), daemon.RATE_LIMITED_TOKEN, daemon.RATE_LIMITED)
        if ask:
            notices.append(inbox.closing_step(ask, "core", "resumed"))
        if reserve is not None:
            at = datetime.fromtimestamp(reserve.reset).astimezone().isoformat(timespec="seconds")
            notices.append({"asked": f"{daemon.RATE_LIMITED}: reads paused until {at}", "token": daemon.RATE_LIMITED_TOKEN, "options": {},
                            "head": None, "source": "core", "reason": f"GitHub has {reserve.remaining} requests left (daemon.rate_reserve is "
                            f"{self.loaded_of(repository).value('daemon.rate_reserve')})"})
            self.log(f"core: {repository}: {daemon.RATE_LIMITED}: reads paused until {at}")
        if (ask or reserve is not None) and self.door is not None:
            self.door.front.inbox_changed = True

    def watch_idle_queues(self, now):
        """The idle queue of each pulled repository; a runner's is its hub's to watch."""
        for repository in [] if self.remote else sorted(self.pulled):
            self.watch_idle(repository, now)

    def watch_idle(self, repository, now):
        """A free slot, a task that could start, starting allowed, and no start for `daemon.idle_notice` seconds: one inbox notice in the
        repository's journal 0, closed when a step of the repository starts (`moving`)."""
        limit = self.value("daemon.idle_notice")
        if limit <= 0 or self.holds_for_update() or repository in self.paused or not self.may_start(repository) or self.free_for(repository) <= 0:
            return
        if sum(1 for flight in self.flights.values() if flight.hung) >= self.workers:
            return      # every thread is hung: its own notice says why no step starts
        engine = self.engine(repository)
        if engine is None or now - self.started.setdefault(repository, now) < limit or repository in self.idle_open:
            return
        notices = Journal(repository, 0, self.state)
        if inbox.open_ask_of(notices.read(), daemon.IDLE_TOKEN, daemon.IDLE):
            self.idle_open.add(repository)      # a notice of an earlier core is still open
            return
        found = problems.open_problems(self.state)      # a task held back by a problem of a service could not start
        if not any(item.repository == repository and item.due <= now and not self.held(item.reference)
                   and problem_cases.may_ask(found, item.reference, self.flights) for item in self.store.ready()):
            return
        seconds = int(now - self.started[repository])
        notices.append({"asked": f"{daemon.IDLE}: nothing has started for {seconds} seconds", "token": daemon.IDLE_TOKEN, "options": {}, "head": None,
                        "reason": f"a slot is free and a task could start, but none has started for {seconds} seconds (daemon.idle_notice is {limit})",
                        "source": "core"})
        self.idle_open.add(repository)
        self.log(f"core: {repository}: {daemon.IDLE}: nothing has started for {seconds} seconds")

    def moving(self, repository):
        """A step of the repository started: the idle clock begins again, and an open idle notice is closed."""
        self.started[repository] = self.clock()
        first = repository not in self.moved      # the first start since the core began: the notice an earlier daemon asked is closed too
        self.moved.add(repository)
        if repository in self.idle_open or first:
            self.idle_open.discard(repository)
            notices = Journal(repository, 0, self.state)
            if ask := inbox.open_ask_of(notices.read(), daemon.IDLE_TOKEN, daemon.IDLE):
                notices.append(inbox.closing_step(ask, "core", "moving"))
                if self.door is not None:
                    self.door.front.inbox_changed = True

    # ---- the code

    def look_at_code(self, now):
        """Every `core.watch_interval` seconds the runtime checkout's `HEAD` (the door updates the checkout, or another process): when it
        moved, no new step starts, and once the steps in flight have ended (or `daemon.update_wait` seconds passed) the core exits to start again on the
        new code."""
        if self.started_at is None or self.exit_code is not None:
            return
        if now >= self.next_head:
            self.next_head = now + self.value("core.watch_interval")
            head = self.checkout.head()
            if head is not None and head != self.started_at and head != self.moved_to:
                self.log(f"core: the code moved to {head[:12]}: no new step starts; restarting when the steps in flight end")
                self.moved_to, self.moved_at = head, self.moved_at if self.moved_at is not None else now
        if self.moved_to is None:
            return
        if self.flights and now - self.moved_at < self.value("daemon.update_wait"):
            return
        gate = chat.hold_sends(self.state)          # a send the API or the hub's relay is starting
        if gate is None and now - self.moved_at < self.value("daemon.update_wait"):
            return
        self.chat_gate = gate
        self.exit_code = daemon.RESTART_CODE
        self.log(f"core: exiting with {daemon.RESTART_CODE} to start again on the code at {self.moved_to[:12]}")

    # ---- the leases and the runs

    def renew(self, now):
        """Every `lease.ttl / 3` seconds the leases of the tasks held: a step in flight, a run that goes on, a hung thread."""
        if now < self.next_renew:
            return
        self.next_renew = now + self.value("lease.ttl") / 3
        held = [(lease.reference, lease.generation) for lease in self.store.leases() if lease.executor == self.executor]
        if self.remote:
            self.renew_at_hub(held, now)
            return
        for lost in renew_leases(self.store, self.executor, held, lambda reference: NO_GENERATION, now):
            self.log(f"core: the lease of {lost.reference} is lost")
            events.record_event(self.store, "lease lost", lost.reference.rpartition("#")[0], lost.reference, {}, now)

    def renew_at_hub(self, held, now):
        if not held:
            return
        try:
            _, answer = self.remote("renew", {"executor": self.as_executor(),
                                              "leases": [{"reference": reference, "generation": list(generation)} for reference, generation in held]})
        except hub_link.Unreachable:
            return
        for row in answer.get("renewed") or []:
            with self.store.transaction() as tx:
                if (lease := tx.lease(row["reference"])) is not None:
                    tx.put_lease(replace(lease, until=self.hub_expiry(row, now)))
        for reference in answer.get("lost") or []:
            self.lose(reference, now)

    def expire(self, now):
        """A hub takes back the tasks of the runners whose leases expired."""
        if not hub.is_hub(self.loaded):
            return
        for reference in return_expired(self.store, self.machine, now):
            self.log(f"core: the lease of {reference} expired")

    def watch_runs(self, now):
        """Every `core.watch_interval` seconds: a held task with fewer running agents than before has a run that ended, and
        the runs a step in flight has begun since it started are marked as the core's."""
        if now < self.next_watch:
            return
        self.next_watch = now + self.value("core.watch_interval")
        for reference, flight in list(self.flights.items()):
            if not flight.future.done() and flight.ref.repository in self.pulled:
                try:
                    self.mark(reference, flight.engine, flight.ref)
                except OSError as error:
                    self.log(f"core: the runs of {reference} are not marked: {error}")
        for reference in list(self.flying):
            if reference not in self.flights:
                self.look_at_runs(reference, now, self.flying[reference])
        fired = self.look_at_ends(now)
        if now >= self.next_run_check:
            self.next_run_check = now + self.value("core.run_check_interval")
            self.check_runs(now, fired)

    def watch(self, reference, entries):
        """The runs the journal says are unfinished are the runs of the held task: their folders (of the engine the core has then) are what it
        looks at."""
        found = runs.handled(entries)
        self.reaped -= self.watching.get(reference, {}).keys() - found.keys()
        if found:
            self.watching[reference] = found
            self.reported[reference] = self.reported.get(reference, set()) & found.keys()
        else:
            self.watching.pop(reference, None)
            self.reported.pop(reference, None)

    def run_ended(self, reference, handle, now, why):
        """The end of the run `handle` of a task is an event; a task whose step is in flight is not touched (the step sees the run itself and
        its harvest looks at the runs again)."""
        if reference in self.flights:
            return False
        self.reported.setdefault(reference, set()).add(handle)
        self.reaped.discard(handle)
        self.run_is_over(reference, now)
        self.log(f"core: {reference}: a run ended ({why})")
        return True

    def look_at_ends(self, now):
        """The ends of runs the core sees at once: the `exit` file of a run's folder, and a leader of `processes.LEADERS` that exited (it is
        reaped, so it is no zombie, whichever engine object started it). Returns the `(reference, handle)` of the runs it made events of."""
        fired = set()
        watched = self.runs_watched()
        mine = {handle for _, handle, _ in watched}
        self.reaped = (self.reaped | set(processes.reap_leaders())) & mine    # only the watched runs are kept: the set cannot grow without bound
        for reference, handle, home in watched:
            if handle in self.reported.get(reference, ()) or not (handle in self.reaped or runs.exited(home)):
                continue
            if self.run_ended(reference, handle, now, "exit" if runs.exited(home) else "leader exited"):
                fired.add((reference, handle))
        return fired

    def check_runs(self, now, fired):
        """The run check, every `core.run_check_interval` seconds: a run of a held task whose leader is gone with no `exit` has ended too."""
        for reference, handle, home in self.runs_watched():
            if (reference, handle) not in fired and runs.leader_gone(home) and self.run_ended(reference, handle, now, "leader gone"):
                fired.add((reference, handle))

    def runs_watched(self):
        """`(reference, handle, folder)` of every run of a held task, the folder as the engine of the repository keeps it now."""
        found = []
        for reference, kinds in list(self.watching.items()):
            engine = self.engine_of_runs(reference.rpartition("#")[0])
            for handle, kind in kinds.items():
                home = runs.run_home(engine, kind, handle) if engine is not None else None
                if home is not None:
                    found.append((reference, handle, home))
        return found

    def look_at_runs(self, reference, now, before):
        """Count the running agents of a held task; when fewer than `before` the end of a run is an event."""
        repository = reference.rpartition("#")[0]
        engine = self.engine_of_runs(repository)
        if engine is None or repository not in self.pulled:
            return
        if self.unreadable(reference):      # which runs it has is not known: it holds no slot and no lease until its journal is read
            self.flying.pop(reference, None)
            lease = self.store.lease(reference)
            if lease is not None and lease.executor == self.executor and reference not in self.flights:
                self.release(lease, now)
            return
        try:
            ref = refs.parse(engine.loaded, reference)
            entries = Journal(repository, ref.name(), self.state).read()
        except (ValueError, OSError):
            return
        running = daemon.agents_running(engine, daemon.handles_of(entries))
        self.mark(reference, engine, ref)
        if running:
            self.flying[reference] = running
        else:
            self.flying.pop(reference, None)
        if running < before:
            self.run_is_over(reference, now)
            self.log(f"core: {reference}: a run ended")


STOP_GRACE = 1      # seconds past `daemon.stop_wait` a stop has to end by itself before `guard_stop` leaves for it
STOP_LOOK = 0.05    # seconds between two looks at what a told stop waits for


def leave(code):
    """End the process at once with `code`: the adapter programs stop and the log is flushed; what still runs on the pool is not waited for."""
    bridge.stop_all()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def stop_deadline(core, noted) -> float:
    """When the told stop must be over, by the core's clock; the first who asks sets it (`noted`)."""
    return noted.setdefault("at", core.clock() + core.value("daemon.stop_wait"))


def guard_stop(core, stop, over, noted, leave):
    """Leave when a told stop is not over in its time: a turn or the close may block for good."""
    stop.wait()
    if over.is_set():
        return
    deadline = stop_deadline(core, noted)
    core.log(f"core: the stop waits for what is in flight, at most {core.value('daemon.stop_wait')} seconds")
    while not over.wait(STOP_LOOK):
        if core.clock() >= deadline + STOP_GRACE:
            core.log("core: the stop waited long enough: leaving")
            leave(core.exit_code or 0)
            return


def serve_until_stopped(core, stop, leave):
    """Serve `core` until `stop` is set or it asks for its exit, and close it. A told stop waits for the work in flight for `daemon.stop_wait`
    seconds at most; what still runs then is cut off by `leave(code)`. An exit for an update waits for none (`run_core`)."""
    over, noted, cut = threading.Event(), {}, False
    threading.Thread(target=guard_stop, args=(core, stop, over, noted, leave), daemon=True, name="stop-guard").start()
    try:
        asyncio.run(core.serve(stop))
        if stop.is_set() and core.exit_code is None:
            deadline = stop_deadline(core, noted)
            while (busy := bool(core.unfinished())) and core.clock() < deadline:
                time.sleep(STOP_LOOK)
            cut = busy      # the steps keep what they write through until here: the core closes after the wait
    finally:
        core.shutdown()
        bridge.stop_all()      # the adapter programs
        over.set()
        stop.set()      # a guard that was never told to stop ends
    core.log("core stopped")
    if cut:
        leave(core.exit_code or 0)


def run_core(machine_file, log=print):
    """Serve in the foreground until SIGTERM or SIGINT; `AlreadyRunning` when another core holds the lock."""
    core = Core(machine_file, log=lambda text: log(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"), door=Door)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    with serving(core.state):
        core.start()
        serve_until_stopped(core, stop, leave)
    if core.exit_code and core.flights:     # an update past `daemon.update_wait`: the exit cuts the steps off, the interpreter would wait for them
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(core.exit_code)
    return core.exit_code or 0
