"""One account of a source as the core sees it: its budget, its busy time, and the meter its transport calls before each request
(`docs/adr/0016-a-source-reads-within-its-budget.md` decisions 3 and 7)."""
import time
from typing import Callable

from vataga.engine.writes import context
from vataga.intake.application.budget import make_busy, note_reserve, room, spend
from vataga.intake.domain.budget import Budget, busy_text, source_of


class Account:
    """`store` keeps what is spent from `name`, whether it is busy and what GitHub says is left. `budget()` and `rate_reserve()` are read at each
    request: the settings may change. `metered`: the port's own transport calls this account as its meter, so `Cached` does not spend per call."""

    def __init__(self, store, name: str, *, budget: Callable[[], Budget | None] = lambda: None, rate_reserve: Callable[[], int] = lambda: 0,
                 clock: Callable[[], float] = time.time, metered: bool = True, log: Callable[[str], None] = lambda text: None):
        self.store, self.name, self.budget, self.rate_reserve, self.clock, self.metered = store, name, budget, rate_reserve, clock, metered
        self.log = log
        self.source = source_of(name)

    def busy_until(self) -> float:
        """When the source takes requests again if it refused this account and that time has not come, else 0."""
        found = self.store.busy(self.name)
        return found.until if found is not None and found.until > self.clock() else 0.0

    def room(self, kind: str) -> float:
        """0 when a request of `kind` may go now, else the time it may (nothing is spent)."""
        return room(self.store, self.name, self.budget(), kind, self.clock(), self.rate_reserve())

    def spend(self, kind: str) -> None:
        """One request of `kind` spent now, or `RateLimited` with nothing spent."""
        spend(self.store, self.name, self.budget(), kind, self.clock(), self.rate_reserve())

    def refused(self, until: float) -> None:
        """The source refused for the rate: the account is busy until `until`."""
        make_busy(self.store, self.name, until, self.clock())
        self.log(f"intake: {self.name}: {busy_text(self.source, until)}")

    def __call__(self, method: str, reads: bool) -> None:
        """The meter: a request is about to be sent. A request inside a gated call is a write's, whatever its method; one that changes something
        is counted now, so that the gate knows whether a refusal left part of the write done: an answer that never comes may still have written."""
        self.spend("write" if context.writing() else "read")
        if not reads and method != "GET":
            context.count_change()

    def unchanged(self, method: str, reads: bool) -> None:
        """The source's answer proves that the request the meter let through wrote nothing (a 4xx, a refusal for the rate): it is taken back."""
        if not reads and method != "GET":
            context.uncount_change()

    def seen(self, status: int, headers: dict) -> None:
        """The source answered: GitHub's count of what is left is kept, and a busy that has run out is over."""
        try:
            remaining, reset = int(headers["x-ratelimit-remaining"]), float(headers["x-ratelimit-reset"])
        except (KeyError, ValueError):
            pass
        else:
            note_reserve(self.store, self.name, remaining, reset, self.clock())
        found = self.store.busy(self.name)
        if 200 <= status < 400 and found is not None and found.until <= self.clock():
            self.store.clear_busy(self.name)
