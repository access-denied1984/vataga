"""The settings the hub sends to its runners (C3): the non-own leaves of the hub's machine layer and of each repository layer."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

from .. import machine_file, settings

FLEET_FILE = "fleet.toml"
FOLDER = "fleet"
FORMER = "former-hub-"      # `fleet/former-hub-<UTC stamp>.toml`: what a demoted hub decided, kept for the owner; never removed by `write`


def leaves(loaded, layer):
    """`(segments, value)` of the leaves `layer` set that are not own (the hub's to decide), sorted by path."""
    found = []
    for path in sorted(loaded.history):
        segments = loaded.segments[path]
        if settings._is_own(segments):
            continue
        mine = [value for held, value in loaded.history[path] if held == layer]
        if mine:
            found.append((segments, mine[-1]))
    return found


def layer_text(loaded, layer):
    """The leaves `layer` set that are not own, as TOML dotted-key lines, sorted by path."""
    return "".join(f"{settings.toml_key(segments)} = {machine_file.toml_value(value)}\n" for segments, value in leaves(loaded, layer))


def render(loaded_by_repo) -> dict[str, str]:
    """`""` is the machine layer, each repository name its repository layer; `loaded_by_repo` maps a repository to its loaded settings."""
    if not loaded_by_repo:
        return {}
    found = {"": layer_text(next(iter(loaded_by_repo.values())), settings.MACHINE)}
    for repository, loaded in loaded_by_repo.items():
        if repository:
            found[repository] = layer_text(loaded, settings.REPOSITORY)
    return found


def sha(keys) -> str:
    return hashlib.sha256(json.dumps(keys, sort_keys=True).encode("utf-8")).hexdigest()


def file_of(machine_folder, name):
    root = Path(machine_folder)
    return root / FLEET_FILE if name == "" else settings.fleet_repository_file(root, name)


def put(file, text):
    if file.is_file() and file.read_text(encoding="utf-8") == text:
        return False
    file.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=file.parent, prefix=f".{file.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, file)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return True


def write(machine_folder, keys) -> bool:
    """Write `fleet.toml` and `fleet/<repository>.toml` atomically and remove the files of repositories no longer sent;
    True when anything changed."""
    changed = False
    wanted = {file_of(machine_folder, name) for name in keys}
    for name, text in keys.items():
        changed = put(file_of(machine_folder, name), text) or changed
    for root in (Path(machine_folder) / FOLDER, Path(machine_folder) / ".fleet-repositories"):
        if root.is_dir():
            for file in sorted(root.rglob("*.toml")):
                if file not in wanted and not (root.name == FOLDER and file.parent == root and settings.former_hub_archive(file.name)):
                    file.unlink()
                    changed = True
            for folder in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
                if not any(folder.iterdir()):
                    folder.rmdir()
    return changed


def set_aside(machine_folder, loaded, moment):
    """Write the hub-only leaves of the machine layer into `fleet/former-hub-<UTC stamp>.toml`, never over an earlier file;
    return the segments written and the file."""
    found = leaves(loaded, settings.MACHINE)
    root = Path(machine_folder) / FOLDER
    root.mkdir(parents=True, exist_ok=True)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    text = "".join(f"{settings.toml_key(segments)} = {machine_file.toml_value(value)}\n" for segments, value in found)
    for number in range(1000):
        file = root / f"{FORMER}{stamp}{'' if number == 0 else f'-{number}'}.toml"
        try:
            handle = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        return [segments for segments, _ in found], file
    raise FileExistsError(f"too many files of {stamp} in {root}")
