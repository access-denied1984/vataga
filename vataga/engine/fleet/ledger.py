"""The provider ledger (H11, C14): one window per account across machines.

The hub keeps what its runners send in `<state>/fleet/readings.jsonl`, a line of `providers.jsonl` plus the `machine`
that sent it; its own readings stay in its `providers.jsonl`. A runner keeps the hub's last answer in
`<state>/fleet/ledger.json`.
"""
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from .. import providers
from . import store

READINGS = "readings.jsonl"       # under <state>/fleet/, on the hub
LEDGER = "ledger.json"            # under <state>/fleet/, on a runner


def moment(text):
    """The time of an ISO text that names its offset; None for anything else."""
    try:
        found = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _valid(line):
    """Whether `line` holds what the readers of a reading need."""
    if not isinstance(line, dict):
        return False
    resets = ("five_hour_resets", "week_resets")
    return (isinstance(line.get("provider"), str) and bool(line["provider"])
            and isinstance(line.get("account", ""), str)
            and moment(line.get("at")) is not None
            and _number(line.get("five_hour")) and _number(line.get("week"))
            and all(key in line and (line[key] is None or moment(line[key]) is not None) for key in resets)
            and isinstance(line.get("credits", {}), dict))


def received(state):
    """Every line the hub holds from its runners."""
    return [line for line in providers._lines(store.folder(state) / READINGS) if isinstance(line, dict)]


def held(state):
    """The lines of the hub's last answer, as a runner keeps them."""
    try:
        found = store.read(store.folder(state), LEDGER, {})
    except ValueError:
        return []
    latest = found.get("latest") if isinstance(found, dict) else None
    return [line for line in latest.values() if _valid(line)] if isinstance(latest, dict) else []


def ingest(state, machine: str, lines: list, keep_days: int) -> str | None:
    """Store the valid `lines` of `machine`, each `(machine, provider, at)` once, cut by `keep_days`.
    Returns the newest stored `at` of that machine; None when nothing of it is stored."""
    cut = providers.now() - timedelta(days=keep_days)
    with store.locked(state) as folder:
        before = received(state)
        kept = [line for line in before if _valid(line) and moment(line["at"]) >= cut]
        seen = {(line.get("machine"), line["provider"], line["at"]) for line in kept}
        added = False
        for line in lines if isinstance(lines, list) else []:
            if not _valid(line) or moment(line["at"]) < cut or (machine, line["provider"], line["at"]) in seen:
                continue
            seen.add((machine, line["provider"], line["at"]))
            kept.append({**line, "machine": machine})
            added = True
        if added or len(kept) != len(before):
            _replace(folder / READINGS, "".join(json.dumps(line) + "\n" for line in kept))
        mine = [line["at"] for line in kept if line.get("machine") == machine]
    return max(mine, key=moment, default=None)


def _replace(path: Path, text):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        temporary.write(text)
        temporary.flush()
        os.fsync(temporary.fileno())
    os.replace(temporary.name, path)


def latest(state, loaded) -> dict[str, dict]:
    """`{account: line}`: the newest `at` of each account among the hub's own readings and its runners'."""
    own = providers._recorded(state)
    return providers.newest(received(state) + own, providers.account_key)


def of_machine(state, machine: str, own: bool) -> dict[str, dict]:
    """`{provider: line}`: the newest line of `machine` per provider; `own`: it is this machine, read its own file."""
    lines = ([{**line, "machine": machine} for line in providers._recorded(state)] if own else
             [line for line in received(state) if line.get("machine") == machine])
    return providers.newest(lines, lambda line: line.get("provider"))
