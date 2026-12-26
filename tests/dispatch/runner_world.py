"""The runner `beta` of a `HubWorld`: its core over a state of its own, which reaches the hub's routes while `reachable`."""
from concurrent.futures import Future
from types import SimpleNamespace

from tests.dispatch.unstarted_core import Inline
from vataga.dispatch.adapters import remote, serve
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome

RUNNING = "running"


class Agent:
    """The runs of the steps: each goes on until it is stopped."""

    def __init__(self):
        self.running, self.stopped = set(), []

    def poll(self, handle):
        return RUNNING if handle in self.running else "done"

    def stop(self, handle, force):
        if handle not in self.running:
            return "gone"
        self.running.discard(handle)
        self.stopped.append(handle)
        return "signalled"


class RunnerWorld:
    def __init__(self, hub, tmp_path, pool=None):
        folder = tmp_path / "beta"
        folder.mkdir(parents=True)
        self.machine = folder / "machine.toml"
        self.machine.write_text("")
        (folder / "engine.toml").write_text('[machine]\nname = "beta"\n[hub]\nurl = "http://127.0.0.1:1"\n[queue]\nparallel = 1\n'
                                            '[repositories.app]\nengine = "new"\n')
        (folder / "fleet.toml").write_text(      # what the hub sends
            '[repositories.app]\ntracker = "fake:app"\ncode_host = "github"\nbase = "main"\nmachines = ["alpha", "beta"]\n')
        self.hub, self.state, self.reachable, self.agent, self.steps = hub, folder / "state", True, Agent(), []
        self.starts_run = False         # whether a step leaves a run that goes on
        self.pool = pool or Inline()
        self.start()

    def start(self):
        """A core of beta on its state; after `close`, the next epoch of it."""
        self.core = serve.Core(self.machine, state=self.state, pool=self.pool, clock=lambda: self.hub.now, log=lambda text: None,
                               connect=self.connect, step=self.step, checkout=SimpleNamespace(head=lambda: None), remote=self.post,
                               lists_task=lambda engine, ref: True)      # its engines are stubs with no tracker
        self.core.start()

    def connect(self, loaded, repository):
        return SimpleNamespace(loaded=loaded, repository=repository, state=self.state, agent=self.agent, command=None)

    def step(self, engine, ref):
        self.steps.append(ref.text())
        if not self.starts_run:
            return Outcome(Wait("idle"), None, "", retry=False)
        handle = f"run-{len(self.steps)}"
        self.journal().append({"started": "work", "handle": handle, "runs": "agent", "source": "engine"})
        self.agent.running.add(handle)
        return Outcome(Wait("running"), None, "", retry=False)

    def journal(self):
        return Journal("app", 1, self.state)

    def post(self, what, body):
        if not self.reachable:
            raise remote.Unreachable("no route")
        return self.hub.post(what, "beta", **body)

    def turn(self, after=0):
        self.hub.now += after
        self.core.tick()

    def holds(self):
        return {lease.reference: lease for lease in self.core.store.leases()}

    def close(self):
        self.core.shutdown()


class Held:
    """A pool whose work is done when the test says so."""

    def __init__(self):
        self.waiting = []

    def submit(self, call, *args):
        done = Future()
        self.waiting.append((done, call, args))
        return done

    def finish(self):
        while self.waiting:
            done, call, args = self.waiting.pop(0)
            done.set_result(call(*args))

    def shutdown(self, wait):
        pass
