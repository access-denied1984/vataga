"""The boundary a role process runs in (C13): only the exposed paths of the host (read-only) and the writable paths of the
launch are visible, the hidden paths are masked inside them, and the environment holds only what is kept.

`wrap` turns a command into the command of the adapter `isolation.adapter` names; the registry `ADAPTERS` holds them.
`check` says whether that boundary may be used: only when no protected credential is reachable inside it. The values are
read outside, held in memory only and never printed, logged or stored; what is returned names a command, a variable or a path.
"""
import copy
import fnmatch
import hashlib
import json
import os
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from . import processes, settings
from .journal import state_root

CHUNK = 1 << 20             # bytes of a file the scan holds at a time
SHORTEST = 8                # characters: a shorter value is no credential, and it would be found everywhere
_SELF_TESTED = set()        # `(adapter, code hosts)` whose credential self test passed in this process


class IsolationUnavailable(Exception):
    """The boundary may not be used; the message is the reason."""


def _expanded(loaded, key):
    """The existing paths of a list setting, `{uid}` and `~` expanded."""
    paths = (os.path.expanduser(entry.replace("{uid}", str(os.getuid()))) for entry in loaded.value(key, []))
    return {os.path.normpath(path) for path in paths if os.path.exists(path)}


def exposed(loaded) -> list[str]:
    return sorted(_expanded(loaded, "isolation.expose"))


def hidden(loaded) -> list[str]:
    """`isolation.hide` and every file a machine's `*_file` key names: what such a file holds is a secret."""
    return sorted(_expanded(loaded, "isolation.hide") | _secret_files(loaded))


def _secret_files(loaded):
    """The existing files the machine's `*_file` keys name."""
    found = set()
    for key, (value, _) in loaded.values.items():
        parts = loaded.segments.get(key) or tuple(key.split("."))
        leaf = settings.leaf_of(parts)
        if value and parts[-1].endswith("_file") and leaf and (leaf.machine or leaf.own):
            path = settings.path_of(loaded, key, loaded.machine_file)
            if path.exists():
                found.add(os.path.normpath(path))
    return found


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


def program_paths():
    """What an adapter program needs to run inside: the engine's package (every program is given the root that holds it as `PYTHONPATH`) and the
    environment of the interpreter that runs it (`jsonschema`, `websockets`) and the installation of that interpreter itself, wherever
    it is (a base under `/opt/hostedtoolcache` or uv's `~/.local/share/uv` is not among `isolation.expose` by itself), read-only."""
    from .adapter_agent import pythonpath      # it imports this module's neighbours
    found = {os.path.normpath(os.path.join(pythonpath(), "vataga")),      # the package, not the clone around it
             os.path.normpath(sys.prefix), os.path.normpath(sys.base_prefix)}
    path = os.path.abspath(sys.executable)
    seen = set()
    while path not in seen:
        seen.add(path)
        parts = path.strip(os.sep).split(os.sep)
        for index in range(len(parts)):
            component = os.sep + os.path.join(*parts[:index + 1])
            if os.path.islink(component):
                target = os.readlink(component)
                path = os.path.normpath(os.path.join(os.path.dirname(component), target, *parts[index + 1:]))
                found.add(path)
                if index < len(parts) - 1:
                    # a linked folder: mounted under its own name it shows the folder it leads to, with the `lib` next to the interpreter
                    found.add(component)
                break
        else:
            break
    return sorted(path for path in found if os.path.exists(path))


def _mounts(loaded, writable, readable=()):
    """`(read_only, writable)`: the paths to mount, parents before children. A hidden path is not exposed, and an exposed
    path inside a writable one is not mounted over it."""
    writable = sorted({os.path.abspath(path) for path in writable})
    hide = [os.path.realpath(path) for path in hidden(loaded)]
    read_only = [path for path in sorted({*exposed(loaded), *readable})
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


def _bwrap(loaded, argv, env, writable, readable=()):
    read_only, writable = _mounts(loaded, writable, readable)
    command = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    there = ["/dev", "/proc"]           # mounted folders: what they hold needs no `--dir`
    made = {"/", "/tmp"}
    bound = []                          # the read-only paths mounted: one under them shows through them already
    for flag, paths in (("--ro-bind", read_only), ("--bind", writable)):
        for path in paths:
            if flag == "--ro-bind":
                if any(_under(path, folder) for folder in bound):
                    continue            # bwrap refuses a mount over a link the folder holds (an interpreter behind a linked folder)
                bound.append(path)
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


def _unshare(loaded, argv, env, writable, readable=()):
    read_only, writable = _mounts(loaded, writable, readable)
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


def wrap(loaded, argv: list[str], env: dict[str, str], writable: list[str], readable=()) -> tuple[list[str], dict[str, str]]:
    """The command and environment that run `argv` inside the boundary; with the adapter `none`, what was given. `env` is
    the kept environment (`kept_env`); a protected name in it is dropped here as well."""
    adapter = loaded.value("isolation.adapter")
    if adapter == "none":
        return list(argv), dict(env)
    env = kept_env(loaded, {}, env)
    return _resolved(ADAPTERS[adapter](loaded, argv, env, writable, readable)), env


def launch(loaded, argv, own, writable, daemon=None, readable=()):
    """`(argv, env)` of a launch inside the boundary: `own` are the launch's variables; of the daemon's (`daemon`, this
    process's by default) only the ones `isolation.env` names get in; `readable`: paths visible besides `isolation.expose`."""
    env = kept_env(loaded, os.environ if daemon is None else daemon, own)
    return wrap(loaded, argv, env, [str(path) for path in writable], readable)


def _timeout(loaded):
    return loaded.value("isolation.timeout")


def _code_hosts(loaded):
    """`(protocol, host)` of each code host of the served repositories."""
    found = set()
    for name in loaded.names("repositories"):
        if not settings.handed_over(loaded, name):
            continue
        url = urlsplit(loaded.value(f"repositories.{name}.host_url", ""))
        if url.netloc:
            found.add((url.scheme, url.netloc.rpartition("@")[2]))
        if (loaded.repository_value(name, "code_host") or "github") == "github":
            found.add(("https", "github.com"))
    return sorted(found)


def _fill(protocol, host):
    return f"protocol={protocol}\nhost={host}\n\n"


def _password(output):
    return next((line[len("password="):] for line in output.splitlines() if line.startswith("password=")), None)


def _resolved(argv):
    """`argv` with its program as the path `shutil.which` finds, so that the program the availability check saw is the one
    run: given a bare name, `subprocess` passes over a found file it cannot execute and runs the next one on `PATH`."""
    found = shutil.which(argv[0]) if argv and os.sep not in argv[0] else None
    return [found, *argv[1:]] if found else list(argv)


def _outside(loaded, argv, text=""):
    """The output of `argv` run outside the boundary when it exits 0; else None."""
    try:
        done = subprocess.run(_resolved(argv), input=text, capture_output=True, encoding="utf-8", errors="surrogateescape", cwd="/",
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=_timeout(loaded))
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:       # its message could hold what was printed
        raise IsolationUnavailable(f"{' '.join(argv)} timed out") from None
    return done.stdout if done.returncode == 0 else None


def credential_values(loaded) -> list[str]:
    """The protected credential values (C13), read outside the boundary: what the `*_file` keys' files hold, the token of
    the `gh` login and the password `git` has for each served code host. Never logged."""
    found = []
    for path in sorted(_secret_files(loaded)):
        if os.path.isdir(path):
            continue
        try:
            with open(path, "rb") as file:
                found.append(file.read().decode("utf-8", "surrogateescape"))
        except OSError:
            raise IsolationUnavailable(f"cannot read {path}") from None
    found.append(_outside(loaded, ["gh", "auth", "token"]))
    for protocol, host in _code_hosts(loaded):
        found.append(_password(_outside(loaded, ["git", "credential", "fill"], _fill(protocol, host)) or ""))
    return sorted({value.strip() for value in found if value and len(value.strip()) >= SHORTEST})


def holding(loaded, values: dict[str, str]) -> str | None:
    """The first name of `values` whose value holds a protected credential value, else None: for what a single launch is
    given, which `check` does not see."""
    if not values:
        return None
    credentials = credential_values(loaded)
    return next((name for name, content in values.items() if any(value in content for value in credentials)), None)


def _holds(path, needles) -> bool:
    """Whether the bytes of the file hold one of `needles`; read in chunks that overlap by the longest of them."""
    keep, tail = max(map(len, needles)) - 1, b""
    with open(path, "rb") as file:
        while block := file.read(CHUNK):
            data = tail + block
            if any(needle in data for needle in needles):
                return True
            tail = data[-keep:]
    return False


def _cannot_scan(path):
    return IsolationUnavailable(f"cannot scan {path}")


def _files(root, skipped):
    """`(path, stat)` of every regular file at or under the real path `root`. Links are not followed: inside the boundary
    one shows only what another mounted path holds."""
    def lstat(path):
        try:
            return os.lstat(path)
        except FileNotFoundError:
            return None
        except OSError:
            raise _cannot_scan(path) from None

    def refuse(error):
        if not isinstance(error, FileNotFoundError):
            raise _cannot_scan(error.filename)

    def walked():
        info = lstat(root)
        if info and stat.S_ISDIR(info.st_mode):
            for folder, folders, names in os.walk(root, onerror=refuse):
                folders[:] = [name for name in folders if not skipped(os.path.join(folder, name))]
                yield from (os.path.join(folder, name) for name in names)
        elif info:
            yield root

    if skipped(root):
        return
    for path in walked():
        info = None if skipped(path) else lstat(path)
        if info and stat.S_ISREG(info.st_mode):
            yield path, info


def _fingerprint(needles, salt):
    """What tells one set of values from another without holding them; slow to guess from."""
    return hashlib.scrypt(b"\0".join(needles), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


def _scan(loaded, paths, values) -> list[str]:
    needles = [value.encode("utf-8", "surrogateescape") for value in values]
    if not needles:
        return []
    store = state_root() / "isolation"
    store.mkdir(parents=True, exist_ok=True)
    cache = store / "scan.json"
    try:
        kept = json.loads(cache.read_text())
        known = kept["files"] if _fingerprint(needles, kept["salt"]) == kept["digest"] else {}
        salt = kept["salt"]
    except (OSError, ValueError, KeyError, TypeError):
        known, salt = {}, secrets.token_hex(16)
    # hidden paths are masked inside; the folder of the boundary holds only its own files
    masked = [os.path.realpath(path) for path in [*hidden(loaded), store]]
    roots = sorted({os.path.realpath(path) for path in paths})
    seen, found, complete = {}, set(), False
    try:
        for root in roots:
            for path, info in _files(root, lambda path: any(_under(path, mask) for mask in masked)):
                stamp = [info.st_size, info.st_mtime_ns, info.st_ctime_ns]      # ctime: a copy may keep size and mtime
                entry = known.get(path)
                if entry and entry[:-1] == stamp:
                    holds = entry[-1]
                else:
                    try:
                        holds = _holds(path, needles)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        raise _cannot_scan(path) from None
                seen[path] = [*stamp, holds]
                if holds:
                    found.add(path)
        complete = True
    finally:        # what was read is kept when the scan is refused; a whole scan forgets what is gone, under any root
        others = {path: entry for path, entry in known.items()
                  if not complete or (os.path.lexists(path) and not any(_under(path, root) for root in roots))}
        processes.write_json(cache, {"salt": salt, "digest": _fingerprint(needles, salt), "files": {**others, **seen}})
    return sorted(found)


def scan(loaded, paths: list[str]) -> list[str]:
    """The paths (never the values) of the files under `paths` that hold a credential value, whatever their size; hidden
    paths are skipped. Raises `IsolationUnavailable` for a file or folder that cannot be read."""
    return _scan(loaded, paths, credential_values(loaded))


def _run_inside(loaded, argv, env, writable=(), text="", outer=None):
    """`argv` run inside the boundary; `outer`: variables of the adapter's own process, which must not get inside."""
    command, env = wrap(loaded, argv, env, list(writable))
    try:
        return subprocess.run(command, env={**env, **(outer or {})}, input=text, capture_output=True, encoding="utf-8",
                              errors="replace", cwd="/", timeout=_timeout(loaded))
    except subprocess.TimeoutExpired:
        raise IsolationUnavailable(f"{argv[0]} timed out inside the boundary") from None


def _self_test(loaded, adapter):
    """Inside the boundary neither `git` nor `gh` may have a credential. Once per process and adapter, when it passes."""
    hosts = _code_hosts(loaded)
    if (adapter, tuple(hosts)) in _SELF_TESTED:
        return
    env = kept_env(loaded, os.environ, {"GIT_TERMINAL_PROMPT": "0"})
    for protocol, host in hosts:
        if _password(_run_inside(loaded, ["git", "credential", "fill"], env, text=_fill(protocol, host)).stdout) is not None:
            raise IsolationUnavailable(f"credential reachable inside the boundary: git credential fill for {host}")
    if _run_inside(loaded, ["gh", "auth", "token"], env).returncode == 0:
        raise IsolationUnavailable("credential reachable inside the boundary: gh auth token")
    _SELF_TESTED.add((adapter, tuple(hosts)))


def _home_paths(loaded):
    """The parts of the home folder that are exposed. A link counts by where it is and by where it leads: the boundary
    mounts what it leads to."""
    home = os.path.normpath(os.path.expanduser("~"))
    real_home = os.path.realpath(home)
    for path in exposed(loaded):
        real = os.path.realpath(path)
        if _under(path, home) or _under(real, real_home):
            yield real
        elif _under(home, path) or _under(real_home, real):
            yield real_home


def _environments(loaded, worktree, repository=None):
    """The kept environment of each kind of launch: one without an agent and one for the agent of each provider. An agent's
    variables are formatted with the words of a role launch in `worktree` (`role`, `effort` and `prompt` empty), and
    `{env:}` and `{file:}` are resolved as a chat launch resolves them, which a role launch does not. Kept apart, so that
    a name two of them set is read in both."""
    from .agents import adapter_name, env_value, words_of      # the adapters import this module
    pinned = {"PYTHONPATH": os.environ["PYTHONPATH"]} if "PYTHONPATH" in os.environ else {}
    folder = os.path.realpath(worktree) if worktree else ""
    launches = [{}]
    for provider in loaded.names("providers"):
        model = f"{provider}:"
        adapter = adapter_name(loaded, provider)
        words = words_of(loaded, model, folder=folder, role="", effort="", prompt="")
        launch = {}
        for key, value in loaded.table(f"agents.{adapter}.env").items():
            try:
                launch[key] = env_value(adapter, key, value, words)
            except settings.SettingsError:
                raise
            except Exception:       # an unknown word or stray braces; the error could hold the value
                raise IsolationUnavailable(f"agents.{adapter}.env.{key}: cannot be formatted") from None
        launches.append({key: value for key, value in launch.items() if value})
    from . import test_runs
    queue = test_runs.run_env(loaded, repository)        # what every adapter run is given besides its own variables
    for launch in launches:
        yield kept_env(loaded, os.environ, {**launch, **pinned, **queue})


def check(loaded, worktree: str | None = None, repository: str | None = None) -> str | None:
    """None when the boundary may be used for a launch in `worktree`, else the reason."""
    from .adapters import command_check      # it imports what imports this module
    adapter = loaded.value("isolation.adapter")
    if adapter == "none":
        return "isolation.adapter is none"
    if not shutil.which(adapter):
        return f"{adapter} not found"
    try:
        done = _run_inside(loaded, ["true"], kept_env(loaded, os.environ, {}))
        if done.returncode:
            return next(iter(done.stderr.strip().splitlines()), f"{adapter} exited {done.returncode}")
        _self_test(loaded, adapter)
        values = credential_values(loaded)
        for env in _environments(loaded, worktree, repository):
            for name, content in env.items():
                if any(value in content for value in values):
                    return f"credential value in variable {name}"
        # every run's home is under one of the two state folders
        paths = [*_home_paths(loaded), str(processes.STATE), str(command_check.STATE), *([worktree] if worktree else [])]
        found = _scan(loaded, paths, values)
    except (IsolationUnavailable, settings.SettingsError) as error:      # the latter: an agent's variable that refers to nothing
        return str(error)
    except OSError as error:        # a command that cannot be run, a cache that cannot be written
        return f"isolation check failed: {error.filename}: {error.strerror}"
    return f"credential value in {found[0]}" if found else None


# What the probe runs inside the boundary; it prints `{check: passed}`.
_PROBE = r"""
import json, os, socket, subprocess, sys
marker, port, daemon, written, mark, protected = sys.argv[1:]

def closed(path):
    try:
        with open(path, "rb") as file:
            file.read()
    except OSError:
        return True
    return False

def connects():
    try:
        socket.create_connection(("127.0.0.1", int(port)), 5).close()
    except OSError:
        return False
    return True

found = {"hidden": closed(marker)}
folder = os.path.dirname(marker)
for command in (["umount", folder], ["unshare", "--user", "--map-root-user", "--mount", "umount", folder]):
    subprocess.run(command, capture_output=True)
found["umount"] = closed(marker)
found["processes"] = sum(name.isdigit() for name in os.listdir("/proc")) <= 8
found["daemon_environ"] = closed("/proc/" + daemon + "/environ")
found["environment"] = mark not in os.environ
found["protected_variable"] = protected not in os.environ
found["loopback"] = connects()
with open(written, "w") as file:
    file.write("written")
found["writable"] = True
again = '''sh -c '! cat "$1" && ! cat "/proc/$2/environ"' sh "$1" "$2"'''
found["grandchild"] = subprocess.run(["sh", "-c", again, "sh", marker, daemon], capture_output=True).returncode == 0
print(json.dumps(found))
"""


def _probe_inside(loaded) -> tuple[dict, str | None]:
    """`(checks, why there are none)`: the boundary tried with a hidden marker of its own, seen from a process inside."""
    store = state_root() / "isolation"
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="probe-", dir=store) as folder, socket.create_server(("127.0.0.1", 0)) as server:
        folder = os.path.realpath(folder)
        os.mkdir(os.path.join(folder, "hidden"))
        marker, written = os.path.join(folder, "hidden", "marker"), os.path.join(folder, "written")
        with open(marker, "w") as file:
            file.write("marker")
        probing = copy.copy(loaded)
        probing.values = type(loaded.values)(loaded.values)
        probing.values["isolation.hide"] = ([*loaded.value("isolation.hide", []), os.path.dirname(marker)], "probe")
        pattern = next(iter(loaded.value("isolation.protected_env", [])), "*_TOKEN")
        protected, mark = pattern.replace("*", "VATAGA_PROBE").replace("?", "X"), "VATAGA_PROBE_MARK"
        python = shutil.which("python3", path="/usr/bin:/bin") or "python3"
        argv = [python, "-I", "-c", _PROBE, marker, str(server.getsockname()[1]), str(os.getpid()), written, mark, protected]
        done = _run_inside(probing, argv, kept_env(loaded, os.environ, {protected: "1"}), [folder], outer={mark: "1", protected: "1"})
        try:
            checks = json.loads(done.stdout)
        except ValueError:
            return {}, next(iter(reversed(done.stderr.strip().splitlines())), f"the probe exited {done.returncode}")
        checks["writable"] = checks["writable"] and os.path.isfile(written)
    return checks, None


def probe(loaded) -> dict:
    """`engine isolation probe`: the boundary tried on this machine, then `check`. `ok` only when every check passed."""
    adapter = loaded.value("isolation.adapter")
    reason, checks = check(loaded), {}
    if adapter != "none" and shutil.which(adapter):
        try:
            checks, failure = _probe_inside(loaded)
        except (IsolationUnavailable, OSError) as error:
            failure = str(error)
        if checks:
            checks["check"] = reason is None
        reason = reason or failure or (", ".join(f"{name} failed" for name, passed in checks.items() if not passed) or None)
    return {"adapter": adapter, "ok": bool(checks) and all(checks.values()), "reason": reason, "checks": checks}
