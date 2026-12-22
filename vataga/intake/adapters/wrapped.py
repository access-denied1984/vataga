"""The engine a step is given: its tracker, its host and its git behind the cache (`docs/adr/0016-a-source-reads-within-its-budget.md` decision 6)."""
import dataclasses
import time
from dataclasses import dataclass
from typing import Callable

from vataga.engine import trackers
from vataga.engine.writes import context
from vataga.intake.adapters.cached import Cached
from vataga.intake.adapters.store import FactStore

GIT = "git"


@dataclass
class Intake:
    store: FactStore
    clock: Callable[[], float] = time.time

    def sources(self, engine) -> dict[str, str]:
        """The source (adapter name) of each port of the engine's repository."""
        return {"tracker": trackers.tracker_name(engine.loaded, engine.repository), "host": trackers.host_name(engine.loaded, engine.repository), "git": GIT}

    def wrap(self, engine):
        """`engine` with the ports of a step: a read before the step's first write is the cache's."""
        found = {}
        for kind, source in self.sources(engine).items():
            found[kind] = Cached(getattr(engine, kind), source, f"{source}:{engine.repository}", wrote=context.sent, kind=kind, store=self.store,
                                 now=self.clock, max_age=engine.loaded.source_value(source, "max_age"),
                                 poll_interval=engine.loaded.source_value(source, "poll_interval"))
        return dataclasses.replace(engine, tracker=found["tracker"], host=found["host"], git=found["git"], intake=None)
