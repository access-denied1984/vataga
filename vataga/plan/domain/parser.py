"""The port of a task parser: what reads a filed task. The engine and the filing contract know a task only by what it returns."""
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from .steps import Plan

TYPES = ("int", "string", "bool", "list<string>")       # what a field may be, in the words of the condition language


@dataclass(frozen=True)
class Filed:
    """A task as its parser read it."""
    plan: Plan | None                   # None: it has none, or one that cannot be read
    fields: Mapping[str, object]        # one value for each of the parser's `fields`, also when there is no plan
    problems: tuple[str, ...] = ()      # why a plan that is there cannot be read; () when there is none or it was read


class TaskParser(Protocol):
    """Named by `task_filing.parser`: one the engine ships, or one a package registers under the entry-point group `vataga.plan.parsers`."""

    fields: Mapping[str, str]           # {name: one of TYPES}: what a rule of the filing contract may read, beside `labels`

    def read(self, body: str, labels: tuple[str, ...], size_labels: Mapping[str, str]) -> Filed:
        """No I/O and no error: what cannot be read is said in `problems`."""

    def without_plan(self, body: str) -> str:
        """The body a run is told when it is given one step."""
