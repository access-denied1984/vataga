"""The boundary a role process runs in (C13): only the exposed paths of the host (read-only) and the writable paths of the
launch are visible, the hidden paths are masked inside them, and the environment holds only what is kept.

`wrap` turns a command into the command of the adapter `isolation.adapter` names; the registry `ADAPTERS` holds them.
"""
import fnmatch
import os
import shlex

from . import settings
from .journal import state_root


def _expanded(loaded, key):
    """The existing paths of a list setting, `{uid}` and `~` expanded."""
    paths = (os.path.expanduser(entry.replace("{uid}", str(os.getuid()))) for entry in loaded.value(key, []))
    return {os.path.normpath(path) for path in paths if os.path.exists(path)}


def exposed(loaded) -> list[str]:
    return sorted(_expanded(loaded, "isolation.expose"))


def hidden(loaded) -> list[str]:
    """`isolation.hide` and every file a machine's `*_file` key names: what such a file holds is a secret."""
    found = _expanded(loaded, "isolation.hide")
    for key, (value, _) in loaded.values.items():
        parts = loaded.segments.get(key) or tuple(key.split("."))
        leaf = settings.leaf_of(parts)
        if value and parts[-1].endswith("_file") and leaf and (leaf.machine or leaf.own):
            path = settings.path_of(loaded, key, loaded.machine_file)
            if path.exists():
                found.add(os.path.normpath(path))
    return sorted(found)


def kept_env(loaded, env, launch: dict[str, str]) -> dict[str, str]:
    """The variables of `env` that `isolation.env` names and the launch's own, without any that `isolation.protected_env` matches."""
    found = {name: env[name] for name in loaded.value("isolation.env", []) if name in env}
    found.update(launch)
    protected = loaded.value("isolation.protected_env", [])
    return {name: value for name, value in sorted(found.items())
            if not any(fnmatch.fnmatchcase(name, pattern) for pattern in protected)}


def required(loaded, repository: str) -> bool:
    """Whether a run of `repository` must be inside the boundary."""
    return (loaded.value("isolation.require") == "all"
            or len(set(loaded.value(f"repositories.{repository}.machines", []))) > 1)


def _under(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _mounts(loaded, writable):
    """`(read_only, writable)`: the paths to mount, parents before children. A hidden path is not exposed, and an exposed
    path inside a writable one is not mounted over it."""
    writable = sorted({os.path.abspath(path) for path in writable})
    hide = [os.path.realpath(path) for path in hidden(loaded)]
    read_only = [path for path in exposed(loaded)
                 if not any(_under(path, folder) for folder in writable)
                 and not any(_under(os.path.realpath(path), mask) for mask in hide)]
    return read_only, writable


def _masks(loaded, mounts):
    """Where the hidden paths show up inside `mounts`, whatever name leads to them. Links are followed: a mask goes on the
    file itself, in every mounted folder that holds it."""
    found = set()
    for path in hidden(loaded):
        real = os.path.realpath(path)
        for mount in mounts:
            source = os.path.realpath(mount)
            if _under(real, source) and not (mount == "/dev" and _under(real, "/dev/shm")):     # `unshare`: a fresh one
                found.add(os.path.normpath(os.path.join(mount, os.path.relpath(real, source))))
    # what a masked folder holds is gone with it
    return sorted(path for path in found if not any(other != path and _under(path, other) for other in found))


def _bwrap(loaded, argv, env, writable):
    read_only, writable = _mounts(loaded, writable)
    command = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    there = ["/dev", "/proc"]           # mounted folders: what they hold needs no `--dir`
    made = {"/", "/tmp"}
    for flag, paths in (("--ro-bind", read_only), ("--bind", writable)):
        for path in paths:
            parts = path.split("/")
            for parent in ("/".join(parts[:end]) for end in range(2, len(parts))):
                if parent not in made and not any(_under(parent, folder) for folder in there):
                    command += ["--dir", parent]
                    made.add(parent)
            command += [flag, path, path]
            there.append(path)
    for path in _masks(loaded, read_only + writable):
        command += ["--tmpfs", path] if os.path.isdir(path) else ["--ro-bind", "/dev/null", path]
    command.append("--clearenv")
    for name, value in env.items():
        command += ["--setenv", name, value]
    return [*command, "--", *argv]


# `mount -o remount,ro,bind` changes one mount, so every mount under a recursive bind is remounted.
_READ_ONLY = ('ro() { mounts=$(findmnt -Rnlo TARGET "$1"); printf \'%s\\n\' "$mounts" | '
              'while IFS= read -r m; do mount -o remount,ro,bind "$m"; done; }')


def _inside(path):
    return '"$root"' + shlex.quote(path)


def _bind(path):
    """The lines that mount the host's `path` at the same place of the new root."""
    target = _inside(path)
    if os.path.isdir(path):
        make = [f"mkdir -p {target}"]
    else:
        make = [f"mkdir -p {_inside(os.path.dirname(path))}", f"[ -e {target} ] || : > {target}"]
    return [*make, f"mount --rbind {shlex.quote(path)} {target}"]


def _unshare(loaded, argv, env, writable):
    read_only, writable = _mounts(loaded, writable)
    # One mount namespace per launch: the launches of one daemon share the folder, never what is mounted on it.
    root = str(state_root() / "isolation" / f"root-{os.getpid()}")
    lines = ["set -eu",
             "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
             "cwd=$PWD",
             f"root={shlex.quote(root)}",
             'mkdir -p "$root"',
             'mount -t tmpfs -o mode=0755 tmpfs "$root"',
             # or a bind of a folder that holds the state folder would copy the new root, without the masks, into itself
             'mount --make-unbindable "$root"',
             'mkdir "$root/tmp" "$root/dev" "$root/proc"',
             'mount -t tmpfs -o mode=1777 tmpfs "$root/tmp"',
             'mount --rbind /dev "$root/dev"',
             # the host's shared memory holds files of host processes
             'if [ -d "$root/dev/shm" ]; then mount -t tmpfs -o mode=1777 tmpfs "$root/dev/shm"; fi',
             'mount --rbind /proc "$root/proc"',
             _READ_ONLY]
    for path in read_only:
        lines += [*_bind(path), f"ro {_inside(path)}"]
    for path in writable:
        lines += _bind(path)
    for path in _masks(loaded, ["/dev", *read_only, *writable]):
        lines.append(f"mount -t tmpfs tmpfs {_inside(path)}" if os.path.isdir(path) else f"mount --bind /dev/null {_inside(path)}")
    variables = " ".join(shlex.quote(f"{name}={value}") for name, value in env.items())
    lines += ['cd "$root"', "pivot_root . .", "umount -l .", 'cd "$cwd" 2>/dev/null || cd /',
              # the mounts belong to the outer user namespace: from a nested one they cannot be removed
              f"exec unshare --user --map-user={os.getuid()} --map-group={os.getgid()} -- env -i {variables} \"$@\""]
    return ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--mount-proc", "--propagation", "private",
            "--kill-child", "sh", "-c", "\n".join(lines), "sh", *argv]


ADAPTERS = {"bwrap": _bwrap, "unshare": _unshare}


def wrap(loaded, argv: list[str], env: dict[str, str], writable: list[str]) -> tuple[list[str], dict[str, str]]:
    """The command and environment that run `argv` inside the boundary; with the adapter `none`, what was given. `env` is
    the kept environment (`kept_env`); a protected name in it is dropped here as well."""
    adapter = loaded.value("isolation.adapter")
    if adapter == "none":
        return list(argv), dict(env)
    env = kept_env(loaded, {}, env)
    return ADAPTERS[adapter](loaded, argv, env, writable), env
