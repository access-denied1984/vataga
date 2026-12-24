"""A step's ports over the cache.

Before the step's first write a read is answered from the cache, and a missing or stale entry raises `NeedsFacts`; after it, a read is the check
after the step's own write: it goes to the source and refreshes the cache. A write goes to the source whole, and makes what its scopes touch stale.
A git call is made with `fetch=False` before the first write: the git source's pass is what fetches.
"""
import inspect
import re
import time
from typing import Callable

from vataga.engine import ports
from vataga.engine.writes import context, scopes
from vataga.intake.adapters.account import Account
from vataga.intake.application.cache import mark_written
from vataga.intake.application.passes import apply_read, is_stale
from vataga.intake.domain.budget import RateLimited
from vataga.intake.domain.cache import Key, NeedsFacts

COMMIT = re.compile(r"[0-9a-f]{40}")
PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
# `find_marked` is the dedupe check before a create: a cached answer would let a re-run create a duplicate, so it always reads the source.
NOT_READS = {"tracker": {"closing_reference", "find_marked"}, "host": {"supports"}, "git": set()}
PURE = {"closing_reference", "supports"}      # answered from what the adapter holds: no request, so a busy account does not matter
FETCHING = ("branches", "sync_branch", "worktree", "prepare", "checkout_detached", "base_ahead", "merge_base", "contains", "checkout_commit")


def answered_by(port, key: Key, value) -> dict[Key, object]:
    """The single reads a list read of `port` answers (`Answers.answers`): none for a port that has no such method."""
    answers = getattr(port, "answers", None)
    if answers is None:
        return {}
    return {Key(key.port, method, tuple(args), key.repository): found for (method, args), found in answers(key.method, key.args, value).items()}


def read_into(store, source: str, port, key: Key, value, now: float) -> list[tuple[str, str]]:
    """`key` read from the source as `value` now: the cache holds it, and what the read answers; the tasks that read or wait for it are returned."""
    return apply_read(store, source, key, value, None, now, answered_by(port, key, value))


class Cached:
    """`port` (a tracker, a host or a git, behind the write gate) for one step or one pass. `wrote()`: the step made a write. `kind`: which port it is.
    `repository`: whose port it is; what it reads, waits for and marks stale is that repository's alone.
    `account`: the `Account` the port's requests are spent from, or its name. A call that would send a request raises `RateLimited` while the account
    is busy or full, with nothing sent; a refusal of the source makes it busy."""

    def __init__(self, port, source: str, account: "str | Account", *, wrote: Callable[[], bool], kind: str, store, now: Callable[[], float] = time.time,
                 max_age: int = 900, poll_interval: int = 60, reference: str | None = None, through: bool = False,
                 readied: list | None = None, repository: str = ""):
        self._repository = repository
        self._limits = account if isinstance(account, Account) else Account(store, account, clock=now)
        self._port, self._source, self._account, self._wrote, self._kind = port, source, self._limits.name, wrote, kind
        self._store, self._now, self._max_age, self._poll, self._reference = store, now, max_age, poll_interval, reference
        self.readied = [] if readied is None else readied       # `(reference, "changed" | "read")` of what this port read made ready
        self._through = through     # a pass: what the cache lacks is read from the source, once (the pass is the source's reading)

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found) or name.startswith("_"):
            return found
        if (self._kind, name) in scopes.WRITES:
            return lambda *args, **kwargs: self._write(name, found, args, kwargs)
        if self._kind == "git":
            return self._git(name, found)
        if name in PURE or not hasattr(PORTS[self._kind], name) and name not in NOT_READS[self._kind]:
            return found
        if name in NOT_READS[self._kind]:        # the dedupe check: it reads the source
            return lambda *args, **kwargs: self._reach(found, args, kwargs, "read")
        return lambda *args, **kwargs: self._read(name, found, args, kwargs)

    # ---- the arguments

    def _given(self, name, args, kwargs) -> dict:
        signature = inspect.signature(getattr(PORTS[self._kind], name))
        bound = signature.bind(None, *args, **kwargs)
        bound.apply_defaults()
        return dict(list(bound.arguments.items())[1:])

    def _no_fetch(self, name, args, kwargs):
        """`args` and `kwargs` as the caller gave them, with `fetch` False: where the caller put it, else as a keyword."""
        bound = inspect.signature(getattr(PORTS[self._kind], name)).bind(None, *args, **kwargs)
        bound.arguments["fetch"] = False
        return bound.args[1:], bound.kwargs

    def _who(self) -> str | None:
        return self._reference or context.current()[0] if context._CURRENT.get() is not None or self._reference else None

    # ---- the reads

    def _key(self, method: str, args: tuple = ()) -> Key:
        return Key(self._kind, method, args, self._repository)

    def _read(self, name, found, args, kwargs):
        key = self._key(name, tuple(self._given(name, args, kwargs).values()))
        reference = self._who()
        entry = None if self._wrote() else self._store.entry(key)
        if entry is not None and not is_stale(self._store, key, self._now(), self._max_age, self._poll) and not self._older(entry):
            value = entry.value
        elif self._wrote() or self._through or (entry is not None and context.age_limit() is not None):
            value = self._reach(found, args, kwargs, "read")
            self.readied += read_into(self._store, self._source, self._port, key, value, self._now())
        else:
            self.wait_for(key, reference)
        if reference:
            self._store.add_reader(key, reference)
        return value

    def _older(self, entry) -> bool:
        """Whether `entry` was read longer ago than the `at_most` the call is made inside allows."""
        limit = context.age_limit()
        return limit is not None and self._now() - max(entry.read_at, entry.listed_at or 0.0) > limit

    def wait_for(self, key: Key, reference: str | None = None):
        """The step cannot go on before the source has read `key`: it is wanted by the task, and the step waits."""
        self._store.add_wanted(key, reference if reference is not None else self._who() or "", self._now())
        if self._kind != "git" and (until := self._limits.busy_until() or self._limits.room("read")):
            raise RateLimited(self._source, until)       # the source cannot read it before then: the step waits for the time, not for the facts
        raise NeedsFacts(self._source, [key])

    def read_list(self, method: str, args: tuple = ()):
        """A list a pass reads whole, whatever the cache holds: the entry and every single read it answers are fresh from now."""
        found = self._reach(getattr(self._port, method), args, {}, "read")
        self.readied += read_into(self._store, self._source, self._port, self._key(method, tuple(args)), found, self._now())
        return found

    # ---- the writes

    def _write(self, name, found, args, kwargs):
        self._refuse_when_busy()
        with context.collecting() as touched:
            try:
                return self._send(found, args, kwargs, "write")
            finally:      # a write that raised may have reached the source: what it touches is stale either way
                # the scopes are the gate's; a write that reached no gate (or whose scopes it could not read) touches everything
                mark_written(self._store, self._source, touched or [scopes.REPOSITORY], self._repository)

    # ---- the requests

    def _refuse_when_busy(self):
        if self._kind != "git" and (until := self._limits.busy_until()):
            raise RateLimited(self._source, until)

    def _reach(self, found, args, kwargs, kind):
        """A call that sends a request: nothing is sent while the account is busy."""
        self._refuse_when_busy()
        return self._send(found, args, kwargs, kind)

    def _send(self, found, args, kwargs, kind):
        """The call, spent per call when the port's transport has no meter; a refusal of the source makes the account busy."""
        if self._kind == "git":
            return found(*args, **kwargs)
        if not self._limits.metered:
            self._limits.spend(kind)
        try:
            found = found(*args, **kwargs)
        except Exception as error:      # RateLimited is no Exception: the meter's refusal passes
            until = getattr(error, "rate_limited_until", None)
            if until is None:
                raise
            self._limits.refused(until)
            raise RateLimited(self._source, until) from error
        if not self._limits.metered:        # no transport tells the account it was answered
            self._limits.seen(200, {})
        return found

    # ---- git

    def _git(self, name, found):
        if self._wrote():
            return found
        if name == "fetch":
            return self._fetch
        if name == "exists":
            return self._exists
        if name in FETCHING:
            return lambda *args, **kwargs: self._without_fetch(name, found, args, kwargs)
        return found

    def _without_fetch(self, name, found, args, kwargs):
        given = self._given(name, args, kwargs)
        holds = getattr(self._port, "holds", None)
        if name == "contains" and holds is not None:        # a commit the local refs lack is no answer: the git source's pass brings it
            for commit in (given["ancestor"], given["head"]):
                if COMMIT.fullmatch(commit) and not holds(commit):
                    self.wait_for(self._key("fetch", (commit,)))
        if given.get("fetch") and context.age_limit() is not None and self._fetch_older():
            self.fetch_now()        # the fetch the step makes itself, the one before its first write
        args, kwargs = self._no_fetch(name, args, kwargs)
        try:
            return found(*args, **kwargs)
        except ports.NotFetched as error:
            self.wait_for(self._key("fetch", (error.ref,)))

    def _fetch_older(self) -> bool:
        entry = self._store.entry(self._key("fetch", ()))
        return entry is None or self._older(entry)

    def fetch_now(self):
        """The remote fetched by the step itself, and the cache told so."""
        self._port.fetch()
        self.readied += read_into(self._store, self._source, self._port, self._key("fetch", ()), True, self._now())

    def _fetched(self, key: Key) -> bool:
        return not is_stale(self._store, key, self._now(), self._max_age, self._poll)

    def _fetch(self, *refs):
        for ref in refs or ():
            key = self._key("fetch", (ref,))
            if not self._fetched(key):
                self.wait_for(key)
        if not refs and not self._fetched(self._key("fetch", ())):
            self.wait_for(self._key("fetch", ()))

    def _exists(self, branch):
        if not self._fetched(self._key("fetch", ())):
            self.wait_for(self._key("fetch", ()))
        return self._port.tracked(branch)
