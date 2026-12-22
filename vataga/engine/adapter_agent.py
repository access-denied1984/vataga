"""The agent port over an adapter program (`agents.<name>.program`, vataga/agents/protocol.py): a run is a detached process the
engine starts, reads and stops through the files of its state folder.

`<STATE>/<handle>/`: `agent.json` (`format`, pid, start time of the process, folder, `adapter`), `run.json` (the spec), `hidden.json`, `events.jsonl`,
`outcome.json`, `err.txt`, `exit` (written by the adapter itself) and, once read, `result.json`. The adapter is the leader of the
run, so a leader gone without `exit` falls under the capture-lost rule of `AdapterAgent.capture_lost`.
A home without the `adapter` mark was left by a removed agent path: its run reads as `failed`.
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
from .agent import FAILED, FINISHED, LOST, RUNNING, UNKNOWN, AgentError, AgentResult
from .processes import HIDDEN_FILE, TOKEN_ENV, VALUES_MAX

LOG = processes.LOG
REMOVED_PATH = "started by a removed agent path"
CLIENT_FAILURE = protocol.failure_of(protocol.Failure("client"))


def pythonpath() -> str:
    """The root of the running package: every program the engine or an adapter starts is given it, inside the boundary or not."""
    return str(Path(vataga.__file__).resolve().parent.parent)


def tmp_of(root: Path, folder: str) -> Path:
    """The temporary folder of the runs in `folder`: `<root>/tmp/<sha256(realpath(folder))[:16]>`, kept out of the worktree."""
    return Path(root) / "tmp" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:16]


def setup_marker_of(root: Path, folder: str) -> Path:
    """The file whose text is the digest of the `setup` command that ran in `folder`: `<root>/setup/<sha256(realpath(folder))[:16]>`."""
    return Path(root) / "setup" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:16]


def replaced(word, words):
    """`word` with each key of `words` replaced by its value as plain text (the word may hold JSON braces)."""
    for key, value in words.items():
        word = word.replace(key, value)
    return word


def old_result_files(info):
    """Where a run of the removed command path (no `adapter` mark) may have left its result: scrubbed, never read."""
    folder = info.get("folder")
    if not folder:
        return []
    return [tmp_of(journal.state_root(), str(Path(folder).resolve())) / "result.json", Path(folder) / ".vataga" / "result.json"]


def program_of(loaded, name: str) -> list[str]:
    """`agents.<name>.program` with `{python}` replaced by the engine's interpreter."""
    words = loaded.value(f"agents.{name}.program", None)
    if not words:
        raise AgentError(f"agents.{name}.program is not set")
    return [sys.executable if word == "{python}" else word for word in words]


def has_outcome(outcome):
    """Whether what `outcome.json` holds is the run's answer: a verdict and its data."""
    return bool(outcome and isinstance(outcome.get("verdict"), str) and outcome["verdict"] and isinstance(outcome.get("data"), dict))


class AdapterAgent:
    SCRUBBED = "scrubbed"

    def __init__(self, loaded, name: str, state: Path | None = None, clock=time.time):
        self.loaded, self.name, self.clock = loaded, name, clock
        self.state = Path(state) if state else processes.STATE
        self.launch_wait = loaded.value("daemon.launch_wait", processes.LAUNCH_WAIT)
        self.launch_grace = loaded.value("daemon.launch_grace", processes.LAUNCH_GRACE)
        self.stop_grace = loaded.value("agents.stop_grace", 10)
        self.children = {}      # the processes this engine started: reaped on poll, so a finished one is no zombie

    def given(self, values, isolate):
        """The live-check `values` a run gets: inside the boundary, none under a protected name, by the stdin payload."""
        if not isolate:
            return values
        from . import isolation            # it imports this module
        return isolation.kept_env(self.loaded, {}, values)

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
        words = {"{folder}": folder, "{run_dir}": str(home)}      # `{secrets_file}` is the adapter's: it holds the values
        spec = dataclasses.replace(spec, mcp_servers={key: protocol.McpServer(replaced(server.command, words), tuple(replaced(word, words) for word in server.args))
                                                      for key, server in spec.mcp_servers.items()})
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

    def home(self, handle):
        return self.state / handle

    def poll(self, handle):
        home = self.state / handle
        if processes.format_of(home) > processes.FORMAT:
            return RUNNING          # a newer release's run: taken as running, never signalled
        if (home / "result.json").exists() or (home / "exit").exists():
            return FINISHED
        if not (home / "agent.json").exists():
            return UNKNOWN
        info = processes.read_launch(home)
        child = self.children.get(handle)
        if child is not None:
            child.poll()
        if info.get("pid") is None:        # the engine was cut off between the process and its record: see `launching`
            return RUNNING if processes.launching(info, self.clock()) else FINISHED
        if processes.alive(info):
            return RUNNING
        return self.capture_lost(home, info) if info.get("capture") else FINISHED

    def capture_lost(self, home, info):
        """A leader that ended without `exit` while processes of the run remain: they get SIGTERM, SIGKILL after `agents.stop_grace` from
        the first, nothing is recorded and the run is running until none is left (then `result` gives `lost`). It stays
        running while their owner cannot be told or they outlive that; the bound on it is the step's recover (`leftover`)."""
        found = processes.owned(info["run_token"], processes.launch_start(info))
        try:
            if not found.certain:
                LOG.warning("capture: cannot read the environment of every process: run %s (pid %s) may still run", info["run_token"], info.get("pid"))
                return RUNNING
            if not found.fds:
                return FINISHED
            now, marker = self.clock(), home / "capture_lost"
            if not marker.exists():
                processes.write_json(marker, {"at": now})
            sent = signal.SIGKILL if now - json.loads(marker.read_text())["at"] > self.stop_grace else signal.SIGTERM
            for fd in found.fds:
                try:
                    signal.pidfd_send_signal(fd, sent)
                except ProcessLookupError:
                    pass
            return RUNNING
        finally:
            found.close()

    def leftover(self, handle):
        """Why a run that `poll` still calls running is lost all the same, else None: its leader is gone with no exit code and the run
        is kept running only for what is left of it (`capture_lost`)."""
        home = self.state / handle
        try:
            info = processes.read_launch(home)
        except (OSError, ValueError):
            return None
        if info is None or not info.get("capture") or info.get("pid") is None or processes.alive(info):
            return None
        if (home / "exit").exists() or (home / "result.json").exists():      # read after the leader is seen gone
            return None
        return self.loss_without_exit(home)

    def loss_without_exit(self, home):
        """Why a run whose leader wrote no exit code is lost, else None."""
        return None if has_outcome(protocol.read_outcome(home)) else processes.lost_reason(home)

    def lost(self, handle):
        """Why a finished run is lost, else None: it has no outcome, and no exit code or one of a killed process."""
        home = self.state / handle
        if self.poll(handle) != FINISHED:
            return None
        stored = home / "result.json"
        if stored.exists():
            done = json.loads(stored.read_text())
            return done["data"]["reason"] if done["verdict"] == LOST else None
        if not json.loads((home / "agent.json").read_text()).get("adapter"):
            return None
        code = processes.exit_code(home)
        if has_outcome(protocol.read_outcome(home)):
            return None
        if code is None or (code in processes.KILLED and not (home / protocol.OUTCOME_FILE).exists()):
            return processes.lost_reason(home)
        return None

    @staticmethod
    def hide(done, hidden):
        from .settings_view import redact_all
        if not hidden:
            return done
        data = redact_all(done["data"], hidden)
        masked = {**done, "data": data, "session": redact_all(done["session"], hidden) if isinstance(done.get("session"), str) else done.get("session")}
        if isinstance(done.get("failure"), dict):
            masked["failure"] = redact_all(done["failure"], hidden)
        return masked

    def pending_scrubs(self):
        """The handles whose folder holds a `hidden.json` and no `scrubbed`."""
        return processes.unscrubbed(self.state)

    def scrubbed_paths(self, home, info):
        """The files of a run that may hold a live-check value."""
        found = [home / name for name in ("out.jsonl", "err.txt", "run.json", "events.jsonl", "outcome.json", "result.json")]
        return found if info.get("adapter") else found + old_result_files(info)

    def scrub(self, handle, hidden=None):
        """Once no process of the run is left: every file that may hold a live-check value (`scrubbed_paths`) is rewritten with the
        `hidden` values masked, or deleted when they cannot be verified against `hidden.json` (`hidden` None, or no value for a name it
        lists, or a file that cannot be redacted); then `scrubbed` is written. True when `scrubbed` exists."""
        home = self.state / handle
        if not (home / HIDDEN_FILE).exists():
            return True             # idempotent: the engine scrubs before it reads the result and again after
        try:
            info = json.loads((home / "agent.json").read_text())
        except (OSError, ValueError):
            return False
        if self.poll(handle) == RUNNING:
            return False
        if info.get("pid") is not None and info.get("run_token") and processes.owned_left(info):
            return False
        values = [text for text in (hidden or []) if text]
        verified = bool(values) and processes.hidden_covered(home, values)
        for path in self.scrubbed_paths(home, info):
            processes.scrub_file(path, values if verified else None)
        (home / "browser.secrets").unlink(missing_ok=True)      # an earlier engine wrote the values there
        (home / self.SCRUBBED).touch()
        return True

    def stop(self, handle, force=False):
        """`gone`, `signalled` or `unknown` (the port, vataga/engine/agent.py). The adapter is asked first (SIGTERM to the leader only, so it can interrupt its client and write `stopped`); once
        `agents.stop_grace` has passed since the first stop, every process of the run gets the signal, SIGKILL with `force`. A run
        of a removed path has no adapter to ask: every process of it gets the signal at once."""
        try:
            info = processes.read_launch(self.state / handle)
        except (OSError, ValueError):
            return "gone"
        if info is None:
            return "unknown"        # a newer release's run: nothing is signalled
        now, marker = self.clock(), self.state / handle / "stopped_at"
        if not marker.exists():
            processes.write_json(marker, {"at": now})
        waited = now - json.loads(marker.read_text())["at"]
        if force or waited >= self.stop_grace or not info.get("adapter") or not processes.alive(info):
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

    def result(self, handle, hidden=()) -> AgentResult:
        hidden = [text for text in hidden if text]
        home = self.state / handle
        stored = home / "result.json"
        if stored.exists():
            return self.hide(json.loads(stored.read_text()), hidden)
        if self.poll(handle) != FINISHED:
            raise RuntimeError(f"agent {handle} is still running")
        if not json.loads((home / "agent.json").read_text()).get("adapter"):
            return self.store(home, {"verdict": FAILED, "data": {"reason": REMOVED_PATH}, "session": None, "usage": None,
                                     "failure": CLIENT_FAILURE})
        outcome = protocol.read_outcome(home)
        code = processes.exit_code(home)
        if has_outcome(outcome):
            failure = protocol.failure_of(outcome.get("failure"))
            if failure is None and outcome["verdict"] == FAILED:      # a failed outcome with no failure reads as client
                failure = CLIENT_FAILURE
            session = outcome.get("session") or protocol.read_session(home)
            done = {"verdict": outcome["verdict"], "data": outcome["data"], "session": session, "usage": outcome.get("usage"),
                    "failure": failure}
        elif why := self.lost(handle):
            done = {"verdict": LOST, "data": {"reason": why, "exit": None if code is None else int(code)},
                    "session": protocol.read_session(home), "usage": None,
                    "failure": {**CLIENT_FAILURE, "kind": "lost", "detail": why}}
        else:
            tail = (home / "err.txt").read_text(errors="replace")[-200:].strip() if (home / "err.txt").exists() else ""
            reason = f"adapter exited {code}" if code != "0" else "adapter ended without an outcome"
            done = {"verdict": FAILED, "data": {"reason": reason + (f": {tail}" if tail else "")},
                    "session": protocol.read_session(home), "usage": None, "failure": CLIENT_FAILURE}
        return self.store(home, self.hide(done, hidden))

    @staticmethod
    def store(home, done):
        with tempfile.NamedTemporaryFile("w", dir=home, delete=False) as out:
            json.dump(done, out)
        os.replace(out.name, home / "result.json")
        return done


def connect(loaded, name, state=None, clock=time.time) -> AdapterAgent:
    return AdapterAgent(loaded, name, state, clock)
