"""The agent port: a role runs as an agent in a folder, and its verdict and session are read when it has finished.

The role ends with its result, `{"verdict": "...", "data": {...}}`, which the adapter writes to `outcome.json`. An agent that left no
such outcome, an invalid one, or ended badly has the verdict `failed`, with the reason in `data["reason"]`. An agent whose process is gone
with no exit code, or was killed by a signal and left no outcome, is `lost`: `data` is `{"reason": "process gone" | "daemon gone", "exit"}`.
"""
from collections.abc import Iterable
from typing import Literal, Protocol, TypedDict

from ..agents.protocol import RunSpec

FAILED = "failed"
LOST = "lost"
RUNNING, FINISHED, UNKNOWN = "running", "finished", "unknown"


class AgentError(Exception):
    """An agent adapter cannot do what was asked (`env` it does not support): the role is not started."""


Stopped = Literal["gone", "signalled", "unknown"]


class AgentResult(TypedDict):
    verdict: str
    data: dict
    session: str | None     # the agent's own session id, as its output reports it; none when the output had none
    usage: dict | None      # {"input", "output", "cache_read", "cache_write", "reasoning"} token counts; none when unknown
    failure: dict | None    # {"kind", "scope", "retry_after", "stage", "detail"} when the verdict is failed or lost; none otherwise


class Agent(Protocol):
    def start(self, spec: RunSpec, handle: str | None = None, env: dict[str, str] | None = None, isolate: bool = False) -> str:
        """Starts the run `spec` describes (its role on its model with its effort in its folder, the `tools` it is given: `tools.TOOLS`
        keys; an adapter whose client cannot raises `AgentError("tools not supported")`), `env` added to its environment (an adapter that
        cannot raises `AgentError("env not supported")`); returns the handle. The engine may choose the
        handle (and journal it before it starts): the agent then runs under it, and a handle already used is refused. With
        `isolate` it runs inside the boundary (isolation.py)."""
        ...

    def poll(self, handle: str) -> str:
        """`running` or `finished`; it answers after the engine's own restart too. `unknown` for a handle that was never
        started: the adapter keeps its state before the process begins, so nothing runs under an unknown handle."""
        ...

    def result(self, handle: str, hidden: Iterable[str] = ()) -> AgentResult:
        """The result of a finished agent; the same answer on every call. Every form of each `hidden` value (raw and JSON-escaped; in text
        and dict keys) is masked in `data` before the result is stored (an adapter that cannot raises `AgentError("hidden not supported")`)."""
        ...

    def lost(self, handle: str) -> str | None:
        """Why the run of `handle` is lost (the `reason` of its `lost` result), None when it is not; nothing is written."""
        ...

    def stop(self, handle: str, force: bool = False) -> Stopped:
        """`gone` when no process of the handle is alive; else each one is signalled (SIGTERM, SIGKILL with `force`) and the answer
        is `signalled`; `unknown` when it cannot be told which processes are the handle's (nothing is signalled)."""
        ...
