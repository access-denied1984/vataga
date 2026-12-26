"""What the legacy code calls of the context `plan`; the rules are in `..domain`. Whoever calls hands over the task parser."""
from ..domain import SIZES, Filed, Plan, Progress, Step, TaskParser, progress, size_of

__all__ = ["SIZES", "Filed", "Plan", "Progress", "Step", "TaskParser", "contract_names", "progress", "read", "size_of",
           "without_plan"]


def read(parser: TaskParser, body: str | None, labels=(), size_labels=None) -> Filed:
    """The task as `parser` reads it."""
    return parser.read(body or "", tuple(labels), size_labels or {})


def contract_names(parser: TaskParser) -> dict[str, str]:
    """What a rule of the filing contract may read, as `{name: type}`: the fields of `parser` and the task's labels."""
    return {**parser.fields, "labels": "list<string>"}


def without_plan(parser: TaskParser, body: str | None) -> str:
    """The body a run is told when it is given one step."""
    return parser.without_plan(body or "")
