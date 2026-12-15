"""The runtime port: how a `local` provider's model server is kept (docs/engine-settings.md, "providers.<p>.runtime").

A runtime is an entry of `RUNTIMES`; `check_settings` refuses a provider whose keys do not fit its runtime, so the code
that uses a runtime never branches on its name. The runtime's state of a provider is `<state>/runtimes/<p>.json`
(`read`, `update`, under `locked`).
"""
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Protocol


STATES = ("stopped", "starting", "ready", "stopping", "failed")
CAPABILITY_KEYS = ("window", "slots", "port", "idle_unload")     # the keys only a runtime that `can` them takes under `providers.<p>`
HERMES_IDLE_UNLOAD = 900
DIR = "runtimes"


@dataclass(frozen=True)
class RuntimeState:
    state: str                   # one of STATES
    url: str | None
    reason: str | None
    at: str


@dataclass(frozen=True)
class Ready:
    url: str
    model: str
    seconds: float


@dataclass(frozen=True)
class Failed:
    reason: str
    seconds: float


class Runtime(Protocol):
    name: str
    can: frozenset               # of "window", "slots", "port", "idle_unload", "unload", "pause"
    needs: tuple                 # keys of `providers.<p>` that must be set
    refuses: tuple               # keys of `providers.<p>` that must not be written

    def check(self, loaded, provider: str, state: Path) -> RuntimeState: ...
    def ensure(self, loaded, provider: str, state: Path, deadline: datetime) -> Ready | Failed: ...
    def unload(self, loaded, provider: str, state: Path) -> None: ...      # raises RuntimeError on failure


def _registry():
    from .external import External
    from .hermes import Hermes
    from .system import System
    return {"external": External(), "hermes": Hermes(), "system": System()}


def of(loaded, provider) -> Runtime:
    """The runtime of `provider`: `providers.<p>.runtime`, else `provider_defaults.runtime`; load refuses an unknown name."""
    return RUNTIMES[loaded.provider_value(provider, "runtime")]


def check_settings(loaded) -> None:
    """Refuse a provider whose keys do not fit its runtime. Only keys written under `providers.<p>` count, never the
    `provider_defaults` fallback, so a provider of a runtime that lacks a capability loads with the shipped defaults."""
    for provider in loaded.names("providers"):
        if loaded.value(f"providers.{provider}.kind") != "local":
            continue        # a runtime keeps a model server: only a `local` provider has one
        key = f"providers.{provider}.runtime"
        name = loaded.provider_value(provider, "runtime")
        if name not in RUNTIMES:
            loaded.fail(key if key in loaded.values else "provider_defaults.runtime",
                        f"is {name!r}, which is not a runtime (known: {', '.join(RUNTIMES)}); `providers.{provider}.runtime` names one")
        runtime = RUNTIMES[name]
        if (unusable := getattr(runtime, "unusable", None)):
            loaded.fail(key if key in loaded.values else "provider_defaults.runtime", f"{name} cannot be used: {unusable}")
        written = lambda leaf: f"providers.{provider}.{leaf}" in loaded.values
        for leaf in runtime.needs:
            if not written(leaf):
                loaded.fail(key if key in loaded.values else f"providers.{provider}.kind",
                            f"has runtime {name!r}, which needs providers.{provider}.{leaf}")
        for leaf in runtime.refuses:
            if written(leaf):
                loaded.fail(f"providers.{provider}.{leaf}", f"is set, which runtime {name!r} refuses")
        for leaf in CAPABILITY_KEYS:
            if written(leaf) and leaf not in runtime.can:
                loaded.fail(f"providers.{provider}.{leaf}", f"is set, which runtime {name!r} cannot use")
        path = f"providers.{provider}.idle_unload"
        if name == "hermes" and written("idle_unload") and loaded.value(path) != HERMES_IDLE_UNLOAD:
            loaded.fail(path, f"is {loaded.value(path)!r}, but hermes unloads after its own {HERMES_IDLE_UNLOAD} s")


def _empty(runtime=None):
    return {"runtime": runtime, "state": "stopped", "port": None, "url": None, "unit": None, "engine": None, "starting": {},
            "using": {}, "ready_at": None, "last_use": None, "attempt": None}


def _file(state, provider, suffix=".json"):
    return Path(state) / DIR / f"{provider}{suffix}"


def read(state, provider) -> dict:
    """The state file of `provider`; a missing or unreadable one is `stopped` with nothing in it."""
    try:
        found = json.loads(_file(state, provider).read_text())
    except (OSError, ValueError):
        return _empty()
    return _empty() | found if isinstance(found, dict) else _empty()


@contextmanager
def locked(state, provider):
    """Hold `<state>/runtimes/<p>.lock` exclusively (blocking). Order: `model_choice.locked` first; never held across a `/health` wait."""
    path = _file(state, provider, ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _alive(pid):
    return Path(f"/proc/{pid}").exists()


def _since(entry):
    try:
        return datetime.fromisoformat(entry["since"])
    except (KeyError, TypeError, ValueError):
        return None


def _pruned(found, loaded, provider, now_):
    if loaded is not None:
        limit = timedelta(seconds=loaded.provider_value(provider, "start_timeout"))
        found["starting"] = {handle: entry for handle, entry in found["starting"].items()
                             if (since := _since(entry)) is not None and now_ - since <= limit}
    found["using"] = {handle: entry for handle, entry in found["using"].items()
                      if isinstance(entry, dict) and isinstance(entry.get("pid"), int) and _alive(entry["pid"])}
    return found


def update(state, provider, fn: Callable[[dict], dict], loaded=None, now_=None) -> dict:
    """`fn` of the state file's content under `locked`, written atomically and returned. Before `fn`, `starting` entries older than
    `start_timeout` (given `loaded`) and `using` entries whose pid is gone are dropped."""
    now_ = now_ or datetime.now(timezone.utc)
    with locked(state, provider):
        found = fn(_pruned(read(state, provider), loaded, provider, now_))
        path = _file(state, provider)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f"{provider}.", suffix=".tmp", delete=False) as temporary:
            json.dump(found, temporary)
        os.replace(temporary.name, path)
    return found


def owned(found, pid, started) -> dict:
    """`found` with `engine` set to the process `pid` (start ticks `started`)."""
    found["engine"] = {"pid": pid, "started": started}
    return found


def own(state, provider, pid, started) -> dict:
    """Record the engine process that owns the provider's unit, under `locked`."""
    return update(state, provider, lambda found: owned(found, pid, started))


def managed(loaded, provider) -> bool:
    """Whether the engine keeps `provider`'s model server: a `local` provider whose runtime is not `external`."""
    return loaded.value(f"providers.{provider}.kind") == "local" and of(loaded, provider).name != "external"


def reserve(loaded, state, provider, handle, running: int) -> bool:
    """Take a place for `handle` in `starting` of the provider's state file, under `locked`; False (nothing written) when
    `running` + the places taken already reach `slots`. Called under `model_choice.locked`, with `running` counted there."""
    slots, taken = loaded.provider_value(provider, "slots"), []

    def add(found):
        if running + len(found["starting"]) >= slots:
            return found
        found["starting"][handle] = {"since": datetime.now(timezone.utc).isoformat()}
        taken.append(handle)
        return found

    update(state, provider, add, loaded)
    return bool(taken)


def release_slot(state, provider, handle) -> None:
    """Give back the place of `handle` in `starting` (none: nothing to do), under `locked`."""

    def drop(found):
        found["starting"].pop(handle, None)
        return found

    update(state, provider, drop)


RUNTIMES: dict = _registry()     # last: the runtimes import `read` and `update` from here
