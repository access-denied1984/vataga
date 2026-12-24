"""The `system` runtime: the model server is a transient user unit (`systemd-run --user`) the engine starts and stops.

It is checked before it is started, never started beside another model server or without the memory it needs
(`guard`), and stopped with `systemctl --user stop`. The server command is split into arguments, never run by a shell.
"""
import http.client
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import Failed, Ready, RuntimeState, locked, owned, read, update

PROC = Path("/proc")
SYS = Path("/sys")
sleep = time.sleep
GIB = 2 ** 30
PLACEHOLDERS = ("port", "model_path", "model_id", "context", "slots")


def run(argv, timeout):
    """One outside command: `CompletedProcess` with text output."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", f"{argv[0]} did not finish within {timeout} s")
    except OSError as error:
        return subprocess.CompletedProcess(argv, 127, "", f"{argv[0]} cannot run: {error}")


def health(url, timeout):
    """Does `GET <url>/health` answer 200 within `timeout` seconds."""
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=timeout) as answer:
            return answer.status == 200
    except (OSError, ValueError, http.client.HTTPException):
        return False


def _now():
    return datetime.now(timezone.utc)


def _program(loaded, provider):
    return loaded.value(f"providers.{provider}.command") or loaded.value("runtimes.system.command")


def _model(loaded, provider):
    return loaded.provider_value(provider, "model_id") or (loaded.value(f"providers.{provider}.models") or [""])[0]


def unit_name(loaded, provider) -> str:
    return f"vataga-model-{loaded.value('machine.name') or 'local'}-{provider}"


def _server_argv(loaded, provider, port):
    window = loaded.value(f"providers.{provider}.window")
    slots = loaded.provider_value(provider, "slots")
    given = {"port": port, "model_path": Path(loaded.value(f"providers.{provider}.model_path")).expanduser(), "model_id": _model(loaded, provider),
             "context": window * slots, "slots": slots}
    words = []
    for word in shlex.split(_program(loaded, provider)):
        for key in PLACEHOLDERS:
            word = word.replace("{" + key + "}", str(given[key]))
        words.append(word)
    key_file = loaded.value(f"providers.{provider}.key_file")
    return words + (["--api-key-file", str(Path(key_file).expanduser())] if key_file else [])


def argv(loaded, provider, port, env, state) -> list:
    """`systemd-run` with the unit's properties and the daemon's `PYTHONPATH` and `PATH`, then the orphan wrapper around the server command."""
    setenv = [f"--setenv={name}={env[name]}" for name in ("PYTHONPATH", "PATH") if env.get(name)]
    return ["systemd-run", "--user", f"--unit={unit_name(loaded, provider)}", "--property=Type=exec", "--collect", *setenv,
            "--", sys.executable, "-m", "vataga.engine.runtimes.watch", str(state), provider,
            str(loaded.provider_value(provider, "orphan_after")), str(loaded.value("runtimes.watch_interval")), "--", *_server_argv(loaded, provider, port)]


def _unit(loaded, provider, timeout=None):
    """`{"ActiveState", "SubState", "MainPID"}` of the provider's unit; None when `systemctl` fails (a unit that is not found is reported with rc 0)."""
    found = run(["systemctl", "--user", "show", unit_name(loaded, provider), "-p", "ActiveState", "-p", "SubState", "-p", "MainPID"],
                loaded.provider_value(provider, "check_timeout") if timeout is None else timeout)
    return dict(line.partition("=")[::2] for line in found.stdout.splitlines()) if found.returncode == 0 else None


def _alive(unit):
    return bool(unit) and unit.get("ActiveState") in ("active", "activating")


def _started(pid):
    """Process start time in clock ticks (`/proc/<pid>/stat` field 22), or None."""
    try:
        return float((PROC / str(pid) / "stat").read_text().rpartition(")")[2].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def _missing(loaded, provider):
    path = loaded.value(f"providers.{provider}.model_path")
    if not Path(path).expanduser().is_file():
        return f"model file not found: {path}"
    program = shlex.split(_program(loaded, provider))[0]
    if not shutil.which(program):
        return f"program not found: {program}"
    return None


def _guard(loaded, provider, own_pid):
    """Why a start is refused (C22), or None."""
    names = set(loaded.value("runtimes.system.guard.programs"))
    for entry in sorted(PROC.glob("[0-9]*"), key=lambda path: int(path.name)):
        try:
            comm = (entry / "comm").read_text().strip()
        except OSError:
            continue
        if comm in names and int(entry.name) != own_pid:
            return f"another model server runs: pid {entry.name}"
    needed = loaded.provider_value(provider, "min_memory")
    if needed:
        try:
            line = next(row for row in (PROC / "meminfo").read_text().splitlines() if row.startswith("MemAvailable:"))
            available = int(line.split()[1]) * 1024
        except (OSError, StopIteration, ValueError, IndexError):
            return "memory available is unreadable"
        if available < needed:
            return f"{available / GIB:.1f} GiB available, {provider} needs {needed / GIB:.1f} GiB"
    limit = loaded.value("runtimes.system.guard.gtt_max")
    if limit is not None:
        shares = []
        for card in sorted((SYS / "class" / "drm").glob("card*/device")):
            try:
                shares.append(int((card / "mem_info_gtt_used").read_text()) / int((card / "mem_info_gtt_total").read_text()))
            except (OSError, ValueError, ZeroDivisionError):
                return "GPU memory is unreadable"
        if not shares:
            return "GPU memory is unreadable"
        if (worst := max(shares)) >= limit:
            return f"GPU memory {worst * 100:.0f}% used"
    return None


def _free_port():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        return taken.getsockname()[1]


class System:
    name = "system"
    can = frozenset({"window", "slots", "port", "idle_unload", "unload", "pause"})
    needs = ("models", "model_path", "window")
    refuses = ("url",)

    def check(self, loaded, provider, state):
        at = _now().isoformat()
        if (problem := _missing(loaded, provider)):
            return RuntimeState("failed", None, problem, at)
        found = read(state, provider)
        limit = loaded.provider_value(provider, "check_timeout")
        began = time.monotonic()
        if found["state"] in ("stopped", "failed") or not found["url"]:
            return RuntimeState("stopped", None, None, at)
        remaining = limit - (time.monotonic() - began)
        unit = _unit(loaded, provider, remaining) if remaining > 0 else None
        if unit is None:
            return RuntimeState("failed", found["url"], "systemctl cannot report the unit", at)
        if not _alive(unit):
            return RuntimeState("stopped", None, None, at)
        remaining = limit - (time.monotonic() - began)
        if remaining > 0 and health(found["url"], remaining) and time.monotonic() - began < limit:
            return RuntimeState("ready", found["url"], None, at)
        return RuntimeState("starting" if found["state"] == "starting" else "failed", found["url"],
                            None if found["state"] == "starting" else "the server does not answer /health", at)

    def ensure(self, loaded, provider, state, deadline):
        began = time.monotonic()
        handle = uuid.uuid4().hex[:12]
        outcome = {}

        def seconds():
            return time.monotonic() - began

        def failure(reason):
            return Failed(reason, seconds())

        def remaining():
            return (deadline - _now()).total_seconds()

        def start(found):
            if remaining() <= 0:
                outcome["failed"] = "the server did not answer /health before the deadline"
                return found
            unit = _unit(loaded, provider, min(remaining(), loaded.provider_value(provider, "check_timeout"))) or {}
            if found["state"] in ("starting", "ready") and found["url"] and _alive(unit):
                owned(found, os.getpid(), _started(os.getpid()))
                outcome["url"], outcome["joined"] = found["url"], True
                found["starting"][handle] = {"since": _now().isoformat(), "waiter": True}
                return found
            if _alive(unit):                # a unit of ours the state file does not know: start from nothing
                stopped = run(["systemctl", "--user", "stop", unit_name(loaded, provider)], min(remaining(), loaded.provider_value(provider, "check_timeout")))
                if stopped.returncode != 0:
                    outcome["failed"] = f"systemctl stop failed: {(stopped.stderr or stopped.stdout).strip()}"
                    return found
            reason = _missing(loaded, provider) or _guard(loaded, provider, int(unit.get("MainPID") or 0) if _alive(unit) else None)
            if reason:
                outcome["failed"] = reason
                found["attempt"] = {"at": _now().isoformat(), "result": "failed", "reason": reason, "seconds": seconds()}
                return found
            if remaining() <= 0:
                outcome["failed"] = "the server did not answer /health before the deadline"
                return found
            port = loaded.provider_value(provider, "port") or _free_port()
            owned(found, os.getpid(), _started(os.getpid()))
            started = run(argv(loaded, provider, port, os.environ, state), min(remaining(), loaded.provider_value(provider, "start_timeout")))
            if started.returncode != 0:
                outcome["failed"] = f"systemd-run failed: {(started.stderr or started.stdout).strip()}"
                found["attempt"] = {"at": _now().isoformat(), "result": "failed", "reason": outcome["failed"], "seconds": seconds()}
                return found
            outcome["url"] = url = f"http://127.0.0.1:{port}"
            return {**found, "runtime": self.name, "state": "starting", "port": port, "url": url, "unit": unit_name(loaded, provider),
                    "starting": {**found["starting"], handle: {"since": _now().isoformat(), "waiter": True}}}

        def finish(found, ready, reason=None, stop=False):
            if found["url"] != outcome["url"] or found["state"] not in ("starting", "ready"):
                outcome["interrupted"] = True
                return found
            if handle not in found["starting"] and found["state"] == "ready":
                outcome["interrupted"] = True
                return found
            found["starting"].pop(handle, None)
            if stop and not any(entry.get("waiter") for entry in found["starting"].values()) and found["state"] == "starting":
                stopped = run(["systemctl", "--user", "stop", unit_name(loaded, provider)], loaded.provider_value(provider, "check_timeout"))
                if stopped.returncode == 0:
                    found.update(state="failed", port=None, url=None, unit=None, engine=None)
                else:
                    found["state"] = "failed"
                    reason = f"{reason}; systemctl stop failed: {(stopped.stderr or stopped.stdout).strip()}"
                    outcome["stop_failed"] = reason
            elif ready:
                found.update(state="ready", ready_at=found["ready_at"] or _now().isoformat())
            found["attempt"] = {"at": _now().isoformat(), "result": "ready" if ready else "failed", "reason": reason, "seconds": seconds()}
            return found

        with locked(state, ".system-guard"):
            update(state, provider, start, loaded)
        if "failed" in outcome:
            return failure(outcome["failed"])
        url, interval = outcome["url"], loaded.value("runtimes.health_interval")
        timeout = loaded.provider_value(provider, "check_timeout")
        while True:
            left = remaining()
            if left > 0 and health(url, min(timeout, left)) and remaining() > 0:
                update(state, provider, lambda found: finish(found, True), loaded)
                if outcome.get("interrupted"):
                    return failure("the unit was unloaded while starting")
                return Ready(url, _model(loaded, provider), seconds())
            left = remaining()
            if left <= 0:
                reason = "the server did not answer /health before the deadline"
                update(state, provider, lambda found: finish(found, False, reason, stop=True), loaded)
                return failure(outcome.get("stop_failed", reason))
            if not _alive(_unit(loaded, provider, min(timeout, left))):
                reason = "the unit stopped before the server answered"
                update(state, provider, lambda found: finish(found, False, reason, stop=True), loaded)
                return failure(outcome.get("stop_failed", reason))
            left = remaining()
            if left > 0:
                sleep(min(interval, left))

    def unload(self, loaded, provider, state):
        name = unit_name(loaded, provider)

        def stop(found):
            stopped = run(["systemctl", "--user", "stop", name], loaded.provider_value(provider, "check_timeout"))
            unit = _unit(loaded, provider) if stopped.returncode != 0 else {}
            if stopped.returncode != 0 and (unit is None or _alive(unit)):
                raise RuntimeError(f"systemctl stop {name} failed: {stopped.stderr.strip()}")
            return {**found, "state": "stopped", "port": None, "url": None, "unit": None, "engine": None, "starting": {}}

        update(state, provider, stop, loaded)
