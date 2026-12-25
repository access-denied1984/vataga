"""A told stop of the core ends within `daemon.stop_wait`, whatever still runs (#1496). The clock is the test's: no test waits a time out."""
import itertools
import threading
from types import SimpleNamespace

from vataga.dispatch.adapters import serve


class Stopping:
    """What `serve_until_stopped` asks of a core. `busy`: how many times the pool's work is found unfinished; `turn`: a turn that hangs."""

    def __init__(self, busy=0, stop_wait=60, turn=None, clock=lambda: 0.0, exit_code=None):
        self.busy, self.stop_wait, self.turn, self.clock, self.exit_code = busy, stop_wait, turn, clock, exit_code
        self.done = []

    async def serve(self, stop):
        stop.set()                  # the stop is told while the core serves
        if self.turn is not None:
            self.turn.wait()

    def value(self, key):
        assert key == "daemon.stop_wait"
        return self.stop_wait

    def unfinished(self):
        if not self.busy:
            return []
        self.busy -= 1
        return ["a step"]

    def shutdown(self):
        self.done.append("shutdown")

    def log(self, text):
        pass


def stopped(core, monkeypatch, leave=None):
    """Serve `core` to its end: the codes it left with (none when it returned by itself)."""
    exits = []
    monkeypatch.setattr(serve.bridge, "stop_all", lambda: core.done.append("adapters"))

    def left(code):
        exits.append(code)
        if leave is not None:
            leave()

    serve.serve_until_stopped(core, threading.Event(), left)
    return exits


def test_a_stop_with_nothing_in_flight_returns(monkeypatch):
    core = Stopping()
    assert stopped(core, monkeypatch) == [] and core.done == ["shutdown", "adapters"]


def test_a_step_that_ends_in_time_is_waited_for(monkeypatch):
    core = Stopping(busy=3)
    assert stopped(core, monkeypatch) == [] and core.busy == 0 and core.done == ["shutdown", "adapters"]


def test_a_step_that_hangs_is_cut_off_once_the_time_is_over(monkeypatch):
    core = Stopping(busy=10**9, stop_wait=0)
    assert stopped(core, monkeypatch) == [0] and core.done == ["shutdown", "adapters"]


def test_a_turn_that_hangs_is_cut_off_too(monkeypatch):
    hangs, seconds = threading.Event(), itertools.count(0, 10)
    core = Stopping(stop_wait=0, turn=hangs, clock=lambda: float(next(seconds)))
    assert stopped(core, monkeypatch, leave=hangs.set) == [0]


def test_an_exit_for_an_update_waits_for_no_step(monkeypatch):
    core = Stopping(busy=10**9, exit_code=75)
    assert stopped(core, monkeypatch) == [] and core.busy == 10**9


def test_the_work_of_every_kind_on_the_pool_is_unfinished_until_done():
    def future(done):
        return SimpleNamespace(done=lambda: done)

    running = [future(False) for _ in range(5)]
    core = SimpleNamespace(flights={"a#1": SimpleNamespace(future=running[0]), "a#2": SimpleNamespace(future=future(True))},
                           passing={"a": running[1]}, reading={"a": running[2]}, jobs={"sweep": running[3], "other": future(True)},
                           chatting={"a#3": running[4]})
    assert serve.Core.unfinished(core) == running
