"""A `Core` that is never started, for the tests of its passes and of its names: its pool runs a pass in the caller's thread."""
from concurrent.futures import Future
from dataclasses import dataclass
from types import SimpleNamespace

from vataga import shipped
from vataga.dispatch.adapters import serve
from vataga.dispatch.adapters.store import Store
from vataga.engine import settings
from vataga.intake.start import open_intake

INTERVAL = 900


class Inline:
    """A pool whose work is done when `submit` returns."""

    def submit(self, call, *args):
        done = Future()
        done.set_result(call(*args))
        return done

    def shutdown(self, wait):
        pass


class Source:
    """A tracker or a code host with empty lists; `calls` takes the name of each list read."""

    def __init__(self, calls):
        self.calls = calls

    def queue(self):
        self.calls.append("queue")
        return []

    def open_prs(self):
        self.calls.append("open_prs")
        return []

    def lists(self):
        return []


@dataclass
class Engine:
    loaded: object
    repository: str
    tracker: Source
    host: Source
    git: object = None
    intake: object = None
    state: object = None


class Found(list):
    marks, tasks = {}, {}


def core_of(tmp_path, extra=""):
    """A core of a pulled alpha, its clock the test's (`core.now`), its store and cache open, and no thread of its own."""
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(
        '[repositories.alpha]\nengine = "new"\ncore = "pull"\ntracker = "fake:alpha"\ncode_host = "github"\nbase = "main"\n'
        + extra + f"[sources.default]\npoll_interval = {INTERVAL}\n")
    now = [1000.0]
    core = serve.Core(machine, state=tmp_path / "state", pool=Inline(), clock=lambda: now[0], log=lambda text: None,
                      checkout=SimpleNamespace(head=lambda: None))
    core.now, core.calls = now, []
    core.store = Store(tmp_path / "core.db", ttl=60, keep=10)
    core.intake = open_intake(tmp_path / "core.db", core.clock, core.log)
    loaded = settings.load("alpha", machine, shipped=shipped.DIR)
    core.cache["alpha"] = Engine(loaded, "alpha", Source(core.calls), Source(core.calls), intake=core.intake)
    return core
