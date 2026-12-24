"""The `choice` scope of a condition: facts about the provider choice of one role (model rules), read from recorded readings only.

No fact here runs a reader or makes a request: `Recorded` answers from `providers.stored_readings` alone. A null result (`used`)
follows the evaluator (`cel.py:_compare`): `<`, `>`, `<=`, `>=` and `== <value>` are false, `!= <value>` is true; `open`, `on_credits`
and `has_reading` are false, never null. A new need adds a fact here, never syntax.
"""
from dataclasses import dataclass
from datetime import timezone
from typing import Callable

from ..plan.domain import SIZES
from . import cel, model_use, outcomes, providers
from .fact_registry import Cost

WINDOWS = ("five_hour", "week")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class TaskFacts:
    """What a choice made for a task knows of it: its repository, its tracker labels, the entries of its journal and the
    size of the step a worker run is given (`plan_steps.size_of_run`; "" for a role given none and for a task that says none)."""
    repository: str
    labels: tuple[str, ...]
    entries: tuple[dict, ...]
    size: str = ""


class Recorded:
    """The recorded readings of one choice; never runs a reader. `stored` is `providers.stored_readings(...)`; None: nothing is recorded."""

    def __init__(self, loaded, now_, stored=None, state=None):
        self.loaded, self.now_, self.stored, self.state = loaded, now_, stored, state

    def windows(self, provider):
        """The recorded reading of a subscription (a window that has reset counts as empty), else None."""
        if self.stored is None or self.loaded.value(f"providers.{provider}.kind") != "subscription":
            return None
        client = self.loaded.value(f"providers.{provider}.client")
        return self.stored(provider, client) if client else None

    def verdict(self, provider):
        """Whether the provider's verdict over its recorded reading is open; False without a record."""
        if self.stored is None:
            return False
        return providers.provider_status(self.loaded, provider, self.now_, stored=self.stored, state=self.state).open


def _used(recorded, provider, window):
    found = recorded.windows(provider)
    if found is None:
        return None
    return found[WINDOWS.index(window)].used_pct


def _running(recorded, provider, root=None):
    if root is None:
        return 0
    if recorded.loaded.value("hub.url") or recorded.loaded.value("hub.port"):
        return model_use.running_fleet(root, provider, recorded.loaded)
    return model_use.running(root, provider)


def _on_credits(recorded, provider):
    found = recorded.windows(provider)
    credits = getattr(found, "credits", None)
    return bool(credits is not None and credits.out_of_plan and credits.has_credits and not credits.spend_control_reached)


def _group_used(pick):
    def read(recorded, group, window):
        values = [value for member in recorded.loaded.value(f"provider_groups.{group}", []) if (value := _used(recorded, member, window)) is not None]
        return pick(values) if values else None
    return read


def _average(values):
    return (2 * sum(values) + len(values)) // (2 * len(values))         # rounded half up


def _producer_runs(recorded, provider, task):
    """The runs of the roles in `report.models.producers` on this task that ran on a model of `provider` (none without a task)."""
    if task is None:
        return []
    producers = recorded.loaded.value("report.models.producers", [])
    return [run for run in outcomes.runs(task.entries, recorded.loaded, "") if run.role in producers and run.model.partition(":")[0] == provider]


def _tries(recorded, provider, task=None):
    return len(_producer_runs(recorded, provider, task))


def _failures(recorded, provider, task=None):
    return sum(1 for run in _producer_runs(recorded, provider, task) if run.judged == "rejected")


@dataclass(frozen=True)
class ChoiceFact:
    name: str
    type: str
    args: tuple                     # kinds: "provider" | "group" | "window" | "int"
    read: Callable                  # (recorded, *args) -> value | None
    cost: Cost = Cost()
    rooted: bool = False            # `read` also takes `root=`: the state root the journals are under
    tasked: bool = False            # `read` also takes `task=`: the `TaskFacts` of the choice, None when it is not for a task


def _fact(name, type, args, read, cost=Cost(), rooted=False, tasked=False):
    return name, ChoiceFact(name, type, args, read, cost, rooted, tasked)


CHOICE_FACTS = dict([
    _fact("role", "string", (), lambda recorded: None),          # answered by `ChoiceEnv`, which knows the role
    _fact("hour", "int", (), lambda recorded: recorded.now_.astimezone(timezone.utc).hour),
    _fact("weekday", "string", (), lambda recorded: WEEKDAYS[recorded.now_.astimezone(timezone.utc).weekday()]),
    _fact("local_hour", "int", (), lambda recorded: recorded.now_.astimezone().hour),       # the machine's zone, as `queue.schedule`
    _fact("local_weekday", "string", (), lambda recorded: WEEKDAYS[recorded.now_.astimezone().weekday()]),
    _fact("has_reading", "bool", ("provider",), lambda recorded, provider: recorded.windows(provider) is not None),
    _fact("used", "int", ("provider", "window"), _used),
    _fact("used_min", "int", ("group", "window"), _group_used(min)),
    _fact("used_avg", "int", ("group", "window"), _group_used(_average)),
    _fact("used_max", "int", ("group", "window"), _group_used(max)),
    _fact("open", "bool", ("provider",), lambda recorded, provider: recorded.verdict(provider)),
    _fact("on_credits", "bool", ("provider",), _on_credits),
    _fact("credits_allowed", "bool", ("provider",),
          lambda recorded, provider: recorded.loaded.value(f"providers.{provider}.credits") == "allow"),
    _fact("started", "int", ("provider", "int"), lambda recorded, provider, hours, root=None: model_use.started(root, provider, hours, recorded.now_)
          if root is not None else 0, Cost(rate="per_decision"), rooted=True),
    _fact("running", "int", ("provider",), _running, Cost(rate="per_decision"), rooted=True),
    _fact("has_task", "bool", (), lambda recorded, task=None: task is not None, tasked=True),
    _fact("repository", "string", (), lambda recorded, task=None: task.repository if task is not None else None, tasked=True),
    _fact("labels", "list<string>", (), lambda recorded, task=None: list(task.labels) if task is not None else [], tasked=True),
    _fact("size", "string", (), lambda recorded, task=None: task.size if task is not None else "", tasked=True),
    _fact("tries", "int", ("provider",), _tries, Cost(rate="per_decision"), tasked=True),
    _fact("failures", "int", ("provider",), _failures, Cost(rate="per_decision"), tasked=True),
])


class ChoiceScope:
    """`cel.check` scope: the names and calls of a choice, arguments checked against the loaded settings."""

    def __init__(self, loaded):
        self.loaded = loaded

    def name(self, parts):
        if len(parts) != 1:
            return None
        found = CHOICE_FACTS.get(parts[0])
        if found is None or found.args:
            return None
        enum = WEEKDAYS if found.name in ("weekday", "local_weekday") else self.loaded.names("repositories") if found.name == "repository" \
            else (*SIZES, "") if found.name == "size" else ()
        return cel.Sig(found.type, enum=tuple(enum))

    def call(self, name, args):
        found = CHOICE_FACTS.get(name)
        if found is None or not found.args:
            return None
        if len(args) != len(found.args):
            raise cel.CelError(f"{name} takes {len(found.args)} argument(s), got {len(args)}", getattr(args[0], "at", 0) if args else 0)
        for kind, arg in zip(found.args, args):
            self._argument(name, kind, arg)
        return cel.Sig(found.type)

    def _argument(self, name, kind, arg):
        value = arg.value if isinstance(arg, cel.Lit) else None
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise cel.CelError(f"{name}: an int literal >= 0 is expected", arg.at)
            return
        if not isinstance(value, str):
            raise cel.CelError(f"{name}: a string literal is expected for the {kind}", arg.at)
        if kind == "window":
            known = WINDOWS
        else:
            known = self.loaded.provider_names() if kind == "provider" else self.loaded.names("provider_groups")
        if value not in known:
            raise cel.CelError(f"{name}: {value!r} is not a {kind} (known: {', '.join(known)})", arg.at)


class ChoiceEnv:
    """`cel.evaluate` env of one choice for `role` at `now_`, over `recorded`."""

    def __init__(self, recorded, role, now_, state_root=None, task=None):
        self.recorded, self.role, self.now_, self.state_root, self.task = recorded, role, now_, state_root, task

    def _extra(self, found):
        return {**({"root": self.state_root} if found.rooted else {}), **({"task": self.task} if found.tasked else {})}

    def name(self, parts):
        if parts == ("role",):
            return self.role
        found = CHOICE_FACTS[parts[0]]
        return found.read(self.recorded, **self._extra(found))

    def call(self, name, args):
        found = CHOICE_FACTS[name]
        return found.read(self.recorded, *args, **self._extra(found))
