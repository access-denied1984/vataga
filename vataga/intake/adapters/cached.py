"""A step's ports over the cache (`docs/adr/0016-a-source-reads-within-its-budget.md` decision 6).

Before the step's first write a read is answered from the cache, and a missing or stale entry raises `NeedsFacts`; after it, a read is the check
after the step's own write: it goes to the source and refreshes the cache. A write goes to the source whole, and makes what its scopes touch stale.
A git call is made with `fetch=False` before the first write: the git source's pass is what fetches.
"""
import inspect
import time
from typing import Callable

from vataga.engine import ports
from vataga.engine.writes import context, scopes
from vataga.intake.application.cache import mark_written
from vataga.intake.application.passes import is_stale
from vataga.intake.domain.cache import Key, NeedsFacts

PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
NOT_READS = {"tracker": {"closing_reference"}, "host": {"supports"}, "git": set()}
FETCHING = ("branches", "sync_branch", "worktree", "prepare", "checkout_detached", "base_ahead", "merge_base", "contains", "checkout_commit")
WRITE_SCOPES = {
    ("tracker", "set_status"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "close"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "comment"): lambda a: [f"issue:{a['number']}"],
    ("tracker", "add_blocker"): lambda a: [f"issue:{a['number']}", f"issue:{a['blocker']}"],
    ("tracker", "attach"): lambda a: [f"issue:{a['parent']}", f"issue:{a['child']}"],
    ("tracker", "split"): lambda a: [f"issue:{a['number']}", "new-issues"],
    ("tracker", "create_task"): lambda a: ["new-issues"],
    ("tracker", "set_epic_status"): lambda a: [f"epic:{a['id']}"],
    ("tracker", "close_epic"): lambda a: [f"epic:{a['id']}"],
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


class Cached:
    """`port` (a tracker, a host or a git, behind the write gate) for one step or one pass. `wrote()`: the step made a write. `kind`: which port it is."""

    def __init__(self, port, source: str, account: str, *, wrote: Callable[[], bool], kind: str, store, now: Callable[[], float] = time.time,
                 max_age: int = 900, poll_interval: int = 60, reference: str | None = None):
        self._port, self._source, self._account, self._wrote, self._kind = port, source, account, wrote, kind
        self._store, self._now, self._max_age, self._poll, self._reference = store, now, max_age, poll_interval, reference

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

    def _who(self) -> str | None:
        return self._reference or context.current()[0] if context._CURRENT.get() is not None or self._reference else None

    # ---- the reads

    def _read(self, name, found, args, kwargs):
        key = Key(self._kind, name, tuple(self._given(name, args, kwargs).values()))
        reference = self._who()
        if self._wrote():
            value = found(*args, **kwargs)
            self._store.put(key, self._source, value, None, self._now())
        else:
            entry = self._store.entry(key)
            if entry is None or is_stale(self._store, key, self._now(), self._max_age, self._poll):
                self.wait_for(key, reference)
            value = entry.value
        if reference:
            self._store.add_reader(key, reference)
        return value

    def wait_for(self, key: Key, reference: str | None = None):
        """The step cannot go on before the source has read `key`: it is wanted by the task, and the step waits."""
        self._store.add_wanted(key, reference if reference is not None else self._who() or "", self._now())
        raise NeedsFacts(self._source, [key])

    # ---- the writes

    def _write(self, name, found, args, kwargs):
        result = found(*args, **kwargs)
        given = self._given(name, args, kwargs)
        mark_written(self._store, self._source, WRITE_SCOPES.get((self._kind, name), lambda a: [])(given))
        if self._kind != "git":      # the git source's keys are the passes'
            mark_written(self._store, self._source, [])
        return result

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
        given["fetch"] = False
        try:
            return found(**given)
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
