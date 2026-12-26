"""A hub `alpha` with a pulled repository `app`: its core and its take, renew and done routes over one state, on a clock the test moves."""
import json
from types import SimpleNamespace

from tests.dispatch.unstarted_core import Inline
from vataga import shipped
from vataga.dispatch.adapters import front, serve
from vataga.dispatch.application.ready import record_event
from vataga.engine import settings
from vataga.engine.decisions import Wait
from vataga.engine.fleet import channel, clock, routes, store as fleet_store
from vataga.engine.run import Outcome

PROVIDERS = {"claude": {"kind": "claude", "models": ["sonnet"]}}       # a model for each role of the shipped workflows


class HubWorld:
    def __init__(self, tmp_path, on='["alpha", "beta"]', extra=""):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.machine = tmp_path / "machine.toml"
        self.machine.write_text("")
        (tmp_path / "engine.toml").write_text(
            '[machine]\nname = "alpha"\n[hub]\nport = 8765\n[queue]\nparallel = 1\n'
            '[repositories.app]\nengine = "new"\ntracker = "fake:app"\ncode_host = "github"\nbase = "main"\n'
            f'machines = ["alpha", "beta"]\non = {on}\n' + extra)
        self.state, self.now = tmp_path / "state", 1000.0
        self.loaded = settings.load(None, self.machine, shipped=shipped.DIR)
        self.ttl = self.loaded.value("lease.ttl")
        self.server = SimpleNamespace(state=self.state, loaded=self.loaded, clock=lambda: self.now)
        self.cores = []

    def prefer(self, names):
        """The repository's `prefer`; `app` is the last table of the settings file."""
        with (self.machine.parent / "engine.toml").open("a") as file:
            file.write(f"prefer = {json.dumps(names)}\n")
        self.loaded = self.server.loaded = settings.load(None, self.machine, shipped=shipped.DIR)

    def start_core(self, pool=None):
        core = serve.Core(self.machine, state=self.state, pool=pool or Inline(), clock=lambda: self.now, log=lambda text: None,
                          connect=lambda loaded, repository: SimpleNamespace(loaded=loaded, repository=repository, state=self.state),
                          step=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False),
                          checkout=SimpleNamespace(head=lambda: None),
                          lists_task=lambda engine, ref: True)      # its engines are stubs with no tracker
        core.start()
        self.cores.append(core)
        return core

    def remove_store(self):
        for core in self.cores:
            core.shutdown()
        self.cores.clear()
        for name in ("core.db", "core.db-wal", "core.db-shm"):
            (self.state / "core" / name).unlink(missing_ok=True)

    def ready(self, number):
        with self.opened() as found:
            record_event(found, "hook", "app", f"app#{number}", {}, self.now)

    def opened(self):
        from contextlib import closing
        return closing(front.opened(self.state, self.loaded))

    def leases(self):
        with self.opened() as found:
            return {lease.reference: lease for lease in found.leases()}

    def next_seq(self, number):
        fleet_store.folder(self.state).mkdir(parents=True, exist_ok=True)
        fleet_store.write(fleet_store.folder(self.state), "lease-seq.json", {"next": number})

    def post(self, what, machine="beta", **body):
        handler = routes.HUB_ROUTES[("POST", f"/api/hub/{what}")]
        return handler(self.server, {}, {":machine": machine}, json.dumps(body).encode())

    def take(self, machine="beta", epoch=1, slots=1, repositories=("app",)):
        if machine not in fleet_store.machines(self.state):     # a runner polls before it takes: its row holds what it can run
            self.polled(machine=machine, repositories=repositories)
        return self.post("take", machine, executor={"machine": machine, "epoch": epoch}, slots={"app": slots},
                         capabilities={"repositories": list(repositories)})

    def renew(self, leases, machine="beta", epoch=1):
        return self.post("renew", machine, executor={"machine": machine, "epoch": epoch}, leases=leases)

    def polled(self, slots_free=1, ago=0, repositories=("app",), machine="beta", providers=PROVIDERS):
        """A runner's row as its latest poll left it, `ago` seconds old."""
        fleet_store.save_machine(self.state, fleet_store.Machine(machine, f"synthetic-{machine}", fleet_store.now_text(), fleet_store.now_text(),
                                                                 slots_free=slots_free,
                                                                 capabilities={"repositories": list(repositories), "providers": providers}))
        channel.SEEN[machine] = clock.elapsed() - ago

    def close(self):
        for core in self.cores:
            core.shutdown()
