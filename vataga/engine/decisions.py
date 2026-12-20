"""What `decide` returns: run a step, wait, ask the owner, or end."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Step:
    name: str
    token: str = ""
    via: str = ""             # the interrupt an excursion runs for
    answers: str = field(default="", compare=False)     # the node whose question the answering role is run for
    uncounted: bool = False   # the visit does not count toward the node's limit (the edge to it has `counts = false`)


@dataclass(frozen=True)
class Wait:
    step: str
    token: str = ""


@dataclass(frozen=True)
class Ask:
    step: str                 # the question: a step, or "<role>: round limit"
    options: dict             # option -> step to go to (empty: the owner answers in the step's own entry)
    token: str = ""
    reason: str = field(default="", compare=False)      # why the answering role left the question to the owner


@dataclass(frozen=True)
class End:
    reason: str


Decision = Step | Wait | Ask | End
