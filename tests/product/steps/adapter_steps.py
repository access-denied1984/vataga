"""Steps of the `@task-1191` examples: the three adapters say the failure kind of a run that ended without a result (ADR 0009 decisions 1, 6 and 7).

Each example runs the adapter of the worker of task 1 over a fake provider and reads the run the way the engine reads it: through
`AdapterAgent.result`, which turns the adapter's `outcome.json` into the `AgentResult` (`vataga/engine/adapter_agent.py`). A Hermes turn is
a recording of the gateway frames (a create, a submit and a `message.complete` that is not completed), a Claude run a script of the
fake `claude` client, a Codex run a recording of the app-server, and the last example a run killed before it wrote its outcome.
"""
import calendar
import json
import os
import shutil
import signal
import tempfile
import time
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.agents import protocol
from vataga.engine import adapter_agent, processes, settings
from tests.agents.fake_gateway import FakeGateway

ROOT = Path(__file__).resolve().parents[3]           # the repository root: tests/product/steps/adapter_steps.py
DATA = ROOT / "tests" / "agents" / "data"
AGENT_FAKE = ROOT / "tests" / "agents" / "fake_app_server.py"
CLAUDE_FAKE = ROOT / "tests" / "agents" / "fake_claude.py"


def loaded(tmp: Path) -> object:
    """The shipped settings, which carry the programs of the three adapters."""
    return settings.load(None, tmp / "machine.toml", "", shipped=shipped.DIR)


def worker_spec(tmp: Path, client: dict, prompt: str = "go") -> object:
    """The RunSpec of the worker of task 1 on the given client, with no tools and no hooks."""
    from tests.agents.specs import spec as base_spec
    return base_spec(kind="role", role="worker", model="worker", effort=None, endpoint=None, folder=str(tmp / "work"),
                     tmpdir=str(tmp / "tmp"), prompt=prompt, resume=None, verdicts=("done", "split"),
                     result_schema={"required": ["summary"]}, permission="write", hooks=(), gate_data={}, tool_env={},
                     tools=(), mcp_servers={}, client=client, title="worker 1", question_reply="no", result_retries=0)


class WorkerRun:
    """One adapter run of the worker of task 1, over a fake provider, read the way the engine reads it.

    `start` runs the adapter program as the engine's `AdapterAgent` does; `result` is `AdapterAgent.result`, so the failure of the
    outcome is read by the production mapping and a run killed before its outcome names its session from the `session` file.
    """

    def __init__(self, tmp: Path, adapter: str, spec: object, frames: list | None = None, hang: bool = False,
                 agent: object | None = None, state: Path | None = None):
        self.tmp, self.adapter, self.spec, self.frames, self.hang = tmp, adapter, spec, frames, hang
        # the adapter's socket is `<state>/<handle>/adapter.sock` (handle: 32 characters), and a unix path has a 104-byte limit:
        # the state is under /tmp, not under a $TMPDIR that may be long (the engine's own runs set one)
        self.state = state or (agent.state if agent is not None else Path(tempfile.mkdtemp(prefix="vataga-", dir="/tmp")))
        self.agent = agent or adapter_agent.AdapterAgent(loaded(tmp), adapter, state=self.state)
        self.handle: str | None = None
        self.fake: FakeGateway | None = None
        self._result: dict | None = None

    def __enter__(self):
        return self.begin()

    def begin(self) -> "WorkerRun":
        """Start the run: the fake provider for the frame-based adapters, then the adapter program as the engine starts it."""
        if self.frames is not None:
            self.fake = FakeGateway(self.frames)
            self.fake.__enter__()
            os.environ["FAKE_URL"] = self.fake.url          # the fake `hermes` prints it for its gateway attach
        if self.adapter == "hermes":
            self.spec.client["binary"] = str(fake_hermes(self.tmp, os.environ["FAKE_URL"]))
        Path(self.spec.folder).mkdir(parents=True, exist_ok=True)   # the adapter runs with the folder as its cwd
        self.handle = self.agent.start(self.spec)
        return self

    def __exit__(self, *exc):
        if self.fake is not None:
            self.fake.__exit__(*exc)

    @property
    def home(self) -> Path:
        return self.state / self.handle

    def wait_session(self, session: str, timeout: float = 30) -> None:
        """Wait until the adapter named its session in the `session` file (a killed run still has it)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            path = self.home / "session"
            if path.exists() and path.read_text().strip() == session:
                return
            assert self.agent.poll(self.handle) != "finished", "the run finished before it named the session"
            time.sleep(0.02)
        pytest.fail(f"the run did not name the session {session!r}")

    def kill(self) -> None:
        """SIGKILL the adapter and its processes: the engine runs the adapter in its own session, so a hard kill leaves no `exit` file."""
        process = processes.LEADERS[self.handle]
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)

    def wait_finished(self, timeout: float = 30) -> dict:
        if self._result is not None:
            return self._result
        deadline = time.monotonic() + timeout
        while self.agent.poll(self.handle) != "finished":
            assert time.monotonic() < deadline, "the run did not finish"
            time.sleep(0.02)
        result = self.agent.result(self.handle)
        self._result = result
        # the state holds the adapter's socket and files: it can go once the result is read; a second read returns it
        shutil.rmtree(self.state, ignore_errors=True)
        return result


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def executable(path: Path) -> Path:
    path.chmod(0o755)
    return path


def fake_hermes(tmp: Path, url: str) -> Path:
    """The `hermes` command of the run: it answers the gateway attach with the fake gateway's URL."""
    return executable(write(tmp / "hermes", f"""#!/bin/sh
case "$*" in
  *"gateway attach"*) echo '{json.dumps({"url": url, "ticket": "synthetic-ticket"})}';;
  *) exit 0;;
esac
"""))


def fake_claude(tmp: Path) -> Path:
    """The `claude` command of the run: the fake client over the script the step wrote."""
    return executable(write(tmp / "claude", f"""#!/bin/sh
exec "{__import__('sys').executable}" "{CLAUDE_FAKE}" "$@"
"""))


def hermes_frames(code: str | None = None, resets_at: float | None = None, error: str | None = None,
                  session: str = "s1", hang: bool = False) -> list:
    """The gateway frames of one Hermes turn: a create, a submit and a `message.complete` that is not completed (or none, to hang)."""
    admission = "adm-1"
    frames = [
        ["client", {"jsonrpc": "2.0", "id": 1, "method": "session.create",
                    "params": {"profile": "work", "model": "worker", "cwd": "/w", "source": "tool", "title": "worker 1"}}],
        ["server", {"jsonrpc": "2.0", "id": 1, "result": {"session_id": session, "stored_session_id": session, "execution_generation": 1}}],
        ["client", {"jsonrpc": "2.0", "id": 2, "method": "prompt.submit",
                    "params": {"session_id": session, "text": "go", "submission_id": "sub"}}],
        ["server", {"jsonrpc": "2.0", "id": 2, "result": {"admission_id": admission, "status": "queued"}}],
    ]
    if hang:
        return frames
    surface = {"layer": "provider", "code": code, "retryable": True} if code else None
    if surface is not None and resets_at is not None:
        surface["resets_at"] = resets_at
    frames.append(["server", {"jsonrpc": "2.0", "method": "event", "params": {
        "type": "message.complete", "session_id": session, "execution_generation": 1,
        "payload": {"text": error or (f"HTTP {code}" if code else "the turn failed"), "content": error or f"HTTP {code}",
                    "outcome": "error", "status": "error", "admission_id": admission, "error_surface": surface}}}])
    return frames


def hermes_run(tmp: Path, **more) -> WorkerRun:
    # the fake `hermes` is written with the fake gateway's URL when the run starts (see WorkerRun.begin)
    return WorkerRun(tmp, "hermes", worker_spec(tmp, {"binary": str(fake_hermes(tmp, "http://127.0.0.1:1")), "profile": "work"}),
                    frames=hermes_frames(**more))


def claude_script(resets_at: float | None, error: str) -> list[dict]:
    """A fake `claude` stream: a rejected rate limit event and a result that is an error."""
    messages = []
    if resets_at is not None:
        messages.append({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": resets_at,
                                                                        "rateLimitType": "five_hour", "utilization": 1.0}})
    messages.append({"type": "result", "subtype": "error_during_execution", "is_error": True,
                     "result": error, "session_id": "s1"})
    return [{"dir": "to", "msg": {"type": "user", "message": {"role": "user", "content": "go"}}},
            *[{"dir": "from", "msg": message} for message in messages]]


def claude_run(tmp: Path, resets_at: float | None, error: str) -> WorkerRun:
    script = write(tmp / "claude_script.jsonl", "".join(json.dumps(line) + "\n" for line in claude_script(resets_at, error)))
    os.environ["FAKE_CLAUDE_SCRIPT"] = str(script)
    os.environ["FAKE_CLAUDE_LOG"] = str(tmp / "claude.log")
    client = {"binary": str(fake_claude(tmp)), "write_mode": "bypassPermissions", "read_mode": "acceptEdits",
              "config_dir": str(tmp / "cfg")}
    return WorkerRun(tmp, "claude", worker_spec(tmp, client))


def codex_frames(code: str, resets_at: float | None = 1900000000) -> list:
    """The app-server frames of one Codex turn that fails with `code`, after a spent window reports its reset."""
    thread, turn = "01a27eff-4dee-7c20-9ad7-72ab542d9f9c", "01a27eff-4e8a-7d11-a3e0-81fb277cfc76"
    head = [json.loads(line) for line in (DATA / "codex_final.jsonl").read_text().splitlines()][:15]
    burst = [
        ["server", {"method": "turn/started", "params": {"threadId": thread, "turn": {"id": turn, "status": "inProgress", "items": []}}}],
        ["server", {"method": "account/rateLimits/updated", "params": {"rateLimits": {
            "primary": {"limitName": "codex", "usedPercent": 100, "resetsAt": resets_at, "windowDurationMins": 360},
            "secondary": None}}}],
        ["server", {"method": "turn/completed", "params": {"threadId": thread, "turn": {
            "id": turn, "status": "failed",
            "error": {"message": f"the turn failed: {code}", "codexErrorInfo": code},
            "items": []}}}],
    ]
    return [*head, *burst]


def codex_run(tmp: Path, code: str) -> WorkerRun:
    recording = write(tmp / "codex.jsonl", "".join(json.dumps(entry) + "\n" for entry in codex_frames(code)))
    os.environ["FAKE_CASE"] = str(recording)
    os.environ["FAKE_LOG"] = str(tmp / "codex.log")
    return WorkerRun(tmp, "codex", worker_spec(tmp, {"binary": str(AGENT_FAKE)}))


def static_run(tmp: Path, outcome: dict) -> WorkerRun:
    """An adapter program that writes the given outcome and exits 0: a run with no failure of its own."""
    program = write(tmp / "static_adapter.py", f"""
import json, sys
from pathlib import Path
home = Path(sys.argv[2])
(home / "outcome.json").write_text({json.dumps(json.dumps(outcome))})
(home / "exit").write_text("0")
""")
    # `agents.claude` is a known key: the machine layer points it at the program that writes the outcome
    machine = f'[agents.claude]\nprogram = ["{{python}}", "{program}"]\n'
    state = Path(tempfile.mkdtemp(prefix="vataga-", dir="/tmp"))
    agent = adapter_agent.AdapterAgent(settings.load(None, tmp / "machine.toml", machine, shipped=shipped.DIR), "claude",
                                      state=state)
    return WorkerRun(tmp, "static", worker_spec(tmp, {}), agent=agent, state=state)


def reset_epoch(reset: str) -> float:
    """The epoch seconds of today at `HH:MM` in UTC."""
    hour, minute = (int(part) for part in reset.split(":"))
    now = time.gmtime()
    return calendar.timegm((now.tm_year, now.tm_mon, now.tm_mday, hour, minute, 0, 0, 0, 0))


@given(parsers.parse('a Hermes turn of the worker of task 1 ends with the error code "{code}"'))
def _hermes_code(scene, code):
    scene.run = hermes_run(scene.tmp, code=code).begin()


@given(parsers.parse('a Hermes turn of the worker of task 1 ends with the error code "{code}" and the reset time "{reset}"'))
def _hermes_code_reset(scene, code, reset):
    scene.run = hermes_run(scene.tmp, code=code, resets_at=reset_epoch(reset)).begin()


@given(parsers.parse('a Hermes turn of the worker of task 1 ends with the error "{error}" and no classification'))
def _hermes_error(scene, error):
    scene.run = hermes_run(scene.tmp, error=error).begin()


@given(parsers.parse('a Claude run of the worker of task 1 gets a rejected rate limit event that resets at "{reset}" and ends with an error'))
def _claude_rejected(scene, reset):
    scene.run = claude_run(scene.tmp, reset_epoch(reset), "the account refused the request").begin()


@given(parsers.parse('a Codex turn of the worker of task 1 fails with the error "{error}"'))
def _codex_error(scene, error):
    scene.run = codex_run(scene.tmp, error).begin()


@given("the adapter of the worker of task 1 writes a failed outcome with no failure")
def _adapter_no_failure(scene):
    scene.run = static_run(scene.tmp, {"verdict": "failed", "data": {"errors": ["the adapter said nothing"]},
                                      "session": "s1", "usage": None}).begin()


@given(parsers.parse('the Hermes turn of the worker of task 1 named the session "{session}"'))
def _hermes_session(scene, session):
    scene.run = hermes_run(scene.tmp, session=session, hang=True).begin()
    scene.run.wait_session(session)   # the given is the run named its session; the kill comes after it


@when("the run of the worker is read")
def _read(scene):
    scene.result = scene.run.wait_finished()


@given("the process of the worker is killed and leaves no exit code")
@when("the process of the worker is killed and leaves no exit code")
def _kill(scene):
    scene.run.kill()
    scene.result = scene.run.wait_finished()


@then(parsers.parse('its result is failed with the failure kind "{kind}" and the scope "{scope}"'))
def _failure(scene, kind, scope):
    result = scene.result
    assert result["verdict"] == "failed"
    assert result["failure"] is not None
    assert result["failure"]["kind"] == kind
    assert (result["failure"]["scope"] or "none") == scope


@then(parsers.parse('its failure reopens at "{reset}"'))
def _reset(scene, reset):
    expected = time.gmtime(reset_epoch(reset))
    assert scene.result["failure"]["retry_after"] is not None
    assert time.gmtime(scene.result["failure"]["retry_after"])[:5] == expected[:5]


@then(parsers.parse('its result names the session "{session}"'))
def _session(scene, session):
    assert scene.result["verdict"] in ("failed", "lost")      # a run killed with no exit code is lost (see lost_steps)
    assert scene.result["session"] == session