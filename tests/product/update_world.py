"""The threaded fake world of the update scenarios.

A daemon loop runs in a thread over a fake world of repositories; `Daemon.leave` is replaced so it records its exit instead of
killing the test process. The world holds the code checkout the daemon updates (a real bare remote and clone), the tasks and
their branches/PRs (the fakes of `tests/product/world.py`), and agents the test runs, finishes or vanishes on command.
A step of one task can block until the test releases it, which is what "a step in flight" is. The clock is the test's: it
advances the daemon's poll and update deadlines without waiting in real time.
"""
from __future__ import annotations

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

from vataga import shipped
from vataga.agents import protocol
from vataga.engine import providers, run, settings
from vataga.engine import daemon as daemon_module
from vataga.engine.agent import FINISHED, RUNNING, UNKNOWN
from vataga.engine.journal import Journal
from vataga.engine.ports import Task
from tests.engine.numbered import Numbered
from tests.product.patience import WAIT
from tests.product.world import Agent, Git, Host, World

#: the task number each repository's card carries (the fake git names a worktree by it)
TASK_OF = {"alpha": 1, "beta": 2}


def before_worker(loaded, repository):
    """The nodes of `task` whose `next` is its worker."""
    return {edge.from_ for edge in loaded.scheme(repository, "task").edges if edge.to == "worker" and edge.id == f"{edge.from_}: next"}


def git(*args, cwd=None):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class Remote:
    """A bare remote with `main` and `release`, and the clone the daemon's code runs from."""

    def __init__(self, root):
        self.bare, self.work, self.runtime = root / "origin.git", root / "work", root / "runtime"
        git("init", "--bare", "-b", "main", str(self.bare))
        git("clone", str(self.bare), str(self.work))
        (self.work / "vataga").mkdir()
        (self.work / "vataga" / "__init__.py").write_text("")
        (self.work / "vataga" / "engine").mkdir()                 # an update loads the settings with the new commit's loader
        (self.work / "vataga" / "engine" / "__init__.py").write_text("")
        (self.work / "vataga" / "engine" / "settings.py").write_text("def load(*args, **kwargs): pass\n")
        (self.work / "vataga" / "shipped.py").write_text("DIR = None\n")
        git("add", "vataga", cwd=self.work)
        git("commit", "-m", "one", cwd=self.work)
        git("push", "origin", "main", "main:release", cwd=self.work)
        self.first = git("rev-parse", "HEAD", cwd=self.work)

    def push(self, *refs):
        """A new commit of `work`, pushed to `refs`; its hash."""
        git("commit", "--allow-empty", "-m", "next", cwd=self.work)
        git("push", "origin", *(f"HEAD:{ref}" for ref in refs), cwd=self.work)
        return git("rev-parse", "HEAD", cwd=self.work)

    def clone(self):
        git("clone", "-b", "release", str(self.bare), str(self.runtime))

    def head(self):
        return git("rev-parse", "HEAD", cwd=self.runtime)


class Clock:
    """The daemon's clock: a frozen time the test advances."""

    def __init__(self, start=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)):
        self._dt = start
        self._lock = threading.Lock()

    def __call__(self):
        with self._lock:
            return self._dt.timestamp()

    def now(self):
        with self._lock:
            return self._dt

    def advance(self, seconds):
        with self._lock:
            self._dt += timedelta(seconds=seconds)


class RepoTracker(Numbered):
    """One repository's tracker: its single card, its status, no epics."""

    def __init__(self, world, number, noted=None):
        self.w, self.number, self.noted = world, number, noted

    def queue(self):
        """The read of the queue, noted (`noted`) before it answers: a tracker that answers slowly is read late, and the test sees when."""
        if self.noted is not None:
            self.noted()
        return super().queue()

    def task(self, number):
        return Task(number, f"task {number}", self.w.states.get(number, "open"), self.w.labels.get(number, "queue"),
                    f"https://t/{number}", "body")

    def queue_candidates(self):
        if self.w.states.get(self.number) == "open" and self.w.labels.get(self.number, "queue") == "queue":
            return [self.task(self.number)]
        return []

    def blockers(self, number):
        return []

    def epic_tasks(self, number):
        return []

    def epic_of(self, number):
        return None

    def mentions(self, me, since):
        return []

    def set_status(self, number, event):
        self.w.states.setdefault(number, "open")
        self.w.labels[number] = event
        return True

    def closing_reference(self, number):
        return f"Closes #{number}"

    def close(self, number, reason):
        self.w.states[number] = "closed"
        return True


class ControlledAgent(Agent):
    """The fake agent whose runs the test runs, finishes or vanishes: a worker is RUNNING until told, a chat turn writes its events."""

    def __init__(self, world, runs_root, verdicts=None):
        super().__init__(world, verdicts)
        self.runs_root = Path(runs_root)
        self.runs_root.mkdir(parents=True, exist_ok=True)
        self.state = {}        # handle -> RUNNING / FINISHED / UNKNOWN
        self.results = {}      # handle -> the result of the run
        self.chat_turns = []   # the chat turns started, with their spec and handle
        self.interrupted_chat_thread = None
        self.chat_thread = None
        self.real = {}         # handle -> the AdapterAgent whose real processes are this run (a run the test kills)

    def lost(self, handle):
        return self.real[handle].lost(handle) if handle in self.real else None

    def leftover(self, handle):
        return self.real[handle].leftover(handle) if handle in self.real else None

    def stop(self, handle, force=False):
        return self.real[handle].stop(handle, force) if handle in self.real else "gone"

    def start(self, spec, handle=None, env=None, isolate=False):
        role, folder, prompt = spec.role, spec.folder, spec.prompt
        number = int(folder.rsplit("/sp-", 1)[1]) if folder.rsplit("/", 1)[-1].startswith("sp-") else None
        self.starts.append((role, number, handle))
        self.prompts.append((role, number, prompt))
        if role == "chat":
            self.chat_thread = threading.current_thread()
            home = self.runs_root / handle
            home.mkdir(parents=True, exist_ok=True)
            protocol.append_event(home, {"type": "message", "text": "thinking"})
            protocol.append_event(home, {"type": "message", "text": "echo: " + prompt})
            self.results[handle] = {"verdict": "replied", "data": {}, "session": spec.resume}
            self.state[handle] = RUNNING
            self.chat_turns.append({"spec": spec, "handle": handle})
            return handle
        verdict, data = self.verdicts.get((role, number), ("done" if role == "worker" else "go", {}))
        (self.runs_root / handle).mkdir(parents=True, exist_ok=True)       # a run has its folder, which the core marks
        self.results[handle] = {"verdict": verdict, "data": data, "session": "s"}
        self.state[handle] = RUNNING
        return handle

    def poll(self, handle):
        if threading.current_thread() is self.interrupted_chat_thread:
            raise RuntimeError("old daemon stopped during chat flush")
        if handle in self.real:
            return self.real[handle].poll(handle)
        return self.state.get(handle, UNKNOWN)

    def result(self, handle, hidden=()):
        return self.real[handle].result(handle, hidden) if handle in self.real else self.results[handle]

    def home(self, handle):
        return (self.real[handle].state if handle in self.real else self.runs_root) / handle

    def finish(self, handle):
        """Let the run end, with the result it was started with."""
        self.state[handle] = FINISHED

    def vanish(self, handle):
        """Make the run vanish: the agent no longer knows it, so its poll answers UNKNOWN."""
        self.state[handle] = UNKNOWN


class Running:
    """The daemon loop in a thread: it ticks when the test asks, records the exit `leave` is given, and never exits the process."""

    def __init__(self, world, daemon):
        self.world, self.daemon = world, daemon
        self.kick = threading.Event()
        self.ticked = threading.Event()
        self.halted = threading.Event()
        self.exit_code = None
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        while not self.halted.is_set():
            self.kick.wait()
            self.kick.clear()
            if self.halted.is_set():
                break
            try:
                self.daemon.tick()
            except Exception as error:      # the test must see it, not a silent thread
                self.error = error
                self.ticked.set()
                return
            if self.daemon.exit_code is not None:
                self.leave(self.daemon.exit_code)
                return
            self.ticked.set()

    def leave(self, code):
        """The replacement of `Daemon.leave`: record the exit and stop the loop, in this process."""
        self.exit_code = code
        self.halted.set()
        self.ticked.set()

    def tick(self, timeout=WAIT):
        self.ticked.clear()
        self.kick.set()
        if not self.ticked.wait(timeout):
            raise AssertionError("the daemon did not tick")
        if self.error is not None:
            raise self.error

    def stop(self):
        self.halted.set()
        self.kick.set()
        self.thread.join(timeout=5)


class Tapped:
    """A port that notes each call it gets, with who made it and for which repository: `calls` holds `(who, repository, method)`."""

    def __init__(self, inner, calls, who, repository):
        self.inner, self.calls, self.who, self.repository = inner, calls, who, repository

    def __getattr__(self, name):
        found = getattr(self.inner, name)
        if not callable(found):
            return found

        def call(*args, **kwargs):
            self.calls.append((self.who, self.repository, name))
            return found(*args, **kwargs)
        return call


class UpdateWorld:
    """The fake world of one scenario: a daemon over the fake repositories, a real code remote, and controllable runs.

    `pulled`: the repositories whose settings say `core = "pull"`, all of them unless said: a `Core` serves them (`start_core`), and `tick` turns
    it after the daemon, which then steps nothing of theirs and stands for the core's front door.
    `code`: False for a world with no code checkout (no remote, no clone, the restart off) where a scenario's rule does not touch the code.
    `numbers`: the number of each repository's one card (the default keeps alpha's 1 and beta's 2). `fake`: `fake(engine, ref)` stands for
    `run.step` where given. `tap`: the daemon and the core get each its own tapped ports, and `calls` notes what they ask of them.
    """

    def __init__(self, tmp_path, repositories=("alpha",), update_wait=120, poll_interval=10, repository_extra="", engine_extra="",
                 command=None, pulled=None, numbers=None, fake=None, tap=False, queue=None, safety_interval=100000000, code=True, start=None, core=True):
        self.tmp = Path(tmp_path)
        self.numbers, self.fake, self.tap, self.calls, self.steps = numbers or TASK_OF, fake, tap, [], []
        self.pulled, self.extras, self.core, self.cores = set(repositories if pulled is None else pulled), [], None, []
        self.safety_interval = safety_interval
        self.queue_reads, self.queue_slow = [], 0        # what the world was at each read of a queue; the seconds a read takes (the daemon's clock)
        self.state = self.tmp / "state"
        self.code = code
        self.remote = Remote(self.tmp) if code else None
        if code:
            self.remote.clone()
        self.clock = Clock(start) if start else Clock()
        self.world = World(states={self.numbers[name]: "open" for name in repositories},
                           blockers={self.numbers[name]: [] for name in repositories},
                           members={}, labels={self.numbers[name]: "queue" for name in repositories})
        self.agent = ControlledAgent(self.world, self.tmp / "runs")
        self.blocked = {}       # (repository, task number) -> the Event that ends the step
        self.block_worker = {}  # (repository, task number) -> the Event that ends the worker step, once the task is at it
        self.engines = {}
        machine = self.tmp / "machine.toml"
        machine.write_text("")
        self.repositories, self.repository_extra, self.engine_extra = repositories, repository_extra, engine_extra
        self.update_wait, self.poll_interval, self.queue = update_wait, poll_interval, {"parallel": 4, **(queue or {})}
        self.write_settings()
        self.loaded = settings.load(None, machine, shipped=shipped.DIR)
        for name in repositories:
            self.engines[name] = run.Engine(
                settings.load(name, machine, shipped=shipped.DIR), name, RepoTracker(self.world, self.numbers[name], self.note_queue_read),
                Host(self.world), Git(self.world, self.tmp), self.agent, state=self.state,
                choose=lambda role, loaded, now, **_: providers.Pick("claude:sonnet"))
            self.engines[name].command = command
        self.daemon = self._daemon()
        self.running = Running(self, self.daemon)
        self.daemon.leave = self.running.leave
        # as `Daemon.serve` does before its loop: look at the code, flush the chats that are waiting, then tick
        self.daemon.look_at_code()
        self.daemon.record_first()
        self.running.start()
        if self.pulled and core:
            self.start_core()

    def write_settings(self):
        """The machine's `engine.toml` as the world is now: what the owner edits (`pull`, `unpull`, `set_queue`) is written here, and read again by whoever reloads."""
        names = self.repositories
        (self.tmp / "engine.toml").write_text(
            '[skills]\nadapter = "none"\n'
            + "".join(f'[repositories."{name}"]\nengine = "new"\ntracker = "fake:{name}"\nbase = "main"\n'
                      + ('core = "pull"\n' if name in self.pulled else "") + self.repository_extra for name in names)
            + (f'[daemon]\ncode_repository = "{names[0]}"\ncode_ref = "release"\nruntime_path = "{self.remote.runtime}"\n' if self.code else "[daemon]\n")
            + f'update_wait = {self.update_wait}\n'
              f'poll_interval = {self.poll_interval}\nsafety_interval = {self.safety_interval}\n'
              f'[sources.default]\npoll_interval = {self.poll_interval}\n'
              + "[queue]\n" + "".join(f"{key} = {value}\n" for key, value in self.queue.items()) + self.engine_extra)

    def pull(self, *names):
        self.pulled |= set(names)
        self.write_settings()

    def unpull(self, *names):
        self.pulled -= set(names)
        self.write_settings()

    def set_queue(self, **values):
        self.queue.update(values)
        self.write_settings()

    def _step(self, who):
        def step(engine, ref):
            """The real step (or `fake`), except the one the test blocks: that one waits for its Event before it runs."""
            self.steps.append((who, engine.repository, ref.text()))
            key = (engine.repository, ref.name())
            event = self.blocked.get(key)
            if event is not None:
                event.wait()
            elif key in self.block_worker:
                # the worker step of a task that is at the step before its worker: blocked until the test lets it start
                entries = Journal(engine.repository, ref.name(), self.state).read()
                last = next((e.get("step") for e in reversed(entries) if e.get("step") and e.get("result")), None)
                if last in before_worker(engine.loaded, engine.repository):
                    self.block_worker[key].wait()
            return (self.fake or run.step)(engine, ref)
        return step

    def _connect(self, who):
        def connect(loaded, repository):
            engine = self.engines[repository]
            if not self.tap:
                return engine
            return replace(engine, tracker=Tapped(engine.tracker, self.calls, who, repository), host=Tapped(engine.host, self.calls, who, repository))
        return connect

    def _daemon(self):
        return daemon_module.Daemon(
            self.tmp / "machine.toml", state=self.state, connect=self._connect("daemon"),
            step=self._step("daemon"), clock=self.clock, now=self.clock.now, log=lambda text: None,
            pool=ThreadPoolExecutor(max_workers=8))

    def start_core(self, door=None):
        """A core starts over the world's state (a new epoch); a core before it is left as it is, as a killed one is."""
        from vataga.dispatch.adapters.serve import Core
        self.core = Core(self.tmp / "machine.toml", state=self.state, connect=self._connect("core"), step=self._step("core"), clock=self.clock,
                         log=lambda text: None, pool=ThreadPoolExecutor(max_workers=8), machine="alpha-machine",
                         **({"door": door} if door else {}))
        self.core.start()
        self.cores.append(self.core)
        # the world's daemon stands for the core's front door where no door is made: its update of the code waits for the core's steps
        self.daemon.awaited = self.core.flights
        return self.core

    def kill_core(self):
        """The core is killed: its threads are left to end, nothing is released or settled."""
        found, self.core = self.core, None
        found.pool.shutdown(wait=False)
        found.store.close()

    def core_steps(self, repository=None):
        return [step for who, found, step in self.steps if who == "core" and repository in (None, found)]

    def note_queue_read(self):
        """A tracker's queue is read: note how many runs had started and which results the journals held, then take the read's time."""
        recorded = {name: [(e.get("step"), e.get("result")) for e in Journal(name, str(self.numbers[name]), self.state).read() if e.get("result")]
                    for name in self.repositories}
        self.queue_reads.append({"starts": len(self.agent.starts), "recorded": recorded})
        self.advance(self.queue_slow)

    def in_flight(self, reference):
        return reference in self.busy()

    def busy(self):
        """`{reference: future}` of every step in flight, the daemon's and the core's."""
        found = dict(self.daemon.busy)
        if self.core is not None:
            found.update({reference: flight.future for reference, flight in dict(self.core.flights).items()})
        return found

    def settle(self):
        """Wait until what a turn handed to a pool is done: the steps (but one the test blocks), the passes, the reads and the jobs."""
        held = {f"{repository}#{number}" for (repository, number), event in (*self.blocked.items(), *self.block_worker.items())
                if not event.is_set()}
        futures = [future for reference, future in self.busy().items() if reference not in held]
        if self.core is not None:
            futures += [*self.core.passing.values(), *self.core.reading.values(), *self.core.jobs.values()]
        self.wait_until(lambda: all(future.done() for future in futures), what="the steps to end")

    # -- the world the steps drive

    def engine(self, repository):
        return self.engines[repository]

    def ref(self, repository, number):
        from vataga.engine.refs import Ref
        return Ref(repository, "task", str(number), "")

    def block(self, repository, number):
        """Make the step of that task wait here until `release` is called; it is the step in flight."""
        event = Event()
        self.blocked[(repository, str(number))] = event
        return event

    def release(self, repository, number):
        key = (repository, str(number))
        if key in self.blocked:
            self.blocked[key].set()
        if key in self.block_worker:
            self.block_worker[key].set()

    def block_worker_step(self, repository, number):
        """Block the worker step of a task that is at the step before its worker, until `release` is called."""
        event = Event()
        self.block_worker[(repository, str(number))] = event
        return event

    def tick(self):
        self.running.tick()
        if self.core is not None:
            self.core.tick()

    def advance(self, seconds):
        self.clock.advance(seconds)

    def turn(self, seconds=None):
        """A poll interval passes, and turns are taken at that moment until nothing more follows from it: the core reads what a step waits for
        and steps the task again, and a read is fresh only while the clock stands."""
        self.advance(self.poll_interval + 1 if seconds is None else seconds)
        for _ in range(20):
            self.tick()
            self.settle()
            if self.core is None or not (self.core.flights or self.core.passing or self.core.reading or self.core.store.ready(self.clock())):
                break
        self.tick()

    def move_code(self, tick=True):
        """Push a new commit to the code's ref; the daemon sees it at its next tick and, with nothing in flight, exits."""
        self.new_commit = self.remote.push("release")
        self.advance(1000)              # past the poll interval: the next tick reads the ref
        if tick:
            self.running.tick()

    def worker(self, repository, number):
        """The handle of the task's last worker, or None."""
        for role, task, handle in reversed(self.agent.starts):
            if role == "worker" and task == number:
                return handle
        return None

    def chat_turn(self):
        return self.agent.chat_turns[-1] if self.agent.chat_turns else None

    def finish_chat(self):
        """Let the running chat turn end; the daemon that flushed it records its reply."""
        turn = self.chat_turn()
        if turn is None:
            raise AssertionError("no chat turn is running")
        self.agent.finish(turn["handle"])

    def outbox(self, repository, number):
        from vataga.engine import chat
        return chat.fold(chat.outbox(self.engine(repository), self.ref(repository, number)).read())

    def send_chat(self, repository, number, text, flush=False):
        """Admit the owner's message for the task; with `flush` the daemon is asked to send it (it does not send here)."""
        from vataga.engine import chat
        message = chat.send(self.engine(repository), self.ref(repository, number), text, flush_now=False)
        if flush:
            if self.core is None:
                self.daemon.ask_chat(self.ref(repository, number))
            else:
                self.wake(f"{repository}#{number}", "chat")
            self.tick()  # wait for the turn that starts the chat flush to finish
        return message

    def wait_until(self, predicate, timeout=WAIT, what="the condition"):
        """Poll a condition of the fake world (real time: the daemon's own turns are quick) until it holds."""
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.01)
        raise AssertionError(f"timed out waiting for {what}")

    def wait_exit(self, code=None, timeout=WAIT):
        """Wait for the daemon's thread to record its exit, ticking as it goes (a released step may still be running)."""
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.running.exit_code is not None and (code is None or self.running.exit_code == code):
                return self.running.exit_code
            try:
                self.tick()
            except AssertionError:
                time.sleep(0.01)
                continue
            time.sleep(0.01)
        raise AssertionError(f"timed out waiting for the exit {code}, got {self.running.exit_code}")

    def wake(self, reference, why):
        """The task is ready again: an event of the core that serves it."""
        from vataga.dispatch.application.ready import record_event
        if self.core is None:
            self.daemon.wake(reference, why)
        else:
            record_event(self.core.store, why, reference.rpartition("#")[0], reference, {}, self.clock())

    def interrupt_old_chat_flush(self):
        """Simulate the old process ending without settling its in-flight chat."""
        future = (self.core or self.daemon).chatting["alpha#1"]
        self.agent.interrupted_chat_thread = self.agent.chat_thread
        self.wait_until(future.done, what="the old chat flush to stop")
        assert isinstance(future.exception(), RuntimeError)

    def restart(self):
        """Start a new daemon over the same world, state and code checkout (the old one has exited)."""
        self.running.stop()
        self.daemon.pool.shutdown(wait=True)
        if self.daemon.chat_gate is not None:
            self.daemon.chat_gate.close()  # process exit releases the send gate
        if self.core is not None and self.core.chat_gate is not None:
            self.core.chat_gate.close()
        self.daemon = self._daemon()
        self.running = Running(self, self.daemon)
        self.daemon.leave = self.running.leave
        self.daemon.look_at_code()
        self.daemon.record_first()
        self.running.start()
        if self.core is not None:       # the core exits to start again on new code as the daemon does: a new one takes over
            self.kill_core()
            self.start_core()

    def stop(self):
        self.running.stop()
        for event in (*self.blocked.values(), *self.block_worker.values()):  # release every unfinished step
            event.set()
        for found in getattr(self, "cores", ()):
            if getattr(found, "door", None) is not None:
                found.door.close()
            found.pool.shutdown(wait=True)
            if found.store is not None:
                found.store.close()
        self.daemon.pool.shutdown(wait=True)