"""Choosing a machine for a task: which machines may run it, which of them do, and which one is picked."""
from dataclasses import dataclass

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


def missing_role(roles_models, models):
    return next((role for role, choices in roles_models.items() if not any(model in models for model in choices)), None)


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
            for role, models in roles_models.items():
                if not any(model in candidate.models for model in models):
                    why = f"no model for role {role}"
                    break
            else:
                if candidate.slots_free <= 0:
                    why = "no free slot"
        if why:
            passed.append(f"{name} {why}")
        else:
            fit.append(candidate)
    if not fit:
        return Hold(f"no machine on for {repository}: " + ", ".join(passed) if passed else f"no machine on for {repository}")
    prefer = listed(loaded, f"repositories.{repository}.prefer") or []
    rank = {name: index for index, name in enumerate(prefer)}
    fit.sort(key=lambda candidate: (rank.get(candidate.name, len(rank)), -candidate.slots_free if candidate.name not in rank else 0))
    name = fit[0].name
    return Here() if name == hub else Elsewhere(name)
