"""Which steps of a plan are done, and which is next (`docs/adr/0013`, decision 3). No I/O here: `holds` says whether the head holds a commit."""
from dataclasses import dataclass
from typing import Callable

from .steps import Plan, Step


@dataclass(frozen=True)
class Progress:
    done: tuple[int, ...]       # the numbers of the steps done, in the plan's order
    next: Step | None           # the first step not done


def progress(plan: Plan, passed: list[tuple[int, str]], holds: Callable[[str], bool]) -> Progress:
    """`passed` is `(step, commit)` of the passed checks of this plan: a step is done when the head still `holds` one of its commits."""
    found = {number for number, commit in passed if holds(commit)}
    done = tuple(step.number for step in plan.steps if step.number in found)
    return Progress(done, next((step for step in plan.steps if step.number not in found), None))
