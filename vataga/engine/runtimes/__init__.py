"""The runtime port: how a `local` provider's model server is kept (docs/engine-settings.md, "providers.<p>.runtime").

A runtime is an entry of `RUNTIMES`; `check_settings` refuses a provider whose keys do not fit its runtime, so the code
that uses a runtime never branches on its name. The runtime's state of a provider is `<state>/runtimes/<p>.json`
(`read`, `update`, under `locked`).
"""
import fcntl
import json
import os
import tempfile
import threading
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
        if written("paused_until") and "pause" not in runtime.can:
            loaded.fail(f"providers.{provider}.paused_until", f"is set, which runtime {name!r} cannot use")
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


_HELD = threading.local()       # the lock files this thread holds: a hold taken again by the same thread (`unload_if` -> `unload` -> `update`) passes


@contextmanager
def locked(state, provider):
    """Hold `<state>/runtimes/<p>.lock` exclusively (blocking; re-entrant in one thread). Order: `model_choice.locked` first; never held
    across a `/health` wait."""
    path = _file(state, provider, ".lock")
    held = _HELD.__dict__.setdefault("paths", set())
    if path in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        held.add(path)
        try:
            yield
        finally:
            held.discard(path)


def _alive(pid):
    return Path(f"/proc/{pid}").exists()


def _since(entry):
    try:
        return datetime.fromisoformat(entry["since"])
    except (KeyError, TypeError, ValueError):
        return None


def _held(using):
    """The `using` entries whose process is there."""
    return {handle: entry for handle, entry in using.items()
            if isinstance(entry, dict) and isinstance(entry.get("pid"), int) and _alive(entry["pid"])}


def _not_gone(starting):
    """The `starting` entries but those of a process that is gone; an entry without a pid names no process and stays."""
    return {handle: entry for handle, entry in starting.items()
            if "pid" not in entry or (isinstance(entry["pid"], int) and _alive(entry["pid"]))}


def _pruned(found, loaded, provider, now_):
    limit = timedelta(seconds=loaded.provider_value(provider, "start_timeout")) if loaded is not None else None
    found["starting"] = {handle: entry for handle, entry in _not_gone(found["starting"]).items()
                         if "pid" in entry or limit is None or ((since := _since(entry)) is not None and now_ - since <= limit)}
    found["using"] = _held(found["using"])
    return found


def update(state, provider, fn: Callable[[dict], dict], loaded=None, now_=None) -> dict:
    """`fn` of the state file's content under `locked`, written atomically and returned. Before `fn`, `starting` entries older than
    `start_timeout` (given `loaded`) and entries whose pid is gone are dropped."""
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


def taken(found, running: int, starting_of=None) -> int:
    """The slots in use: `running` role runs, the places in `starting` (but `starting_of`'s) and the chats in `using`."""
    return running + len([handle for handle in _not_gone(found["starting"]) if handle != starting_of]) + len(_held(found["using"]))


def reserve(loaded, state, provider, handle, running: int) -> bool:
    """Take a place for `handle` in `starting` of the provider's state file, under `locked`; False (nothing written) when
    the slots in use (`taken`) already reach `slots`. Called under `model_choice.locked`, with `running` counted there."""
    slots, reserved = loaded.provider_value(provider, "slots"), []

    def add(found):
        if taken(found, running) >= slots:
            return found
        found["starting"][handle] = {"since": datetime.now(timezone.utc).isoformat()}
        reserved.append(handle)
        return found

    update(state, provider, add, loaded)
    return bool(reserved)


def starting(loaded, state, provider, handle) -> None:
    """Note that `handle` waits for the model, whatever the slots: a chat turn held while this process lives."""

    def add(found):
        found["starting"][handle] = {"since": datetime.now(timezone.utc).isoformat(), "pid": os.getpid()}
        return found

    update(state, provider, add, loaded)


def using(state, provider, handle, pid) -> None:
    """`handle`'s place in `starting` becomes a `using` entry: a chat turn that runs as long as the process `pid` does."""

    def move(found):
        found["starting"].pop(handle, None)
        found["using"][handle] = {"since": datetime.now(timezone.utc).isoformat(), "pid": pid}
        return found

    update(state, provider, move)


def release_chat(state, provider, handle) -> None:
    """Drop what a chat turn holds of the provider: its entry in `starting` or in `using`."""

    def drop(found):
        found["starting"].pop(handle, None)
        found["using"].pop(handle, None)
        return found

    update(state, provider, drop)


def release_slot(state, provider, handle) -> None:
    """Give back the place of `handle` in `starting` (none: nothing to do), under `locked`."""

    def drop(found):
        found["starting"].pop(handle, None)
        return found

    update(state, provider, drop)


def quiet(state, provider, running: int) -> bool:
    """Whether the unit is ready and nothing uses it: no run (`running`), no place taken in `starting`, no chat in `using`."""
    found = read(state, provider)
    return found["state"] == "ready" and not _not_gone(found["starting"]) and not _held(found["using"]) and running == 0


def idle(loaded, state, provider, now_, running: int) -> bool:
    """Whether the ready unit has been quiet (`quiet`) for `idle_unload` seconds counted from the later of `ready_at` and `last_use`;
    `idle_unload` 0 is never."""
    limit = loaded.provider_value(provider, "idle_unload")
    if limit <= 0 or not quiet(state, provider, running):
        return False
    found = read(state, provider)
    marks = [at for key in ("ready_at", "last_use") if (at := _since({"since": found[key]})) is not None]
    return bool(marks) and now_ - max(marks) >= timedelta(seconds=limit)


def unload_if(loaded, state, provider, rule: Callable[[], bool]) -> bool:
    """Unload the provider's unit when `rule()` holds: the decision and `unload` are one hold of `locked`, so a `reserve` cannot land
    between them. `rule` reads the state and the run count itself. Raises RuntimeError when `unload` does."""
    with locked(state, provider):
        if not rule():
            return False
        of(loaded, provider).unload(loaded, provider, state)
        return True


def touch(state, provider, now_=None) -> None:
    """Note the end of a run or a chat on the provider: `last_use` is now."""
    stamp = (now_ or datetime.now(timezone.utc)).isoformat()
    update(state, provider, lambda found: {**found, "last_use": stamp})


def _ready(loaded, state, provider) -> bool:
    """Cheap first look, so the journals are not scanned for a unit that is not ready or never idles."""
    return loaded.provider_value(provider, "idle_unload") > 0 and read(state, provider)["state"] == "ready"


def tend(loaded, state, provider, now_, pid, started, running: Callable[[], int], log=print) -> None:
    """One look at a managed provider: the unit found ready or starting is recorded as this engine's; an idle one, or one the owner paused
    that nothing uses, is unloaded."""
    found = read(state, provider)
    if found["state"] in ("ready", "starting") and found["engine"] != {"pid": pid, "started": started}:
        own(state, provider, pid, started)
    if "unload" in of(loaded, provider).can:
        from ..providers import paused
        try:
            if paused(loaded, provider, now_) is not None:      # the owner's pause: the idle rule without its time condition
                if unload_if(loaded, state, provider, lambda: quiet(state, provider, running())):
                    log(f"engine: {provider}: unloaded: paused by the owner")
            elif unload_if(loaded, state, provider, lambda: _ready(loaded, state, provider) and idle(loaded, state, provider, now_, running())):
                log(f"engine: {provider}: unloaded after {loaded.provider_value(provider, 'idle_unload')} s without a run")
        except RuntimeError as error:
            log(f"engine: {provider}: not unloaded: {error}")


def stop_idle(loaded, state, provider, running: Callable[[], int], log=print) -> None:
    """A clean stop of the daemon: unload the unit unless a run, a start or a chat uses it."""
    if "unload" not in of(loaded, provider).can:
        return
    try:
        if unload_if(loaded, state, provider, lambda: quiet(state, provider, running())):
            log(f"engine: {provider}: unloaded at the stop")
    except RuntimeError as error:
        log(f"engine: {provider}: not unloaded at the stop: {error}")


def tend_all(loaded, state, now: float, running: Callable[[str], int], log=print) -> None:
    """`tend` of every provider whose model server the engine keeps, as this process; `now` is in seconds, `running(provider)` counts its runs."""
    pid = os.getpid()
    started = system._started(pid)
    for provider in loaded.names("providers"):
        try:
            if managed(loaded, provider):
                tend(loaded, state, provider, datetime.fromtimestamp(now, timezone.utc), pid, started,
                     lambda provider=provider: running(provider), log)
        except OSError as error:
            log(f"engine: {provider}: the model is not tended: {error}")


def stop_idle_all(loaded, state, running: Callable[[str], int], log=print) -> None:
    """`stop_idle` of every provider whose model server the engine keeps."""
    for provider in loaded.names("providers"):
        try:
            if managed(loaded, provider):
                stop_idle(loaded, state, provider, lambda provider=provider: running(provider), log)
        except OSError as error:
            log(f"engine: {provider}: the model is not unloaded: {error}")


RUNTIMES: dict = _registry()     # last: the runtimes import `read` and `update` from here
