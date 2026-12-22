"""The supervision of the processes the engine starts apart from itself (an adapter run, a command check): the state folder of a
run, the wrapper that lets it go once it is recorded, the ownership of its processes by their token, their stop, and the scrub
of the files that may hold a live-check value.

The engine keeps nothing in memory, so a new engine reads a run an old one started.
"""
import hashlib
import json
import logging
import os
import secrets
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path


SELF_CGROUP, CGROUP_ROOT = Path("/proc/self/cgroup"), Path("/sys/fs/cgroup")
LOG = logging.getLogger("vataga.processes")
STATE = Path.home() / ".local" / "state" / "vataga" / "agents"
WATCHER_ENV = "VATAGA_WATCHER"  # marks the orphan watcher: a process of the service cgroup that is neither the daemon nor a run
TOKEN_ENV = "VATAGA_RUN"        # the environment key that marks every process of one launch (`run_token`)
FORMAT = 1                          # of `agent.json` and a command run's `run.json`; a folder with none is format 0 (ADR 0004)
LAUNCH_WAIT, LAUNCH_GRACE, STOP_GRACE = 30, 5, 10      # shipped `daemon.launch_wait`, `daemon.launch_grace` and `daemon.stop_grace`
VALUES_MAX = 60000                  # bytes of the stdin payload an adapter's pipe takes before it is read (a pipe holds 64 KiB)
KILLED = ("137", "143")            # the exit codes of a wrapper whose command was killed by SIGKILL or SIGTERM
STOPPED_BY, WATCHER = "stopped_by", "watcher"      # the file of a run's folder that names who stopped it
SCAN_TRIES, SCAN_PAUSE = 6, 0.02     # reads of an unreadable environ, with no progress between them, before a process is called unreadable
SCAN_MAX = 2                        # seconds a scan waits for one process that makes progress and stays unreadable
NOT_STARTED = 125                   # the exit code of a wrapper that saw no `go` file: the command never ran
LEADERS: dict[str, subprocess.Popen] = {}      # the leaders this process started (an adapter run, a command run), by handle: the only children it reaps
LEADERS_LOCK = threading.Lock()


def waiting(directory, launch_wait):
    """The script that waits for `$<directory>/go` (the engine creates it once pid and token are recorded), at most `launch_wait`
    seconds, then exits 125 without running anything."""
    return (f't=$(($(date +%s)+{int(launch_wait)})); until [ -e "${directory}/go" ]; do '
            f'[ "$(date +%s)" -lt "$t" ] || exit {NOT_STARTED}; sleep 0.05; done; ')


class LeftoverUnknown(Exception):
    """A lost run left a process whose owner cannot be told."""


def lost_reason(home):
    """Why the run of the folder `home` was lost: the orphan watcher stopped it (`daemon gone`), else `process gone`."""
    try:
        by = (Path(home) / STOPPED_BY).read_text().strip()
    except OSError:
        by = ""
    return "daemon gone" if by == WATCHER else "process gone"


def exit_code(home):
    """What the wrapper wrote in `<home>/exit`, None when it wrote none."""
    path = Path(home) / "exit"
    return path.read_text().strip() if path.exists() else None


def wrapper(directory, command, launch_wait=LAUNCH_WAIT):
    """The script of a wrapper: it waits as `waiting` says; else it runs `command` and writes its exit code to `exit`."""
    return (waiting(directory, launch_wait) + f'rc=0; {command} || rc=$?; printf %s "$rc" > "${directory}/exit.tmp" && '
            f'mv "${directory}/exit.tmp" "${directory}/exit"')


def capture_command_for(launch_wait):
    """The wrapper of an adapter run: after `go` the adapter takes the place of the shell (same pid and start time), so it is the
    leader, and it writes `exit` itself: a leader gone without `exit` died with the output not captured."""
    return waiting("AGENT_DIR", launch_wait) + 'exec "$@"'


def lead(handle, process):
    """`process` is the leader of the run `handle`: `reap_leaders` (the core) or `reap` (a poll of the run) collects it once it exits."""
    with LEADERS_LOCK:
        LEADERS[handle] = process


def reap(handle):
    """Collect the leader of the run `handle` when it exited (no zombie is left) and drop it; it is not waited for."""
    with LEADERS_LOCK:
        process = LEADERS.get(handle)
        if process is not None and process.poll() is not None:
            del LEADERS[handle]


def reap_leaders() -> list[str]:
    """Poll each leader of `LEADERS`, whichever engine object started it: the handles of those that exited, which are collected and dropped.
    No other child is touched (a `git` or a command of a step keeps its own exit code): never `waitpid(-1)`."""
    with LEADERS_LOCK:
        found = [handle for handle, process in LEADERS.items() if process.poll() is not None]
        for handle in found:
            del LEADERS[handle]
    return found


def write_json(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        json.dump(value, out)
    os.replace(out.name, path)


HIDDEN_FILE = "hidden.json"


def _digest(salt, value):
    return hashlib.sha256((salt + value).encode()).hexdigest()


def write_hidden(home, env):
    """`<home>/hidden.json` (mode 0600): for each name of `env` a salt and sha256(salt + value), so a later reader can tell that a value
    is the one the role was given without the file holding it."""
    found = {}
    for name, value in env.items():
        salt = secrets.token_hex(16)
        found[name] = {"salt": salt, "sha256": _digest(salt, value)}
    path = Path(home) / HIDDEN_FILE
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as out:
        json.dump(found, out)


def hidden_unchanged(home, env):
    """Whether `env` (name -> value now) still holds, for every name `<home>/hidden.json` lists, the value the role was given. No file:
    nothing was given, so nothing changed; a file that cannot be read counts as changed."""
    path = Path(home) / HIDDEN_FILE
    if not path.exists():
        return True
    try:
        given = json.loads(path.read_text())
        return all(name in env and _digest(entry["salt"], env[name]) == entry["sha256"] for name, entry in given.items())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def hidden_covered(home, values):
    """Whether every name `<home>/hidden.json` lists has one of `values` as its value."""
    try:
        given = json.loads((Path(home) / HIDDEN_FILE).read_text())
        return all(any(_digest(entry["salt"], value) == entry["sha256"] for value in values) for entry in given.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def unscrubbed(state):
    """The handles under `state` whose folder holds a `hidden.json` and no `scrubbed`."""
    try:
        return sorted(p.name for p in Path(state).iterdir() if (p / HIDDEN_FILE).exists() and not (p / "scrubbed").exists())
    except OSError:
        return []


def scrub_file(path, values):
    """`path` rewritten atomically with `values` masked (a JSON file as data, any other as text); deleted when `values` is None or the
    file cannot be redacted. A missing file stays missing."""
    from .settings_view import redact_all
    if not path.exists():
        return
    try:
        if values is None:
            raise ValueError
        text = path.read_text(errors="replace")
        if path.suffix == ".json":
            text = json.dumps(redact_all(json.loads(text), values))
        else:
            text = redact_all(text, values)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
            out.write(text)
        os.chmod(out.name, path.stat().st_mode & 0o777)
        os.replace(out.name, path)
    except (OSError, ValueError):
        path.unlink(missing_ok=True)


def process_start(pid):
    """The start time of a process in clock ticks, or None when it is gone or a zombie."""
    fields = _stat_fields(pid)
    return None if fields is None or fields[0] == "Z" else int(fields[19])


def _stat_fields(pid):
    """The fields of /proc/<pid>/stat from the state on (field 3), or None when it cannot be read."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return stat[stat.rindex(")") + 2:].split()    # after the command name, which may hold spaces


def no_memory(pid):
    """Whether a process has released its address space (`vsize`, field 23, is 0): it is exiting, not yet a zombie, and its environ
    is unreadable for as long as the teardown takes."""
    fields = _stat_fields(pid)
    return fields is not None and int(fields[20]) == 0


def progress_of(pid):
    """What changes while a process gets on: its state, its CPU ticks (`utime` + `stime`, fields 14 and 15) and its run time in ns
    (`schedstat`, 0 on a kernel that has none). None when its `stat` cannot be read."""
    fields = _stat_fields(pid)
    if fields is None:
        return None
    try:
        ran = int(Path(f"/proc/{pid}/schedstat").read_text().split()[0])
    except OSError:
        ran = 0
    return fields[0], int(fields[11]) + int(fields[12]), ran


def boot_ticks(epoch):
    """The clock ticks since boot at the wall-clock time `epoch` (start times in /proc are counted from boot)."""
    booted = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines() if line.startswith("btime"))
    return int((epoch - booted) * os.sysconf("SC_CLK_TCK"))


def launch_start(info):
    """When a run's processes began, in boot ticks: its leader's start, else (no pid recorded) the time its run dir was made, less a second."""
    if info.get("started") is not None:
        return info["started"]
    return boot_ticks(info["created"]) - os.sysconf("SC_CLK_TCK") if info.get("created") else None


def _record(home):
    """The record of the run in `home`: an agent's `agent.json`, else a command run's `run.json` (OSError, ValueError as reading it)."""
    try:
        return json.loads((Path(home) / "agent.json").read_text())
    except FileNotFoundError:
        return json.loads((Path(home) / "run.json").read_text())


def _format(info):
    found = info.get("format", 0) if isinstance(info, dict) else 0
    return found if isinstance(found, int) else 0


def read_launch(home) -> dict | None:
    """The record of the run in `home` with its "format", None when a newer release wrote it: such a run is taken as running, is
    never signalled and is never overdue."""
    info = _record(home)
    found = _format(info)
    return None if found > FORMAT else {**info, "format": found}


def launch_info(home) -> dict:
    """What the run in `home` records of its launch, read from any format: `run_token`, `pid` and, when the record has them, `token_env`, `started`
    and `created` (what `stop_run` needs to tell its processes). Empty when the record cannot be read."""
    try:
        info = _record(home)
    except (OSError, ValueError):
        return {}
    if not isinstance(info, dict):
        return {}
    return {key: info[key] for key, kind in (("run_token", str), ("token_env", str), ("pid", int), ("started", int), ("created", (int, float)))
            if isinstance(info.get(key), kind) and not isinstance(info.get(key), bool)}


def launch_identity(home) -> tuple[str | None, int | None]:
    """`(run_token, pid)` of the run in `home`, read from any format: the two keys every format has. The watcher keeps the code of the
    release that started it, so it reads nothing else of a run (and never `read_launch`)."""
    info = launch_info(home)
    return info.get("run_token"), info.get("pid")


def format_of(home) -> int:
    """The format of the run folder `home`, whatever it is; 0 when there is no record to read."""
    try:
        return _format(_record(home))
    except (OSError, ValueError):
        return 0


def new_launch(wait, grace, clock=time.time):
    """The launch record every run keeps in its json: the token that marks its processes and the time the run dir was made."""
    return {"format": FORMAT, "run_token": uuid.uuid4().hex, "created": clock(), "launch_wait": wait, "launch_grace": grace}


def launching(info, now):
    """Whether the run's wrapper may still come to be recorded: no pid yet, and less than `launch_wait` + `launch_grace` seconds since
    the run dir was made (the wrapper exits 125 by then on its own, having seen no `go`)."""
    return info.get("pid") is None and now - info.get("created", 0) < info.get("launch_wait", 0) + info.get("launch_grace", 0)


def alive(info):
    """Whether the leader of a run (pid and start time as recorded) is still running."""
    return info.get("started") is not None and process_start(info.get("pid")) == info["started"]


def record_started(home, info, process, name):
    """Write the pid, pgid and start time of the wrapper, then let it go: `go` is created only after the record exists."""
    write_json(home / name, {**info, "pid": process.pid, "pgid": process.pid, "started": process_start(process.pid)})
    (home / "go").touch()


def environ_of(pid):
    """The environment a process started with, as bytes (OSError when it is gone or cannot be read)."""
    return Path(f"/proc/{pid}/environ").read_bytes()


def has_token(environ, token=None, name=TOKEN_ENV):
    """Whether an environ holds `<name>=<token>` (any token when `token` is None)."""
    key = f"{name}=".encode()
    return any(item == key + token.encode() if token else item.startswith(key) for item in environ.split(b"\0"))


class Owned:
    """The pidfds of the processes of a launch, and whether the scan could tell every process of the user's apart."""

    def __init__(self):
        self.fds, self.certain = [], True

    def close(self):
        for fd in self.fds:
            os.close(fd)
        self.fds = []


def owned(token, since=None, name=TOKEN_ENV):
    """The processes of the user whose environ holds `token`, as pidfds (the pidfd refers to that very process, whatever happens to
    its number). A pid that cannot be opened is gone; one whose environ cannot be read is tried again while it makes progress (in
    the middle of an exec or an exit, however slow the host), and makes the scan uncertain after `SCAN_TRIES` tries with none or
    `SCAN_MAX` seconds, unless it has no address space (`vsize` 0: it is exiting and counts as gone) or it started before `since`
    (the leader's start time): no descendant is older than its ancestor, so `ssh-agent` or `systemd --user` (whose environ no
    process may read) are not in doubt."""
    found, uid = Owned(), os.getuid()
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        pid = int(entry)
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            fd = os.pidfd_open(pid)
        except OSError:
            continue
        keep, seen, still, end = False, None, 0, time.monotonic() + SCAN_MAX
        try:
            while True:
                try:
                    keep = has_token(environ_of(pid), token, name)
                    break
                except OSError:
                    started = process_start(pid)
                    if started is None or (since is not None and started < since) or no_memory(pid):
                        break       # gone, a zombie, older than the launch, or exiting with no address space
                    before, seen = seen, progress_of(pid)
                    still = still + 1 if seen == before else 1      # the tries in a row that saw the same
                    if still >= SCAN_TRIES or time.monotonic() >= end:
                        found.certain = False
                        break
                    time.sleep(SCAN_PAUSE)
        finally:
            if keep:
                found.fds.append(fd)
            else:
                os.close(fd)
    return found


def owned_left(info):
    """Whether a process of the run may remain (one is found, or the scan could not tell)."""
    found = owned(info["run_token"], launch_start(info), info.get("token_env", TOKEN_ENV))
    try:
        return bool(found.fds) or not found.certain
    finally:
        found.close()


def service_procs():
    """The pids of the daemon's systemd service cgroup, or None when it is not a service or its `cgroup.procs` cannot be read."""
    try:
        line = next(l for l in SELF_CGROUP.read_text().splitlines() if l.startswith("0::"))
        path = line[3:]
        if not path.endswith(".service"):
            return None
        return [int(pid) for pid in (CGROUP_ROOT / path.lstrip("/") / "cgroup.procs").read_text().split()]
    except (OSError, StopIteration, ValueError):
        return None


def old_processes_alive():
    """Whether a process started before run tokens may still run: the service cgroup holds one that is neither the daemon nor
    marked with a token. None when the cgroup cannot be read."""
    procs = service_procs()
    if procs is None:
        return None
    for pid in procs:
        if pid == os.getpid() or process_start(pid) is None:
            continue
        try:
            environ = environ_of(pid)
            if has_token(environ) or has_token(environ, "1", WATCHER_ENV):
                continue
        except OSError:
            if process_start(pid) is None:
                continue
        return True
    return False


def stop_old(info):
    """A handle made before run tokens: nothing is signalled; `gone` once its leader and every process the service ever started are gone."""
    if info.get("pid") is None:
        return "gone"
    if alive(info):
        return "signalled"          # drained: the stop stays open until the leader ends
    if old_processes_alive() is False:
        return "gone"
    LOG.warning("stop: processes of handle (pid %s) started before the update may still run; none is signalled", info["pid"])
    return "unknown"


def stop_run(info, force, now):
    """`Stopped` of one run: `gone` when no owned process lives; else every owned pid gets SIGTERM (SIGKILL with `force`), through its
    pidfd, never the group, and `signalled`; `unknown` (nothing signalled) when ownership cannot be told."""
    token = info.get("run_token")
    if token is None:
        return stop_old(info)
    if launching(info, now):
        return "signalled"          # the wrapper runs nothing without `go` and ends by itself: the stop waits it out
    found = owned(token, launch_start(info), info.get("token_env", TOKEN_ENV))
    try:
        if not found.certain:
            LOG.warning("stop: cannot read the environment of every process: ownership of run %s (pid %s) is unknown", token, info.get("pid"))
            return "unknown"
        if not found.fds:
            return "gone"
        for fd in found.fds:
            try:
                signal.pidfd_send_signal(fd, signal.SIGKILL if force else signal.SIGTERM)
            except ProcessLookupError:
                pass
        return "signalled"
    finally:
        found.close()


def tmp_in_state(folder):
    """The temporary folder of the runs in `folder` (`adapter_agent.tmp_of`), made: kept out of the worktree, removed with it."""
    from . import adapter_agent, journal       # they import this module
    tmp = adapter_agent.tmp_of(journal.state_root(), folder)
    tmp.mkdir(parents=True, exist_ok=True)
    return tmp
