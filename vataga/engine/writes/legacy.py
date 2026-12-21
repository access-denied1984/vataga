"""Runs started without the isolation boundary hold the writes of their repository (W8).

A run handle whose `started` entry says `isolation` is absent or `none`, in a repository that requires isolation, is a legacy
run: its processes may write outside what the engine admits. The machine that executes it registers it with its writer as an
open operation `legacy:<ref>:<handle>` (port `run`, method `legacy`, scope `repo`, the generation of the reference's lease now,
an empty digest, a detail holding the handle only). While it is open every overlapping write is held. It is settled `done`, by
`call`, only after both are confirmed: the handle's leader has ended and no process of the user carries its `VATAGA_RUN` token.
A confirmation that cannot be made (an environment that cannot be read) is no confirmation: the operation stays open.

A run that cannot be registered because there is no lease generation to register it at (a writer that is not this machine's
ledger, and no lease of the reference) is held here instead: `unproven(repository)` is not empty, and the gate admits no write of
the repository until the handle is registered, or confirmed stopped. Nothing of the token is written down or returned.
"""
import json
import threading
import time
from pathlib import Path

from .. import isolation, processes
from . import context, ledger
from .scopes import REPOSITORY, Op

REGISTERED, SETTLED = "legacy_registered", "legacy_settled"      # files in the handle's folder
FILES = {"agent": "agent.json", "command": "run.json"}
_FRESH = 60.0          # seconds a folder without its record may still be about to get one
_LOCK = threading.Lock()
_UNPROVEN: dict[str, dict[str, str]] = {}       # repository -> {operation id: why it is not registered}


def op_id(reference, handle):
    return f"legacy:{reference}:{handle}"


def op_of(repository, reference, handle, generation):
    return Op(op_id(reference, handle), repository, "run", "legacy", (REPOSITORY,), tuple(generation), "", {"handle": handle})


def unproven(repository) -> dict[str, str]:
    """The legacy runs of `repository` seen here and not registered, `{operation id: reason}`: the gate holds its writes meanwhile."""
    with _LOCK:
        return dict(_UNPROVEN.get(repository, {}))


def _note(repository, id, reason):
    with _LOCK:
        if reason is None:
            rows = _UNPROVEN.get(repository, {})
            rows.pop(id, None)
            if not rows:
                _UNPROVEN.pop(repository, None)
        else:
            _UNPROVEN.setdefault(repository, {})[id] = reason


def stopped(home: Path, name: str, now: float) -> bool:
    """Whether the run of the folder `home` (its record `name`) has ended and no process carries its token. False when that cannot be
    told. Nothing is signalled."""
    if processes.format_of(home) > processes.FORMAT:
        return False        # a newer release's run: whether it has stopped cannot be told
    try:
        info = json.loads((home / name).read_text())
    except FileNotFoundError:
        # nothing was ever started under the handle, unless the folder is being made right now (the record follows it)
        try:
            return now - home.stat().st_mtime > _FRESH
        except OSError:
            return False
    except (OSError, ValueError):
        return False
    try:
        if processes.launching(info, now) or (info.get("pid") is not None and processes.alive(info)):
            return False
        if info.get("run_token") is None:       # a handle from before run tokens
            return info.get("pid") is None or processes.old_processes_alive() is False
        return not processes.owned_left(info)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def legacy_runs(loaded, repository, entries, homes):
    """`[(handle, home, record name)]` of the legacy runs the `started` entries name, in order; `homes[kind]` is the state folder of the
    runs of that kind on this machine (a kind with none is not observed here)."""
    if not isolation.required(loaded, repository):
        return []
    found = {}
    for entry in entries:
        handle = entry.get("handle")
        if "started" not in entry or not isinstance(handle, str) or not handle or entry.get("isolation", "none") != "none":
            continue
        kind = entry.get("runs") or ("command" if entry["started"] == "checks" else "agent")
        state = homes.get(kind)
        if state is not None and (Path(state) / handle).is_dir():
            found[handle] = (handle, Path(state) / handle, FILES[kind])
    return list(found.values())


def sweep(engine, reference, entries, homes, now=None) -> list[str]:
    """Register the legacy runs of `reference` that are not, and settle those that are confirmed stopped. The reasons of the runs
    that could not be registered (they hold the repository's writes here); empty when none."""
    writer = getattr(engine, "writer", None)
    if writer is None:
        return []
    repository, reasons = engine.repository, []
    now = time.time() if now is None else now
    for handle, home, name in legacy_runs(engine.loaded, repository, entries, homes):
        if (home / SETTLED).exists():
            continue
        id = op_id(reference, handle)
        done = stopped(home, name, now)      # read outside any lock; a stopped tree does not start again
        if not (home / REGISTERED).exists():
            generation = context.generation_of(reference)
            if generation == context.NO_GENERATION and not _local(writer):
                if done:        # nothing runs and nothing was registered: there is nothing to hold or to settle
                    (home / SETTLED).touch()
                    _note(repository, id, None)
                    continue
                reason = f"no lease of {reference} to register run {handle} at"
                _note(repository, id, reason)
                reasons.append(reason)
                continue
            try:
                granted = isinstance(writer.admit(op_of(repository, reference, handle, generation), reference), ledger.Granted)
            except (OSError, ValueError, ledger.LedgerError):
                granted = False
            if not granted:
                reason = f"run {handle} is not registered with the writer"       # held or refused: asked again next time
                reasons.append(reason)
                _note(repository, id, reason)
                continue
            (home / REGISTERED).write_text(json.dumps({"id": id, "repository": repository}))
        _note(repository, id, None)
        if done:
            try:
                writer.settle(repository, id, "done", None)
            except (OSError, ValueError, ledger.LedgerError):
                continue        # still open: settled the next time
            (home / SETTLED).touch()
    return reasons


def settle_open(engine, homes, now=None) -> None:
    """Settle the legacy operations registered here for runs that are confirmed stopped, whatever became of the round that started
    them: no journal is read. On this machine's ledger the open operations name the handle; for another writer the marker left in
    the handle's folder at registration names the operation and its repository."""
    writer = getattr(engine, "writer", None)
    if writer is None:
        return
    now = time.time() if now is None else now
    if _local(writer):
        for found in ledger.open_ops(engine.state, engine.repository):
            if not found.legacy or not found.op.id.startswith("legacy:"):
                continue
            handle = found.op.detail.get("handle")
            for kind, state in homes.items():
                home = Path(state) / handle if isinstance(handle, str) and handle else None
                if home is not None and home.is_dir() and stopped(home, FILES[kind], now):
                    ledger.settle(engine.state, engine.repository, found.op.id, "done", None)
                    (home / SETTLED).touch()
                    break
        return
    _clear_unproven(engine.repository, homes, now)
    for kind, state in homes.items():
        try:
            folders = [one for one in Path(state).iterdir() if (one / REGISTERED).is_file() and not (one / SETTLED).exists()]
        except OSError:
            continue
        for home in folders:
            try:
                mark = json.loads((home / REGISTERED).read_text())
                id = mark["id"]
                if mark["repository"] != engine.repository or not isinstance(id, str) or not id.startswith("legacy:"):
                    continue
                if stopped(home, FILES[kind], now):
                    writer.settle(engine.repository, id, "done", None)
                    (home / SETTLED).touch()
            except (OSError, ValueError, KeyError, TypeError, ledger.LedgerError):
                continue        # still open: settled the next time


def _clear_unproven(repository, homes, now):
    """Drop the unproven notes of the runs confirmed stopped, whatever became of the round that noted them. A handle with a folder
    is cleared only when its tree is confirmed stopped (otherwise the hold stays); a handle with no folder anywhere never ran."""
    for id in unproven(repository):
        handle = id.rsplit(":", 1)[-1]
        found = [(kind, Path(state) / handle) for kind, state in homes.items() if (Path(state) / handle).is_dir()]
        if not found:
            _note(repository, id, None)
            continue
        if all(stopped(home, FILES[kind], now) for kind, home in found):
            for _, home in found:
                if not (home / REGISTERED).exists():
                    try:
                        (home / SETTLED).touch()
                    except OSError:
                        pass
            _note(repository, id, None)


def _local(writer):
    from .gate import LocalWriter
    return isinstance(writer, LocalWriter)
