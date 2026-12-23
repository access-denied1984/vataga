"""The engine a step is given: its tracker, its host and its git behind the cache (`docs/adr/0016-a-source-reads-within-its-budget.md` decision 6)."""
import dataclasses
import time
from dataclasses import dataclass
from typing import Callable

from vataga.engine import trackers
from vataga.engine.writes import context
from vataga.engine.adapters.git import FETCHED
from vataga.intake.adapters.cached import Cached, answered_by
from vataga.intake.application.passes import apply_read, marked, plan_pass
from vataga.intake.domain.cache import Key
from vataga.intake.adapters.store import FactStore

GIT = "git"


@dataclass
class Intake:
    store: FactStore
    clock: Callable[[], float] = time.time
    log: Callable[[str], None] = lambda text: None
    failed: dict = dataclasses.field(default_factory=dict)      # Key -> when its read last failed: it is not read again before the poll interval

    def sources(self, engine) -> dict[str, str]:
        """The source (adapter name) of each port of the engine's repository."""
        return {"tracker": trackers.tracker_name(engine.loaded, engine.repository), "host": trackers.host_name(engine.loaded, engine.repository), "git": GIT}

    def wrap(self, engine, ref=None):
        """`engine` with the ports of a step of `ref`: a read before the step's first write is the cache's, and the step is its reader."""
        found = {}
        for kind, source in self.sources(engine).items():
            found[kind] = Cached(getattr(engine, kind), source, f"{source}:{engine.repository}", wrote=context.sent, kind=kind, store=self.store,
                                 now=self.clock, max_age=engine.loaded.source_value(source, "max_age"),
                                 poll_interval=engine.loaded.source_value(source, "poll_interval"),
                                 reference=ref.text() if ref is not None else None)
        return dataclasses.replace(engine, tracker=found["tracker"], host=found["host"], git=found["git"], intake=None)

    # ---- the passes

    def through(self, engine, readied: list) -> dict[str, Cached]:
        """The tracker and the host of `engine` as a pass reads them: the cache, and the source for what it lacks, once."""
        found = {}
        for kind, source in self.sources(engine).items():
            if kind == "git":
                continue
            found[kind] = Cached(getattr(engine, kind), source, f"{source}:{engine.repository}", wrote=lambda: False, kind=kind, store=self.store,
                                 now=self.clock, max_age=engine.loaded.source_value(source, "max_age"),
                                 poll_interval=engine.loaded.source_value(source, "poll_interval"), through=True, readied=readied)
        return found

    def source_pass(self, engine, discover):
        """A pass of the tracker and the code host of `engine`'s repository (ADR 0016 decision 4): its lists are read whole, each filling the single
        reads it answers; `discover(engine)` then reads what the workflows start from through the cache, each thing once; then every stale entry a
        task waits for is read once. `(what discover found, [(reference, "changed" | "read")])`."""
        readied: list = []
        through, started = self.through(engine, readied), self.clock()
        for kind, method, args in [*self.plugin_lists(engine), *lists_of(engine)]:
            entry = self.store.entry(Key(kind, method, tuple(args)))
            if entry is None or max(entry.read_at, entry.listed_at or 0.0) < started:        # what a list read of this pass answered is read once
                through[kind].read_list(method, args)
        found = discover(dataclasses.replace(engine, tracker=through["tracker"], host=through["host"], intake=None))
        return found, merge(readied + self.read_wanted(engine))

    def lists_marked(self, engine) -> bool:
        """Whether an event marked a list of the repository's pass stale (a new task, a new pull request)."""
        return marked(self.store, [Key(kind, method, tuple(args)) for kind, method, args in [*self.plugin_lists(engine), *lists_of(engine)]])

    def plugin_lists(self, engine) -> list[tuple[str, str, tuple]]:
        found = []
        for kind in ("tracker", "host"):
            lists = getattr(getattr(engine, kind), "lists", None)
            found += [(kind, method, args) for method, args in (lists() if lists is not None else ())]
        return found

    def read_wanted(self, engine) -> list[tuple[str, str]]:
        """Each stale entry a task of the repository waits for, read once."""
        sources = self.sources(engine)
        readied, now = [], self.clock()
        mine = lambda key, reference: key.port in ("tracker", "host") and reference.partition("#")[0] in (engine.repository, "")
        for kind in ("tracker", "host"):
            source, port = sources[kind], getattr(engine, kind)
            keys = plan_pass(self.store, source, [], now, max_age=engine.loaded.source_value(source, "max_age"),
                             poll_interval=engine.loaded.source_value(source, "poll_interval"),
                             belongs=lambda key, reference, kind=kind: key.port == kind and mine(key, reference))
            poll = engine.loaded.source_value(source, "poll_interval")
            for key in keys:
                if now < self.failed.get(key, -poll) + poll:
                    continue
                try:
                    value = getattr(port, key.method)(*key.args)
                except Exception as error:      # one failing read does not hold back the others, nor is it tried again at every tick
                    self.failed[key] = now
                    self.log(f"intake: {key.text()}: the read failed: {error}")
                    continue
                self.failed.pop(key, None)
                readied += apply_read(self.store, source, key, value, None, self.clock(), answered_by(port, key, value))
        return readied

    def read_waited(self, engine) -> list[tuple[str, str]]:
        """A pass of only the keys a task of the repository waits for: the stale facts of its tracker and host, and the git remote when a step wants a ref."""
        readied = self.read_wanted(engine)
        if any(key.port == "git" and reference.partition("#")[0] in (engine.repository, "") for key, reference in self.store.wanted()):
            readied += self.git_pass(engine)
        return merge(readied)

    def git_pass(self, engine) -> list[tuple[str, str]]:
        """The git remote's pass: one fetch of its branches and one of the refs a step wants, each into `refs/vataga/fetched/<ref>`."""
        now = self.clock()
        wanted = [(key, reference) for key, reference in self.store.wanted() if key.port == "git" and reference.partition("#")[0] in (engine.repository, "")]
        refs = list(dict.fromkeys(key.args[0] for key, _ in wanted if key.args))
        fetches = [(Key("git", "fetch", ()), ())]
        if refs:
            fetches.append((Key("git", "fetch", tuple(refs)), tuple(f"+{ref}:{FETCHED}/{ref}" for ref in refs)))
        readied = []
        poll = engine.loaded.source_value(GIT, "poll_interval")
        for key, specs in fetches:
            if now < self.failed.get(key, -poll) + poll:      # a failed fetch waits the poll interval, as a failed read does
                continue
            try:
                engine.git.fetch(*specs)
            except Exception as error:      # a failed fetch does not take the other one, nor the items the pass found, with it
                self.failed[key] = now
                self.log(f"intake: git {key.text()}: the fetch failed: {error}")
                continue
            self.failed.pop(key, None)
            for done in ([key] if not specs else [Key("git", "fetch", (ref,)) for ref in refs]):
                readied += apply_read(self.store, GIT, done, True, None, now, {})
        return readied


def merge(readied: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """One entry per task: `changed` wins over `read`."""
    found: dict[str, str] = {}
    for reference, kind in readied:
        if found.get(reference) != "changed":
            found[reference] = kind
    return sorted(found.items())


QUEUE_SOURCES = ("tracker queue", "epics")
PR_SOURCES = ("our PRs", "PRs to review")


def lists_of(engine) -> list[tuple[str, str, tuple]]:
    """`(kind, method, args)` of the lists a pass of the repository reads whole: those its workflows start from (`works_on.SOURCES`)."""
    from vataga.engine import refs
    found = []
    for workflow in refs.enabled(engine.loaded, engine.repository):
        starts = engine.loaded.workflow_value(engine.repository, workflow, "starts_from")
        for kind, method, names in (("tracker", "queue", QUEUE_SOURCES), ("host", "open_prs", PR_SOURCES)):
            if starts in names and (kind, method, ()) not in found:
                found.append((kind, method, ()))
    return found
