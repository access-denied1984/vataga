"""The write gate (C9-C11, T10): every outside write of the engine is admitted by a writer before it is made.

`protect(engine, writer)` wraps the engine's tracker, code host and git. A method of `scopes.WRITES` becomes an operation: named after
the write context (`context.py`), its scopes read from the inner ports, its marker appended to the text it posts; then the writer
answers. Granted: the call is made and settled. Done: the recorded result is returned without a call. Held, Refused: `WriteHeld`,
`WriteRefused`, nothing is called. A call that fails is settled `failed` only when nothing can have been written; else it stays open.
"""
import dataclasses
import inspect
import re
from functools import partial
from typing import Protocol

from ...adapters.github.git_tools import git as run_git
from .. import guard, ports
from ...intake.domain.budget import RateLimited
from . import context, ledger, legacy, scopes

PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
NOTHING_WRITTEN = (ports.StaleHead, guard.Forbidden, ValueError)      # beside any exception whose `write` is "none"


class WriteHeld(Exception):
    """The write waits for an open operation; nothing was called."""

    def __init__(self, reason, blocking=()):
        super().__init__(reason)
        self.reason, self.blocking = reason, tuple(blocking)


class WriteRefused(Exception):
    """The write is not admitted; nothing was called."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Writer(Protocol):
    def admit(self, op: scopes.Op, reference: str | None) -> ledger.Granted | ledger.Done | ledger.Held | ledger.Refused: ...
    def settle(self, repository: str, id: str, outcome: str, result: object) -> None: ...
    def fence(self, repository: str, reference: str, generation: tuple[int, str, int]) -> None: ...


class LocalWriter:
    """The writer of this machine: the write ledger under `state`."""

    def __init__(self, state):
        self.state = state

    def admit(self, op, reference):
        return ledger.admit(self.state, op, reference)

    def settle(self, repository, id, outcome, result):
        ledger.settle(self.state, repository, id, outcome, result)

    def fence(self, repository, reference, generation):
        """T2: a move takes effect for writes when the writer records the new generation; the old one is fenced here."""
        ledger.fence(self.state, repository, reference, generation)


class _Resolve:
    """`scopes.Resolve` over the reads of the inner ports."""

    def __init__(self, engine):
        self.tracker, self.host, self.git = engine.tracker, engine.host, engine.git

    def branch_of(self, folder):
        found = run_git(folder, "branch", "--show-current").strip()
        if not found:
            raise ValueError(f"{folder} is on no branch")
        return found

    def head_of(self, folder):
        return run_git(folder, "rev-parse", "HEAD").strip()

    def commit_of(self, ref):
        return run_git(self.git.repo, "rev-parse", f"{ref}^{{commit}}").strip()

    def pr_branches(self, pr):
        found = self.host.pr(pr)
        return found.branch, found.base

    def closes(self, pr):
        body = self.host.pr(pr).body
        if body is None:
            raise ValueError(f"the host does not give the body of PR {pr}")
        found = []
        for number in dict.fromkeys(int(n) for n in re.findall(r"#(\d+)", body)):
            words = self.tracker.closing_reference(number)
            if words and re.search(re.escape(words) + r"(?!\d)", body, re.IGNORECASE):
                found.append(number)
        return found

    def last_event(self, number):
        read = getattr(self.tracker, "last_event", None)
        if read is not None:
            return read(number)
        read = getattr(self.tracker, "events_after", None)     # a plugin need not give `last_event` itself
        events = [] if read is None else read(number, None)
        return events[-1]["id"] if events else None


def _marked(text, id):
    return f"{text}\n\n<!-- vataga-op:{id} -->"


def _recorded(result):
    return dataclasses.asdict(result) if dataclasses.is_dataclass(result) else result


def _restored(method, result):
    if method == "open_pr" and isinstance(result, dict):
        return ports.Pr(**{**result, "requested": tuple(result["requested"])})
    return result


class _Gate:
    def __init__(self, repository, writer, resolve):
        self.repository, self.writer, self.resolve = repository, writer, resolve

    def write(self, port, method, inner, *args, **kwargs):
        with context.calling():     # the gate's own reads and the adapter's are spent as writes (ADR 0016 decision 7)
            return self._write(port, method, inner, *args, **kwargs)

    def _write(self, port, method, inner, *args, **kwargs):
        signature = inspect.signature(getattr(PORTS[port], method))
        call = signature.bind(None, *args, **kwargs)
        full = signature.bind(None, *args, **kwargs)
        full.apply_defaults()
        given = dict(list(full.arguments.items())[1:])      # without `self`
        if method == "ensure_branch" and not given["publish"]:
            return inner(*args, **kwargs)
        reference, generation, step = context.current()
        op = scopes.op_of(self.repository, reference, step, context.next_ordinal(), port, method, given, generation, self.resolve)
        spec = scopes.WRITES[(port, method)]
        context.touch(op.scopes)
        if spec.body == "tasks":
            call.arguments["tasks"] = [{**task, "body": _marked(task.get("body", ""), op.id)} for task in given["tasks"]]
        elif spec.body is not None:
            call.arguments[spec.body] = _marked(given[spec.body], op.id)
        if (port, method) == ("tracker", "comment") and getattr(self.resolve.tracker, "find_comment", None) is None:
            op = dataclasses.replace(op, detail={})     # no read of this tracker finds it again: nothing to verify
        if unregistered := legacy.unproven(self.repository):        # a legacy run that could not be registered holds every write
            raise WriteHeld(next(iter(unregistered.values())), ())
        answer = self.writer.admit(op, reference)
        if isinstance(answer, ledger.Done):
            return _restored(method, answer.result)
        if isinstance(answer, ledger.Held):
            raise WriteHeld(answer.reason, answer.blocking)
        if isinstance(answer, ledger.Refused):
            raise WriteRefused(answer.reason)
        if op.detail.get("before_event") is not None:
            self._still_last(op)
        context.mark_sent()
        try:
            result = inner(*call.args[1:], **call.kwargs)
        except RateLimited:         # the budget refused a request: before the call's first change nothing is written, after it part of the write may be
            if context.call_changes() == 0:
                self.writer.settle(self.repository, op.id, "failed", None)
            raise
        except Exception as error:
            refused_after_change = getattr(error, "rate_limited_until", None) is not None and context.call_changes() > 0
            if not refused_after_change and (isinstance(error, NOTHING_WRITTEN) or getattr(error, "write", None) == "none"):
                self.writer.settle(self.repository, op.id, "failed", None)
            raise
        self.writer.settle(self.repository, op.id, "done", _recorded(result))
        return result

    def _still_last(self, op):
        """`before_event` was read before the grant: an overlapping write may have made its event and settled since, and that
        event would pass for this one's. Read again now that the ledger holds such writes; on a change, or a read that
        fails, nothing is sent."""
        unchanged = False
        try:
            unchanged = self.resolve.last_event(op.detail["child" if op.method == "attach" else "number"]) == op.detail["before_event"]
        finally:
            if not unchanged:
                self.writer.settle(self.repository, op.id, "failed", None)
        if not unchanged:
            raise WriteHeld(f"the issue got an event while {op.method} waited to be admitted")


class Gated:
    """A port behind the gate: the methods that write pass it, everything else is the inner port's."""

    def __init__(self, inner, port, gate):
        self.inner, self._port, self._gate = inner, port, gate

    def __getattr__(self, name):
        found = getattr(self.inner, name)
        return partial(self._gate.write, self._port, name, found) if (self._port, name) in scopes.WRITES else found


def protect(engine, writer: Writer):
    """Put the gate in front of the outside writes of `engine` (its ports are replaced); the engine."""
    gate = _Gate(engine.repository, writer, _Resolve(engine))
    engine.writer = writer
    engine.tracker, engine.host, engine.git = (Gated(getattr(engine, port), port, gate) for port in ("tracker", "host", "git"))
    return engine
