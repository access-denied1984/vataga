"""Records tests/agents/data/hermes_<case>.jsonl: the adapter against the real Hermes gateway, with a fake model server.

    python -m tests.agents.record_hermes [case ...]

Everything Hermes reads or writes is in a temporary folder: `HOME`, `HERMES_HOME` and the XDG folders point into it, so neither the
user's profiles nor their running gateway is seen. The gateway the recording starts is killed at the end. A recording holds every
WebSocket frame of one run (`["client"|"server", frame]`) with the temporary folders rewritten.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parent.parent
DATA = HERE / "data"
FIX = HERE / "fixtures"
COMMAND = "python -m tests.agents.record_hermes  # adapter -> `hermes -p work gateway attach --start` -> its WebSocket; HOME and HERMES_HOME temporary"
GOOD = json.dumps({"verdict": "done", "data": {"summary": "all done"}})


def call(name, **arguments):
    return {"call": {"name": name, "arguments": arguments}}


LS = call("terminal", command="echo hi")

CASES = {
    "final": dict(steps=[{"text": GOOD}]),
    "chat": dict(steps=[{"text": "just a reply"}], kind="chat"),
    "allow": dict(steps=[LS, {"text": GOOD}], hook="log"),
    "deny": dict(steps=[LS, {"text": GOOD}], hook="deny_exit_2"),
    "retry": dict(steps=[{"text": "no json here"}, {"text": GOOD}]),
    "retry_failed": dict(steps=[{"text": "no json here"}, {"text": '{"verdict": "nope", "data": {}}'}]),
    "failed_429": dict(steps=[{"error": {"status": 429, "message": "429 You've reached this model's current fair-share rate limit", "type": "rate_limit_error"}}]),
    "failed_503": dict(steps=[{"error": {"status": 503, "message": "503 The provider is temporarily unavailable", "type": "server_error"}}]),
    "failed_413": dict(steps=[{"error": {"status": 413, "message": "413 The request payload is too large", "type": "invalid_request_error"}}]),
    "clarify": dict(steps=[call("clarify", questions=[{"question": "Which one?", "choices": ["A", "B"]}]), {"text": GOOD}]),
    "approval": dict(steps=[call("terminal", command="rm -rf ./build"), {"text": GOOD}]),
    "editor_mcp": dict(steps=[{"text": GOOD}], mcp=True),
    "interrupt": dict(steps=[{"wait": 30, "text": "late"}], interrupt=True),
}


class Tee:
    """A WebSocket that keeps every frame it carries."""

    def __init__(self, websocket, frames):
        self.ws, self.frames = websocket, frames
        self.subprotocol = websocket.subprotocol

    def __enter__(self):
        self.ws.__enter__()
        return self

    def send(self, text):
        self.frames.append(["client", json.loads(text)])
        self.ws.send(text)

    def __iter__(self):
        for raw in self.ws:
            self.frames.append(["server", json.loads(raw)])
            yield raw

    def close(self):
        self.ws.close()


class Sandbox:
    def __init__(self, url: str):
        self.root = Path(tempfile.mkdtemp(prefix="hrec"))
        self.home = self.root / "home"
        self.hermes = self.home / ".hermes"
        self.hermes.mkdir(parents=True)
        for key in [k for k in os.environ if k.startswith(("HERMES_", "XDG_"))]:
            del os.environ[key]
        os.environ.update(HOME=str(self.home), HERMES_HOME=str(self.hermes))
        self.run("profile", "create", "work")
        config = ("model:\n  default: fake\n  provider: custom\n  base_url: " + url + "\n  api_key: synthetic-key\n"
                  "plugins:\n  enabled: [vataga]\n  hook_callback_timeout: 30\n")
        for folder in (self.hermes, self.hermes / "profiles" / "work"):
            (folder / "config.yaml").write_text(config)
            (folder / "plugins").mkdir(exist_ok=True)
            (folder / "plugins" / "vataga").symlink_to(REPO / "plugins" / "vataga")

    def run(self, *words, check=True, **more):
        return subprocess.run(["hermes", *words], capture_output=True, text=True, check=check, cwd=str(self.home), timeout=180, **more)

    def pids(self):
        mark = f"HERMES_HOME={self.hermes}".encode()
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit() and int(entry.name) != os.getpid():
                try:
                    if mark in (entry / "environ").read_bytes():
                        yield int(entry.name)
                except OSError:
                    pass

    def close(self):
        for sign in (signal.SIGTERM, signal.SIGKILL):
            for pid in list(self.pids()):
                try:
                    os.kill(pid, sign)
                except OSError:
                    pass
            time.sleep(3)
        shutil.rmtree(self.root, ignore_errors=True)

    def scrub(self, text: str) -> str:
        lines = [json.loads(line) for line in text.splitlines()]
        for _, frame in lines:          # Hermes' whole system prompt names the machine and is nothing the adapter reads
            params = frame.get("params") or {}
            for holder in (params.get("payload"), (frame.get("result") or {}).get("info")):
                if isinstance(holder, dict):
                    holder.pop("system_prompt", None)
        text = "\n".join(json.dumps(line) for line in lines)
        return text.replace(str(self.root), "/rec").replace(str(REPO), "/repo").replace(str(Path(REAL_HOME)), "/home/user")


REAL_HOME = os.path.expanduser("~")


def main(names: list[str]) -> None:
    import websockets.sync.client as client_module

    from tests.agents.fake_chat import FakeChat
    from tests.agents.specs import spec

    DATA.mkdir(exist_ok=True)
    version = subprocess.run(["hermes", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    frames: list = []
    dial = client_module.connect
    client_module.connect = lambda *a, **k: Tee(dial(*a, **k), frames)
    with FakeChat() as server:
        box = Sandbox(server.url)
        try:
            from vataga.agents import hermes, hermes_gateway, hooks, protocol      # after HOME is the sandbox's: the session map lives under it
            hooks._argv = lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py")]
            key = box.root / "key"
            key.write_text("synthetic-key")

            def save(case, lines):
                (DATA / f"hermes_{case}.jsonl").write_text(box.scrub("\n".join(json.dumps(x) for x in lines)) + "\n")

            def record(case, plan, resume=None):
                server.steps[:] = list(plan["steps"])
                server.requests.clear()
                frames.clear()
                work = Path(tempfile.mkdtemp(prefix="work", dir=box.root))
                run_home = Path(tempfile.mkdtemp(prefix="run", dir=box.root))
                hook = plan.get("hook")
                entries = (protocol.HookEntry("h", "before_tool", "shell", hook, 10),) if hook else ()
                run_spec = spec(folder=str(work), tmpdir=str(work), hooks=entries, resume=resume, kind=plan.get("kind", "role"),
                                tools=("browser",) if plan.get("mcp") else (),
                                mcp_servers={"vataga_browser": protocol.McpServer(sys.executable, (str(FIX / "mcp_echo.py"),))} if plan.get("mcp") else {},
                                endpoint=protocol.Endpoint(server.url, str(key)), model="fake",
                                tool_env={"HOOK_LOG": str(work / "hook.log")}, client={"profile": "work"}, title="Recorded")
                if plan.get("interrupt"):
                    def later():
                        while not any(f[0] == "server" and (f[1].get("params") or {}).get("type") == "message.start" for f in list(frames)):
                            time.sleep(0.1)
                        time.sleep(1)
                        hermes.interrupt()
                    threading.Thread(target=later, daemon=True).start()
                outcome = hermes.run(run_home, run_spec, {"hidden": [], "secret_env": {}})
                print(case, outcome["verdict"], outcome["data"], outcome["usage"], protocol.read_events(run_home), sep="\n  ")
                save(case, list(frames))
                return outcome, server.requests

            def probe_gateway(case):
                """What the adapter does not drive: a create with a restricted toolset, and two creates with one title."""
                frames.clear()
                server.steps[:] = [{"text": "one"}, {"text": "two"}]
                server.requests.clear()
                work = Path(tempfile.mkdtemp(prefix="work", dir=box.root))
                gateway = hermes_gateway.connect("work")
                try:
                    params = {"profile": "work", "cwd": str(work), "source": "tool", "title": "Same title"}
                    if case == "toolsets":
                        params["toolsets"] = ["safe"]
                    for number in range(1 if case == "toolsets" else 2):
                        made = gateway.call("session.create", {**params, "request_id": f"probe-{case}-{number}"})
                        gateway.call("prompt.submit", {"session_id": made["session_id"], "text": "hi", "submission_id": f"probe-{case}-{number}"})
                        while (event := gateway.next(60)) and not (event.get("type") == "message.complete"
                                                                     and event.get("session_id") == made["session_id"]):
                            pass
                        print(case, "created", made["session_id"], made["message_count"])
                    if case == "title":
                        try:
                            print(gateway.call("session.title", {"session_id": made["session_id"], "title": "Other"}))
                            print(gateway.call("session.title", {"session_id": made["session_id"], "title": "Same title"}))
                        except hermes_gateway.GatewayError as error:
                            print("session.title:", error)
                finally:
                    gateway.close()
                for request in server.requests:
                    if request.get("tools"):
                        print("tools offered", sorted(t["function"]["name"] for t in request["tools"]))
                save(case, list(frames))

            def probe_cli(session):
                server.steps[:] = [{"text": "resumed by the command line"}]
                server.requests.clear()
                done = box.run("-p", "work", "chat", "--resume", session, "-q", "again", "-Q", check=False)
                seen = [m for r in server.requests if r.get("tools") for m in r["messages"] if m["role"] == "user"]
                print("cli resume", done.returncode, done.stdout[-300:], done.stderr[-300:], "user messages the model saw:", len(seen))

            for case in names or [*CASES, "describe", "toolsets", "title"]:
                if case in ("toolsets", "title"):
                    probe_gateway(case)
                    continue
                if case == "describe":
                    frames.clear()
                    print("describe", hermes.describe({"profile": "work"}))
                    save("describe", list(frames))
                    continue
                outcome, requests = record(case, CASES[case])
                if case == "editor_mcp":
                    print("tools offered", sorted(t["function"]["name"] for t in next(r for r in requests if r.get("tools"))["tools"]))
                if case == "allow":
                    offered = [t["function"]["name"] for t in next(r for r in requests if r.get("tools"))["tools"]]
                    print("tools offered", offered)
                    record("resume", CASES["deny"], resume=outcome["session"])
                    probe_cli(outcome["session"])
            (DATA / "hermes_version.txt").write_text(f"{version}\n{COMMAND}\n")
        finally:
            client_module.connect = dial
            box.close()


if __name__ == "__main__":
    main(sys.argv[1:])
