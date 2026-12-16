"""The providers the machines of the fleet reported (C15) and the file that carries them to every machine (C16)."""
import json
import os
import tempfile
from pathlib import Path

from .. import settings
from . import store

FILE = "fleet-providers.json"


def providers_elsewhere(state, loaded=None) -> dict[str, dict]:
    """`{provider: {"kind", "models", "machines"}}` from the capabilities of every machine the hub knows, online or not."""
    found: dict[str, dict] = {}
    for name, machine in sorted(store.machines(state).items()):
        reported = machine.capabilities.get("providers") if isinstance(machine.capabilities, dict) else None
        for provider, info in sorted((reported if isinstance(reported, dict) else {}).items()):
            if not isinstance(info, dict) or not isinstance(info.get("kind"), str):
                continue
            entry = found.setdefault(provider, {"kind": info["kind"], "models": [], "machines": []})
            entry["models"] += [model for model in info.get("models") or [] if isinstance(model, str) and model not in entry["models"]]
            entry["machines"].append(name)
    if loaded is not None:
        name = settings.machine_name(loaded)
        for provider in loaded.names("providers"):
            kind = loaded.value(f"providers.{provider}.kind")
            if kind is None:
                continue
            entry = found.setdefault(provider, {"kind": kind, "models": [], "machines": []})
            for model in loaded.value(f"providers.{provider}.models") or []:
                if model not in entry["models"]:
                    entry["models"].append(model)
            if name not in entry["machines"]:
                entry["machines"].append(name)
    return found


def file_of(machine_folder) -> Path:
    return Path(machine_folder) / FILE


def valid(found) -> bool:
    return isinstance(found, dict) and all(
        isinstance(name, str) and isinstance(one, dict) and isinstance(one.get("kind"), str)
        and isinstance(one.get("models"), list) and isinstance(one.get("machines"), list) for name, one in found.items())


def read(machine_folder) -> dict[str, dict]:
    """The map in `<machine_folder>/fleet-providers.json`; empty when there is none or it is not a map of providers."""
    try:
        found = json.loads(file_of(machine_folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if valid(found) else {}


def write(machine_folder, found) -> bool:
    """Write the map when it differs from the file's; whether the file changed."""
    file = file_of(machine_folder)
    text = json.dumps(found, sort_keys=True, indent=1) + "\n"
    try:
        if file.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    file.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=file.parent, prefix=f".{file.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temp, file)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return True
