"""Choosing a machine for a task: which machines may run it, which of them do, and which one is picked."""
from dataclasses import dataclass

from .. import settings
from ..refs import Ref
from .ports import Elsewhere, Here, Hold, Placement


@dataclass(frozen=True)
class Candidate:
    name: str
    online: bool
    repositories: frozenset[str]
    slots_free: int
    models: frozenset[str]          # "provider:model" usable now on that machine (built by the caller)


def listed(loaded, path) -> list[str] | None:
    value = loaded.value(path)
    return None if value is None else list(value)


def may(loaded, hub: str, repository: str, workflow: str | None = None) -> list[str]:
    """The machines `machines` of the repository and of its workflow (when given) permit; unset: the hub machine only."""
    names = listed(loaded, f"repositories.{repository}.machines")
    names = [hub] if names is None else names
    narrow = None if workflow is None else listed(loaded, f"repositories.{repository}.workflows.{workflow}.machines")
    if narrow is not None:
        names = [name for name in names if name in narrow]
    return list(dict.fromkeys(names))


def switched_on(loaded, hub: str, repository: str, permitted: list[str]) -> list[str]:
    on = listed(loaded, f"repositories.{repository}.on")
    if on is None:
        return [hub] if hub in permitted else []
    return [name for name in permitted if name in on]


def allowed(loaded, hub: str, repository: str, workflow: str) -> list[str]:
    permitted = may(loaded, hub, repository, workflow)
    return switched_on(loaded, hub, repository, permitted)


def permitted_for(loaded, hub: str, ref: Ref, roles: list[str] | dict, candidates: list[Candidate] | None = None) -> list[str]:
    """The machines of the task's set: `may`, narrowed by the workflow (in `may`) and by the `machines` of each role it runs."""
    permitted = may(loaded, hub, ref.repository, ref.workflow)
    for role in roles:
        narrow = listed(loaded, f"roles.{role}.machines")
        if narrow is not None:
            permitted = [name for name in permitted if name in narrow]
    if candidates is not None:
        offered = {candidate.name: candidate.models for candidate in candidates}
        permitted = [name for name in permitted if name in offered and missing_role(roles, offered[name]) is None]
    return permitted


class EveryStep(list):
    """The models of a role whose run may be given one of several steps: `each` holds the list of every such run and a machine
    must offer a model of each. As a list it is all of them, first run first (what the hub offers and what `rank_models` reads)."""

    def __init__(self, each):
        super().__init__(dict.fromkeys(model for models in each for model in models))
        self.each = each


def missing_role(roles_models, models):
    return next((role for role, choices in roles_models.items()
                 if not all(any(model in models for model in one) for one in getattr(choices, "each", (choices,)))), None)


@dataclass(frozen=True)
class Context:
    """What a rank key may read besides the candidate: the settings, the repository and the models of each role."""
    loaded: object
    repository: str
    roles_models: dict[str, list[str]]


def rank_models(candidate: Candidate, ctx: Context) -> tuple:
    """For each role in workflow node order, the index in the role's list of the first model the candidate offers."""
    return tuple(next((index for index, model in enumerate(models) if model in candidate.models), len(models))
                 for models in ctx.roles_models.values())


def rank_prefer(candidate: Candidate, ctx: Context) -> tuple:
    prefer = listed(ctx.loaded, f"repositories.{ctx.repository}.prefer") or []
    return (prefer.index(candidate.name) if candidate.name in prefer else len(prefer),)


def rank_slots(candidate: Candidate, ctx: Context) -> tuple:
    """More free slots first."""
    return (-candidate.slots_free,)


RANKS = {"models": rank_models, "prefer": rank_prefer, "slots": rank_slots}
assert tuple(RANKS) == settings.PLACEMENT_RANKS


def choose(loaded, hub: str, ref: Ref, roles_models: dict[str, list[str]], candidates: list[Candidate]) -> Placement:
    repository = ref.repository
    permitted = permitted_for(loaded, hub, ref, roles_models)
    on = switched_on(loaded, hub, repository, permitted)
    known = {candidate.name: candidate for candidate in candidates}
    passed = []
    fit = []
    for name in permitted:
        candidate = known.get(name)
        why = None
        if candidate is None or not candidate.online:
            why = "offline"
        elif name not in on:
            why = "off"
        elif repository not in candidate.repositories:
            why = "no clone"
        else:
            role = missing_role(roles_models, candidate.models)
            if role is not None:
                why = f"no model for role {role}"
            elif candidate.slots_free <= 0:
                why = "no free slot"
        if why:
            passed.append(f"{name} {why}")
        else:
            fit.append(candidate)
    if not fit:
        return Hold(f"no machine on for {repository}: " + ", ".join(passed) if passed else f"no machine on for {repository}")
    ctx = Context(loaded, repository, roles_models)
    keys = [RANKS[key] for key in loaded.value("placement.rank")]
    fit.sort(key=lambda candidate: tuple(part for key in keys for part in key(candidate, ctx)))
    name = fit[0].name
    return Here() if name == hub else Elsewhere(name)
