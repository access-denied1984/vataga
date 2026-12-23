"""A step's ports over the cache (`docs/adr/0016-a-source-reads-within-its-budget.md` decision 6).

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
from vataga.intake.application.cache import mark_written
from vataga.intake.application.passes import apply_read, is_stale
from vataga.intake.domain.cache import Key, NeedsFacts

COMMIT = re.compile(r"[0-9a-f]{40}")
PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
# `find_marked` is the dedupe check before a create: a cached answer would let a re-run create a duplicate, so it always reads the source.
NOT_READS = {"tracker": {"closing_reference", "find_marked"}, "host": {"supports"}, "git": set()}
FETCHING = ("branches", "sync_branch", "worktree", "prepare", "checkout_detached", "base_ahead", "merge_base", "contains", "checkout_commit")
WRITE_SCOPES = {
    ("tracker", "set_status"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "close"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "comment"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "add_blocker"): lambda a: [f"issue:{a['number']}", f"issue:{a['blocker']}"],
    ("tracker", "attach"): lambda a: [f"issue:{a['parent']}", f"issue:{a['child']}"],
    ("tracker", "split"): lambda a: [f"issue:{a['number']}", "new-issues"],
    ("tracker", "create_task"): lambda a: ["new-issues"],
    ("tracker", "set_epic_status"): lambda a: [f"epic:{a['id']}", f"issue:{a['id']}"],
    ("tracker", "close_epic"): lambda a: [f"epic:{a['id']}", f"issue:{a['id']}"],
    ("host", "open_pr"): lambda a: [f"branch:{a['branch']}"],
    ("host", "edit_pr"): lambda a: [f"pr:{a['pr']}"],
    ("host", "close_pr"): lambda a: [f"pr:{a['pr']}"],
    ("host", "merge"): lambda a: [f"pr:{a['pr']}", "merges"],
    ("host", "retarget"): lambda a: [f"pr:{a['pr']}", f"branch:{a['base']}"],
    ("host", "post_review"): lambda a: [f"pr:{a['pr']}"],
    ("host", "reply"): lambda a: [f"pr:{a['pr']}"],
    ("host", "resolve"): lambda a: [f"pr:{a['pr']}"],
    ("git", "push"): lambda a: ["pushes"],
    ("git", "push_branch"): lambda a: [f"branch:{a['name']}"],
    ("git", "ensure_branch"): lambda a: [f"branch:{a['name']}"],
    ("git", "push_merge"): lambda a: [f"branch:{a['target']}", "merges"],
}


def answered_by(port, key: Key, value) -> dict[Key, object]:
    """The single reads a list read of `port` answers (`Answers.answers`): none for a port that has no such method."""
    answers = getattr(port, "answers", None)
    if answers is None:
        return {}
    return {Key(key.port, method, tuple(args)): found for (method, args), found in answers(key.method, key.args, value).items()}


def read_into(store, source: str, port, key: Key, value, now: float) -> list[tuple[str, str]]:
    """`key` read from the source as `value` now: the cache holds it, and what the read answers; the tasks that read or wait for it are returned."""
    return apply_read(store, source, key, value, None, now, answered_by(port, key, value))


class Cached:
    """`port` (a tracker, a host or a git, behind the write gate) for one step or one pass. `wrote()`: the step made a write. `kind`: which port it is."""

    def __init__(self, port, source: str, account: str, *, wrote: Callable[[], bool], kind: str, store, now: Callable[[], float] = time.time,
                 max_age: int = 900, poll_interval: int = 60, reference: str | None = None, through: bool = False,
                 readied: list | None = None):
        self._port, self._source, self._account, self._wrote, self._kind = port, source, account, wrote, kind
        self._store, self._now, self._max_age, self._poll, self._reference = store, now, max_age, poll_interval, reference
        self.readied = [] if readied is None else readied       # `(reference, "changed" | "read")` of what this port read made ready
        self._through = through     # a pass: what the cache lacks is read from the source, once (the pass is the source's reading)

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found) or name.startswith("_"):
            return found
        if (self._kind, name) in WRITE_SCOPES or (self._kind, name) in scopes.WRITES:
            return lambda *args, **kwargs: self._write(name, found, args, kwargs)
        if self._kind == "git":
            return self._git(name, found)
        if name in NOT_READS[self._kind] or not hasattr(PORTS[self._kind], name):
            return found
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

    def _read(self, name, found, args, kwargs):
        key = Key(self._kind, name, tuple(self._given(name, args, kwargs).values()))
        reference = self._who()
        entry = None if self._wrote() else self._store.entry(key)
        if entry is not None and not is_stale(self._store, key, self._now(), self._max_age, self._poll):
            value = entry.value
        elif self._wrote() or self._through:
            value = found(*args, **kwargs)
            self.readied += read_into(self._store, self._source, self._port, key, value, self._now())
        else:
            self.wait_for(key, reference)
        if reference:
            self._store.add_reader(key, reference)
        return value

    def wait_for(self, key: Key, reference: str | None = None):
        """The step cannot go on before the source has read `key`: it is wanted by the task, and the step waits."""
        self._store.add_wanted(key, reference if reference is not None else self._who() or "", self._now())
        raise NeedsFacts(self._source, [key])

    def read_list(self, method: str, args: tuple = ()):
        """A list a pass reads whole, whatever the cache holds: the entry and every single read it answers are fresh from now."""
        found = getattr(self._port, method)(*args)
        self.readied += read_into(self._store, self._source, self._port, Key(self._kind, method, tuple(args)), found, self._now())
        return found

    # ---- the writes

    def _write(self, name, found, args, kwargs):
        given = self._given(name, args, kwargs)
        try:
            return found(*args, **kwargs)
        finally:      # a write that raised may have reached the source: what it touches is stale either way
            mark_written(self._store, self._source, WRITE_SCOPES.get((self._kind, name), lambda a: [])(given))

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
                    self.wait_for(Key("git", "fetch", (commit,)))
        args, kwargs = self._no_fetch(name, args, kwargs)
        try:
            return found(*args, **kwargs)
        except ports.NotFetched as error:
            self.wait_for(Key("git", "fetch", (error.ref,)))

    def _fetched(self, key: Key) -> bool:
        return not is_stale(self._store, key, self._now(), self._max_age, self._poll)

    def _fetch(self, *refs):
        for ref in refs or ():
            key = Key("git", "fetch", (ref,))
            if not self._fetched(key):
                self.wait_for(key)
        if not refs and not self._fetched(Key("git", "fetch", ())):
            self.wait_for(Key("git", "fetch", ()))

    def _exists(self, branch):
        if not self._fetched(Key("git", "fetch", ())):
            self.wait_for(Key("git", "fetch", ()))
        return self._port.tracked(branch)
