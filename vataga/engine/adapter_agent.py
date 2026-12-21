"""The agent port over an adapter program (`agents.<name>.program`, vataga/agents/protocol.py): a run is a detached process the
engine starts, reads and stops through the files of its state folder.

`<STATE>/<handle>/`: `agent.json` (as `ProcessAgent`'s, plus `adapter`), `run.json` (the spec), `hidden.json`, `events.jsonl`,
`outcome.json`, `err.txt`, `exit` (written by the adapter itself) and, once read, `result.json`. The adapter is the leader of the
run, so a leader gone without `exit` falls under the capture-lost rule of `ProcessAgent.poll`.
"""
import dataclasses
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import vataga

from . import journal, processes, test_runs
from ..agents import protocol
from .agent import FAILED, FINISHED, LOST, AgentError, AgentResult
from .processes import TOKEN_ENV, VALUES_MAX, ProcessAgent


def pythonpath() -> str:
    """The root of the running package: every program the engine or an adapter starts is given it, inside the boundary or not."""
    return str(Path(vataga.__file__).resolve().parent.parent)


def tmp_of(root: Path, folder: str) -> Path:
    """The temporary folder of the runs in `folder`: `<root>/tmp/<sha256(realpath(folder))[:16]>`, kept out of the worktree."""
    return Path(root) / "tmp" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:16]


def setup_marker_of(root: Path, folder: str) -> Path:
    """The file whose text is the digest of the `setup` command that ran in `folder`: `<root>/setup/<sha256(realpath(folder))[:16]>`."""
    return Path(root) / "setup" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:16]


def program_of(loaded, name: str) -> list[str]:
    """`agents.<name>.program` with `{python}` replaced by the engine's interpreter."""
    words = loaded.value(f"agents.{name}.program", None)
    if not words:
        raise AgentError(f"agents.{name}.program is not set")
    return [sys.executable if word == "{python}" else word for word in words]


def has_outcome(outcome):
    """Whether what `outcome.json` holds is the run's answer: a verdict and its data."""
    return bool(outcome and isinstance(outcome.get("verdict"), str) and outcome["verdict"] and isinstance(outcome.get("data"), dict))


class AdapterAgent(ProcessAgent):
    def __init__(self, loaded, name: str, state: Path | None = None, clock=time.time):
        super().__init__("", lambda lines: None, state=state, loaded=loaded, clock=clock, adapter=name,
                         launch_wait=loaded.value("daemon.launch_wait", processes.LAUNCH_WAIT),
                         launch_grace=loaded.value("daemon.launch_grace", processes.LAUNCH_GRACE),
                         stop_grace=loaded.value("agents.stop_grace", 10))
        self.name = name

    def start(self, spec: protocol.RunSpec, handle: str | None = None, env: dict[str, str] | None = None, isolate: bool = False) -> str:
        from . import describe
        if spec.tools:
            found = describe.of(self.loaded, self.name, spec.client, self.clock())
            if isinstance(found, str) or not found["capabilities"]["mcp"]:
                raise AgentError("tools not supported")
        folder = str(Path(spec.folder).resolve())
        tmpdir = tmp_of(journal.state_root(), folder)
        tmpdir.mkdir(parents=True, exist_ok=True)
        spec = dataclasses.replace(spec, folder=folder, tmpdir=str(tmpdir))
        secrets = self.given(env or {}, isolate)
        payload = json.dumps({"hidden": list(secrets.values()), "secret_env": secrets}).encode()
        if len(payload) > VALUES_MAX:
            raise AgentError("the live check values are too large")
        handle = handle or processes.uuid.uuid4().hex
        home = self.state / handle
        home.mkdir(parents=True)               # FileExistsError: the handle is used
        words = {"{folder}": folder, "{run_dir}": str(home), "{secrets_file}": str(home / processes.SECRETS_FILE)}
        spec = dataclasses.replace(spec, mcp_servers={key: protocol.McpServer(processes.replaced(server.command, words), tuple(processes.replaced(word, words) for word in server.args))
                                                      for key, server in spec.mcp_servers.items()})
        if any(words["{secrets_file}"] in word for server in spec.mcp_servers.values() for word in (server.command, *server.args)):
            processes.write_secrets(home / processes.SECRETS_FILE, secrets)      # before the process; `scrub` deletes it
        protocol.write_run(home, spec)
        if env:
            processes.write_hidden(home, env)
        info = {"pid": None, "started": None, "folder": folder, "role": spec.role, "model": spec.model, "adapter": self.name,
                "capture": True, **processes.new_launch(self.launch_wait, self.launch_grace, self.clock)}
        processes.write_json(home / "agent.json", info)     # before the process: a start cut off here is a lost agent, not a second one
        argv = [*program_of(self.loaded, self.name), "run", str(home)]
        own = {**spec.tool_env, "AGENT_DIR": str(home), "TMPDIR": str(tmpdir), TOKEN_ENV: info["run_token"], "PYTHONPATH": pythonpath()}
        if isolate:
            from . import isolation            # it imports this module's neighbours
            command, environment = isolation.launch(self.loaded, argv, own, [folder, home, tmpdir], daemon=test_runs.inherited(os.environ),
                                                    readable=isolation.program_paths())
        else:
            command, environment = argv, {**test_runs.inherited(os.environ), **own}
        (home / "events.jsonl").touch()
        read, write = os.pipe()
        try:
            with (home / "err.txt").open("wb") as err:
                process = subprocess.Popen(["sh", "-c", processes.capture_command_for(self.launch_wait), "sh", *command], cwd=folder,
                                           stdin=read, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True, env=environment)
            os.write(write, payload)
        finally:
            os.close(read)
            os.close(write)
        processes.record_started(home, info, process, "agent.json")
        self.children[handle] = process
        return handle

    def start_spec(self, spec, handle=None, env=None, isolate=False):
        return self.start(spec, handle, env, isolate)

    def scrubbed_paths(self, home, info):
        return [home / name for name in ("out.jsonl", "err.txt", "run.json", "events.jsonl", "outcome.json", "result.json")]

    def stop(self, handle, force=False):
        """The adapter is asked first (SIGTERM to the leader only, so it can interrupt its client and write `stopped`); once
        `agents.stop_grace` has passed since the first stop, every process of the run gets the signal, SIGKILL with `force`."""
        try:
            info = json.loads((self.state / handle / "agent.json").read_text())
        except (OSError, ValueError):
            return "gone"
        now, marker = self.clock(), self.state / handle / "stopped_at"
        if not marker.exists():
            processes.write_json(marker, {"at": now})
        waited = now - json.loads(marker.read_text())["at"]
        if force or waited >= self.stop_grace or not processes.alive(info):
            return processes.stop_run(info, force, now)
        try:
            fd = os.pidfd_open(info["pid"])
        except OSError:
            return processes.stop_run(info, force, now)
        try:
            if processes.process_start(info["pid"]) == info["started"]:       # the pidfd is of the leader, not of a reused number
                signal.pidfd_send_signal(fd, signal.SIGTERM)
        except ProcessLookupError:
            pass
        finally:
            os.close(fd)
        return "signalled"

    def lost(self, handle):
        """Why a finished run is lost, else None: it has no outcome, and no exit code or one of a killed process."""
        home = self.state / handle
        if self.poll(handle) != FINISHED:
            return None
        stored = home / "result.json"
        if stored.exists():
            done = json.loads(stored.read_text())
            return done["data"]["reason"] if done["verdict"] == LOST else None
        code = processes.exit_code(home)
        if has_outcome(protocol.read_outcome(home)):
            return None
        if code is None or (code in processes.KILLED and not (home / protocol.OUTCOME_FILE).exists()):
            return processes.lost_reason(home)
        return None

    def loss_without_exit(self, home):
        return None if has_outcome(protocol.read_outcome(home)) else processes.lost_reason(home)

    def result(self, handle, hidden=()) -> AgentResult:
        hidden = [text for text in hidden if text]
        home = self.state / handle
        stored = home / "result.json"
        if stored.exists():
            return self.hide(json.loads(stored.read_text()), hidden)
        if self.poll(handle) != FINISHED:
            raise RuntimeError(f"agent {handle} is still running")
        outcome = protocol.read_outcome(home)
        code = processes.exit_code(home)
        if has_outcome(outcome):
            done = {"verdict": outcome["verdict"], "data": outcome["data"], "session": outcome.get("session"), "usage": outcome.get("usage")}
        elif why := self.lost(handle):
            done = {"verdict": LOST, "data": {"reason": why, "exit": None if code is None else int(code)}, "session": None, "usage": None}
        else:
            tail = (home / "err.txt").read_text(errors="replace")[-200:].strip() if (home / "err.txt").exists() else ""
            reason = f"adapter exited {code}" if code != "0" else "adapter ended without an outcome"
            done = {"verdict": FAILED, "data": {"reason": reason + (f": {tail}" if tail else "")}, "session": None, "usage": None}
        done = self.hide(done, hidden)
        with tempfile.NamedTemporaryFile("w", dir=home, delete=False) as out:
            json.dump(done, out)
        os.replace(out.name, stored)
        return done


def connect(loaded, name, state=None, clock=time.time) -> AdapterAgent:
    return AdapterAgent(loaded, name, state, clock)
