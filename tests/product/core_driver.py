"""The core as a step definition drives it: a real `Core` over the scene's machine file and fakes, turned by the test.

`poll` is one discovery pass of every repository, `tick` a turn of the core and one more that harvests what it started. Everything else a
step asks of it (the views, the answers, the notifications) is the core's front: the object the core's door is, never ticked.
"""
import os
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from vataga.dispatch.adapters.door import Door, wire
from vataga.dispatch.adapters.serve import Core
from vataga.dispatch.application import ready as events
from vataga.dispatch.application.ready import record_event
from vataga.engine import daemon, run, settings

#: the drivers of the scenario, closed when it ends (`conftest.scene`): a hub's core sets a process-wide source of generations
OPEN = []


class Inline:
    """A pool that runs what it is given at once, on the caller's thread."""

    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)
        return future

    def shutdown(self, wait=True):
        pass


class QuietDoor(Door):
    """The core's door without its API server, its watcher thread and its fleet: what a turn does for the owner and for the code."""

    def __init__(self, core):
        self.core, self.server, self.refused, self.next_look = core, None, None, 0.0
        front = self.front = daemon.Daemon(core.machine_file, state=core.state, connect=core.connect, load=core.load, clock=core.clock,
                                           log=core.log, pool=core.pool, checkout=core.checkout)
        front.awaited, front.started_at = core.flights, core.started_at
        wire(front, core)

    def listen(self):
        pass

    def close(self):
        self.front.drop_notifier()


def pull(folder, *repositories):
    """Say `core = "pull"` of the repositories in the `engine.toml` of `folder`."""
    file = Path(folder) / "engine.toml"
    text = file.read_text()
    for repository in repositories:
        head = f"[repositories.{repository}]\n"
        if f'{head}core = "pull"\n' in text:
            continue
        text = text.replace(head, head + 'core = "pull"\n') if head in text else text + f'{head}core = "pull"\n'
    stamp = os.stat(file).st_mtime_ns + 10 ** 9      # a rewrite within one clock tick still shows
    file.write_text(text)
    os.utime(file, ns=(stamp, stamp))


def _pulled(connect):
    """`connect` whose engines' settings say the repository is handed over and pulled, as settings read from the scene's file do: a fake engine may hold the
    shipped ones, by which an answer or a restart would tell the core nothing."""
    def connected(loaded, repository):
        engine = connect(loaded, repository)
        for key, value in (("engine", "new"), ("core", "pull")):
            path = f"repositories.{repository}.{key}"
            engine.loaded.values[path] = (value, settings.MACHINE)
            engine.loaded.segments[path] = ("repositories", repository, key)
        return engine
    return connected


class CoreDriver:
    #: what a step sets that the core's front reads
    FRONT = ("notifier", "tapped", "inbox_changed", "stats", "event_log")
    #: the code the core runs and its front updates
    CODE = ("checkout", "started_at")

    def __init__(self, machine_file, *, state, connect, log=lambda text: None, step=run.step, clock=None, now=None, pool=None, turns=2, cached=False, checkout=None, remote=None, machine_check=None):
        self.__dict__["_time"] = clock
        connect = _pulled(connect)
        core = Core(machine_file, state=state, connect=connect, step=step, pool=pool or Inline(), log=log, clock=self._now,
                    load=self._load, checkout=checkout, door=QuietDoor if checkout else None, remote=remote, machine_check=machine_check)
        front = None if checkout else daemon.Daemon(machine_file, state=state, connect=connect, clock=self._now, log=log, pool=core.pool,
                                                    load=self._load)
        if front is not None:
            wire(front, core)      # as the core's door does
        self.__dict__.update(core=core, front=front, turns=turns)
        core.start()
        if checkout:        # the checkout the core runs is moved by its door, so the front is the door's
            core.door = QuietDoor(core)
            self.__dict__["front"] = front = core.door.front
        # a step definition changes the world and asks at once: the sources are read directly, by engines connected anew
        if not cached:      # `cached`: the case is about what the core's cache of the sources tells it
            core.intake, core.cache = None, {}
        if now:
            front.now = core.local_time = now
        OPEN.append(self)

    def _load(self, *args, **kwargs):
        return settings.load(*args, **{"shipped": daemon.shipped.DIR, "others_stop": True, **kwargs})

    def _now(self):
        import time
        return self._time() if self._time else time.time()

    @property
    def exit_code(self):
        """What the core exits with, or what its door has asked it to exit with."""
        return self.core.exit_code or self.front.exit_code

    def __getattr__(self, name):
        return getattr(self.front, name)

    def __setattr__(self, name, value):
        if name == "log":
            self.core.log = self.front.log = value
        elif name == "close_refusal":
            self.front.close_refusal = value
        elif name == "clock":
            self.__dict__["_time"] = value
        elif name == "now":
            self.front.now = self.core.local_time = value
        elif name in self.CODE:
            setattr(self.core, name, value)
            setattr(self.front, name, value)
        elif name in self.FRONT:
            setattr(self.front, name, value)
        else:
            raise AttributeError(f"a step sets {name}, which the core's driver does not know")

    # -- the turns

    def reload(self, force=False):
        self.front.reload(force)
        self.core.next_look, self.core.seen = 0.0, None
        self.core.look_at_settings(self._now())

    def poll(self):
        """One discovery pass of every repository, whenever the last one was."""
        self.front.inbox_changed = True
        self.core.next_pass.clear()
        self.core.run_passes(self._now())
        self.core.run_passes(self._now())

    def tick(self):
        self.core.next_holds = self.core.next_rules_waits = 0.0        # a turn of a test looks at them, whenever the last one did
        if self.turns == 1:
            self.core.next_watch = self.core.next_look = 0.0      # the loop looked at the agents and the settings at every tick
            self.core.look_at_settings(self._now())
            self.core.run_passes(self._now())      # what is due is read before the turn takes what it found, as the loop's poll was
        if self.core.door is None:          # the front reads the settings as the core's door does at each turn
            self.front.reload()
        for _ in range(self.turns):
            self.core.tick()
        if self.core.door is None:          # a door of its own does these in the core's turn
            self.front.connect_notifier()       # as the core's door does at each turn
            self.front.inbox_changed = True      # its watcher of the journals says so
            self.front.notify_owner()

    def step_once(self, reference):
        """The task is ready: the core takes it, runs one step and applies its outcome, which is returned."""
        now = self._now()
        record_event(self.core.store, "retry", reference.rpartition("#")[0], reference, {}, now)
        self.core.dispatch(now)
        outcome = self.core.flights[reference].future.result()
        self.core.harvest(now)
        return outcome

    # -- what a step asks of the core

    def add(self, ref, reason="added"):
        """The core knows the task, as after a pass that found it."""
        events.found(self.core.store, ref.repository, [(ref.text(), ref.workflow, True)], self._now())

    def watch_holds(self):
        """The problems of the held providers, whenever the last look was."""
        self.core.next_holds = 0.0
        self.core.watch_holds(self._now())

    def show_problems(self):
        """As the core's turn does them: on a hub the reports of the runners are taken through the door's front."""
        door, self.core.door = self.core.door, self.core.door or SimpleNamespace(front=self.front)
        try:
            self.core.show_problems(self._now())
        finally:
            self.core.door = door

    @property
    def busy(self):
        return {reference: flight.future for reference, flight in self.core.flights.items()}

    @property
    def flying(self):
        return self.core.flying

    def held_slots(self, repository=None):
        return self.core.held_slots(repository)

    def slots_in_use(self, repository):
        return self.core.held_slots(repository)

    def free_slots(self):
        return self.core.value("queue.parallel") - self.core.held_slots()

    def free_for(self, repository):
        return self.core.free_for(repository)

    def may_start(self, repository):
        return self.core.may_start(repository)

    def close(self):
        self.core.shutdown()


def over_machine(machine, turns=2, cached=False, **options):
    """The core over a `tests.engine.test_daemon.Machine`: its settings, its fakes and its clock; `turns` of the core each `tick`."""
    from tests.engine.test_daemon import REPOSITORY
    pull(machine.root, REPOSITORY)
    machine.agent.home = lambda handle: machine.root / "runs" / handle      # the core marks a run's folder; this fake keeps none
    return CoreDriver(machine.machine, state=machine.state, connect=machine.connect, step=machine.step, clock=lambda: machine.time,
                      now=lambda: machine.clock_now, turns=turns, cached=cached, **options)


def close_all():
    while OPEN:
        OPEN.pop().close()
