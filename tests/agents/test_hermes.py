"""The Hermes adapter against recordings of the real gateway (`fake_gateway`), with the plugin's real `gate.py` asking it."""
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

# websockets is a declared runtime dependency; an environment without it skips the gateway tests (a mark, not a module-level skip,
# so that the module still imports, as tests/test_without_extras.py requires)
pytestmark = pytest.mark.skipif(importlib.util.find_spec("websockets") is None, reason="websockets is not installed")

import vataga
from vataga.agents import hermes, hooks, protocol
from tests.agents.fake_gateway import FakeGateway
from tests.agents.specs import spec

HERE = Path(__file__).parent
DATA = HERE / "data"
FIX = HERE / "fixtures"
FAKE = str(HERE / "fake_gateway.py")
ROOT = HERE.parent.parent
GOOD = {"summary": "all done"}

_gate = importlib.util.spec_from_file_location("vataga_gate_under_test", ROOT / "plugins" / "vataga" / "gate.py")
gate = importlib.util.module_from_spec(_gate)
_gate.loader.exec_module(gate)


@pytest.fixture(autouse=True)
def fixture_hooks(monkeypatch):
    monkeypatch.setattr(hooks, "_argv", lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py"), *words[1:]])
    yield
    protocol.hide([])


@pytest.fixture
def short():
    """A short folder: a unix socket's path is limited to about 100 bytes."""
    with tempfile.TemporaryDirectory(prefix="h", dir="/tmp") as folder:
        yield Path(folder)


def recording(name):
    return [json.loads(line) for line in (DATA / f"hermes_{name}.jsonl").read_text().splitlines()]


def session_of(case):
    return next(f["result"]["stored_session_id"] for who, f in recording(case) if who == "server" and "stored_session_id" in (f.get("result") or {}))


class Ctx:
    def __init__(self):
        self.resolvers = []

    def register_session_env(self, names, resolver):
        self.resolvers.append((names, resolver))
        return lambda: None


class Run:
    """One adapter run against the replay of a recording. `plugin(run, gate)` is called before the event `ask_at`."""

    def __init__(self, short, monkeypatch, case, plugin=None, ask_at="tool.generating", edit=None, hook=None, secrets=None, cut=None, **more):
        folder = Path(tempfile.mkdtemp(dir=short))
        self.home, self.sessions, self.log = folder / "home", folder / "sessions", folder / "fake.log"
        self.hook_log = folder / "hook.log"
        self.home.mkdir()
        monkeypatch.setattr(hermes, "SESSIONS", self.sessions)
        monkeypatch.setattr(gate, "SESSIONS", self.sessions)
        entries = recording(case)
        if edit:
            entries = edit(entries)
        self.ctx = Ctx()
        self.gate = gate.Gate(self.ctx)
        self.asked: list = []
        self.map_at_prompt: list = []
        session = session_of(case)

        def at_prompt():
            path = self.sessions / session
            self.map_at_prompt.append(json.loads(path.read_text()) if path.exists() else None)

        before = {ask_at: lambda: self.asked.append(plugin(self, session))} if plugin else {}
        hook_entries = (protocol.HookEntry("h", more.pop("event", "before_tool"), more.pop("matcher", "shell"), hook, 10),) if hook else ()
        self.fake = FakeGateway(entries, before=before, at={"prompt.submit": at_prompt}, cut=cut)
        with self.fake:
            monkeypatch.setenv("FAKE_URL", self.fake.url)
            monkeypatch.setenv("FAKE_LOG", str(self.log))
            client = {"binary": FAKE, "profile": "work", **more.pop("client", {})}
            (folder / "work").mkdir()
            self.spec = spec(folder=str(folder / "work"), tmpdir=str(folder / "tmp"), title="T", hooks=hook_entries,
                             endpoint=more.pop("endpoint", None), tools=more.pop("tools", ()), mcp_servers=more.pop("mcp_servers", {}), resume=more.pop("resume", None), model="fake",
                             question_reply="no", client=client, tool_env={"A": "b", "HOOK_LOG": str(self.hook_log)}, **more)
            self.outcome = hermes.run(self.home, self.spec, secrets or {"hidden": [], "secret_env": {}})

    def sent(self, method):
        return [f["params"] for f in self.fake.seen if f["method"] == method]

    @property
    def events(self):
        return protocol.read_events(self.home)

    def tools(self):
        return [e for e in self.events if e["type"] == "tool"]

    @property
    def payloads(self):
        return [json.loads(line) for line in self.hook_log.read_text().splitlines()] if self.hook_log.exists() else []


def before_tool(tool="terminal", **args):
    args = args or {"command": "echo hi"}
    return lambda run, session: run.gate.pre_tool_call(tool_name=tool, args=args, session_id=session)


# --- the session -------------------------------------------------------------------------------------------------------

def test_session_created_with_profile_model_cwd(short, monkeypatch):
    run = Run(short, monkeypatch, "final")
    assert run.fake.problem is None
    [params] = run.sent("session.create")
    assert (params["profile"], params["model"], params["reasoning"], params["cwd"]) == ("work", "fake", "high", run.spec.folder)
    assert params["title"] == "T home" and "base_url" not in params      # unique: a create with a known title attaches to it
    assert run.events[0] == {"type": "session", "id": session_of("final")}
    assert run.outcome["session"] == session_of("final")


def test_hermes_session_gets_base_url_and_key(short, monkeypatch):
    key = short / "key"
    key.write_text("done")      # the word the model answers with, so a missing mask shows
    run = Run(short, monkeypatch, "final", endpoint=protocol.Endpoint("http://x/v1", str(key)))
    [params] = run.sent("session.create")
    assert (params["base_url"], params["api_key"]) == ("http://x/v1", "done")
    assert "all done" not in (run.home / "events.jsonl").read_text()


def test_endpoint_key_change_read_at_next_start(short, monkeypatch):
    key = short / "key"
    key.write_text("first-key\n")
    endpoint = protocol.Endpoint("http://x/v1", str(key))
    assert Run(short, monkeypatch, "final", endpoint=endpoint).sent("session.create")[0]["api_key"] == "first-key"
    key.write_text("second-key\n")
    assert Run(short, monkeypatch, "final", endpoint=endpoint).sent("session.create")[0]["api_key"] == "second-key"


def test_no_key_in_argv_run_json_events_outcome_journal(short, monkeypatch):
    key = short / "key"
    key.write_text("synthetic-endpoint-key\n")
    run = Run(short, monkeypatch, "final", endpoint=protocol.Endpoint("http://x/v1", str(key)))
    assert run.sent("session.create")[0]["api_key"] == "synthetic-endpoint-key"       # only in the create parameters
    leaked = [path.name for path in run.home.rglob("*") if path.is_file() and "synthetic-endpoint-key" in path.read_text(errors="replace")]
    assert leaked == [] and "synthetic-endpoint-key" not in run.log.read_text()      # run folder (events, outcome) and the clients' argv


def test_no_profile_means_the_default_profile(short, monkeypatch):
    run = Run(short, monkeypatch, "final", client={"profile": ""}, endpoint=protocol.Endpoint("http://x/v1", None))
    [params] = run.sent("session.create")
    assert "profile" not in params and "api_key" not in params and params["base_url"] == "http://x/v1"


def test_session_model_is_the_client_model_not_the_provider_word(short, monkeypatch):
    run = Run(short, monkeypatch, "final", client={"model": "plain"})
    assert run.sent("session.create")[0]["model"] == "plain"


def test_map_file_before_first_prompt(short, monkeypatch):
    run = Run(short, monkeypatch, "final", client={"hook_wait": 7})
    [found] = run.map_at_prompt
    assert found == {"socket": str(run.home / "adapter.sock"), "hook_wait": 7, "plugin": gate.PLUGIN,
                     "env_names": ["A", "HOOK_LOG", "PYTHONPATH", "TMPDIR", "VATAGA_RUN_HOME"]}


def test_map_file_removed_on_exit(short, monkeypatch):
    run = Run(short, monkeypatch, "final")
    assert run.map_at_prompt[0] and list(run.sessions.iterdir()) == [] and not (run.home / "adapter.sock").exists()


def test_map_file_kept_when_gateway_lost_during_turn(short, monkeypatch):
    """The turn may still run in the gateway: its calls stay refused (the map names a socket nobody serves)."""
    with pytest.raises(hermes.hermes_gateway.GatewayError):
        Run(short, monkeypatch, "final", cut="message.complete")
    [sessions] = short.glob("*/sessions")
    assert [p.name for p in sessions.iterdir()] == [session_of("final")]
    monkeypatch.setattr(gate, "SESSIONS", sessions)
    assert gate.Gate(Ctx()).pre_tool_call(tool_name="terminal", args={"command": "ls"}, session_id=session_of("final"))["action"] == "block"


# --- the plugin's socket -------------------------------------------------------------------------------------------------

def test_terminal_judged_as_shell(short, monkeypatch):
    run = Run(short, monkeypatch, "allow", plugin=before_tool(command="echo hi", workdir="/elsewhere"), hook="log")
    [payload] = run.payloads
    assert (payload["hook_event_name"], payload["tool_name"]) == ("PreToolUse", "Bash")
    assert payload["tool_input"] == {"command": "echo hi", "workdir": "/elsewhere"}
    assert payload["cwd"] == run.spec.folder and payload["session_id"] == session_of("allow")
    [tool] = run.tools()
    assert (tool["name"], tool["kind"], tool["decision"]) == ("terminal", "shell", "allow") and len(tool["output_sha"]) == 64


@pytest.mark.parametrize("tool,args,kind,name,path", [
    ("read_file", {"path": "/w/a"}, "read", "Read", "/w/a"),
    ("write_file", {"path": "a.txt", "content": "x"}, "edit", "Edit", "a.txt"),
    ("patch", {"mode": "patch", "patch": "*** Begin Patch\n*** Update File: b.txt\n*** End Patch\n"}, "edit", "Edit", "b.txt"),
])
def test_file_tools_judged_by_kind(short, monkeypatch, tool, args, kind, name, path):
    run = Run(short, monkeypatch, "allow", plugin=before_tool(tool, **args), hook="log", matcher=kind)
    [payload] = run.payloads
    assert payload["tool_name"] == name and payload["tool_input"]["file_path"] == path


def test_socket_before_tool_runs_hooks(short, monkeypatch):
    run = Run(short, monkeypatch, "deny", plugin=before_tool(), hook="deny_exit_2")
    assert run.asked == [{"action": "block", "message": "no shell today"}]
    [tool] = run.tools()
    assert (tool["decision"], tool["output_sha"], tool["input"]["command"]) == ("deny", None, "echo hi")


def test_hook_crash_refuses(short, monkeypatch):
    run = Run(short, monkeypatch, "deny", plugin=before_tool(), hook="crash")
    assert run.asked[0]["action"] == "block" and run.asked[0]["message"].startswith("hook h failed")


def test_after_tool_replaces_output(short, monkeypatch):
    def after(run, session):
        return run.gate.transform_tool_result(tool_name="terminal", args={"command": "echo hi"}, session_id=session,
                                              result=json.dumps({"output": "hi", "exit_code": 0, "error": None}))
    run = Run(short, monkeypatch, "allow", plugin=after, ask_at="tool.complete", hook="rewrite_output", event="after_tool")
    [answer] = run.asked
    assert answer == "{'stdout': 'hi', 'stderr': ''}+x"      # a hook's text replaces the result as it is


def test_socket_env_has_tool_and_secret_env(short, monkeypatch):
    def env(run, session):
        run.gate.pre_tool_call(tool_name="terminal", args={"command": "echo hi"}, session_id=session)
        [(names, resolver)] = run.ctx.resolvers
        return names, resolver(session)
    run = Run(short, monkeypatch, "allow", plugin=env, secrets={"hidden": [], "secret_env": {"TOKEN": "synthetic-secret"}})
    [(names, found)] = run.asked
    assert sorted(found) == names
    assert found["A"] == "b" and found["TOKEN"] == "synthetic-secret" and found["TMPDIR"] == run.spec.tmpdir
    assert found["VATAGA_RUN_HOME"] == str(run.home) and found["PYTHONPATH"] == str(Path(vataga.__file__).resolve().parent.parent)


def test_secret_masked_in_events(short, monkeypatch):
    run = Run(short, monkeypatch, "allow", plugin=before_tool(command="echo synthetic-secret"), hook="deny_exit_2",
              secrets={"hidden": ["synthetic-secret"], "secret_env": {}})
    assert run.tools() and "synthetic-secret" not in (run.home / "events.jsonl").read_text()


def test_secret_masked_with_endpoint_without_key_file(short, monkeypatch):
    run = Run(short, monkeypatch, "allow", plugin=before_tool(command="echo synthetic-secret synthetic-env"), hook="deny_exit_2",
              endpoint=protocol.Endpoint("http://x/v1", None),
              secrets={"hidden": ["synthetic-secret"], "secret_env": {"K": "synthetic-env"}})
    assert run.tools()
    written = (run.home / "events.jsonl").read_text() + json.dumps(run.outcome)
    assert "synthetic-secret" not in written and "synthetic-env" not in written


def test_unknown_socket_request_gets_no_answer(short, monkeypatch):
    def ask(run, session):
        with socket.socket(socket.AF_UNIX) as conn:
            conn.connect(str(run.home / "adapter.sock"))
            conn.sendall(b'{"op": "nope"}\n')
            return conn.recv(100)
    assert Run(short, monkeypatch, "allow", plugin=ask).asked == [b""]


# --- questions, results, usage -------------------------------------------------------------------------------------------

def test_clarify_answered_with_reply(short, monkeypatch):
    run = Run(short, monkeypatch, "clarify")
    assert run.fake.problem is None
    [answer] = run.sent("clarify.respond")
    assert answer["answer"] == "no" and answer["prompt_id"] and answer["execution_generation"] == 1
    [question] = [e for e in run.events if e["type"] == "question"]
    assert question == {"type": "question", "text": "Which one?", "options": ["A (Recommended)", "B"], "reply": "no"}


def test_approval_answer_setting(short, monkeypatch):
    assert Run(short, monkeypatch, "approval").sent("approval.respond")[0]["choice"] == "deny"
    assert Run(short, monkeypatch, "approval", client={"approval_answer": "allow"}).sent("approval.respond")[0]["choice"] == "once"


def test_final_message_validated(short, monkeypatch):
    run = Run(short, monkeypatch, "final")
    assert (run.outcome["verdict"], run.outcome["data"]) == ("done", GOOD)
    assert protocol.read_outcome(run.home) is None      # the outcome file is the CLI's to write


def test_result_retry_then_failed(short, monkeypatch):
    run = Run(short, monkeypatch, "retry")
    first, second = [p["text"] for p in run.sent("prompt.submit")]
    assert first == "go" and "not a valid result" in second
    assert run.outcome["verdict"] == "done"
    run = Run(short, monkeypatch, "retry_failed")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["data"]["errors"] == ["data: 'summary' is a required property", "verdict: 'nope' is not one of ['done', 'split']"]
    run = Run(short, monkeypatch, "retry", result_retries=0)
    assert run.outcome["verdict"] == "failed" and len(run.sent("prompt.submit")) == 1


def test_chat_kind_no_validation(short, monkeypatch):
    run = Run(short, monkeypatch, "chat", kind="chat")
    assert (run.outcome["verdict"], run.outcome["data"]) == ("replied", {})
    assert [e["text"] for e in run.events if e["type"] == "message"] == ["just a reply"]
    assert len(run.sent("prompt.submit")) == 1


def test_usage_event(short, monkeypatch):
    run = Run(short, monkeypatch, "allow")
    usage = {"input": 22, "output": 14, "cache_read": 0, "cache_write": 0, "reasoning": 0}
    assert run.outcome["usage"] == usage
    assert [e for e in run.events if e["type"] == "usage"] == [{"type": "usage", **usage}]


# --- resume -------------------------------------------------------------------------------------------------------------

def test_resume_keeps_gate(short, monkeypatch):
    session = session_of("resume")
    run = Run(short, monkeypatch, "resume", resume=session, plugin=before_tool(), hook="deny_exit_2")
    assert run.fake.problem is None and run.sent("session.resume") == [{"profile": "work", "session_id": session}]
    assert run.map_at_prompt[0]["socket"] == str(run.home / "adapter.sock")
    assert run.asked == [{"action": "block", "message": "no shell today"}]
    assert run.outcome["usage"]["input"] == 22          # this run's part of the session's 44


def test_resume_supplies_the_endpoint_key_again(short, monkeypatch):
    key = short / "key"
    key.write_text("synthetic-key")
    run = Run(short, monkeypatch, "resume", resume=session_of("resume"), endpoint=protocol.Endpoint("http://x/v1", str(key)))
    assert run.sent("session.resume")[0]["api_key"] == "synthetic-key"


# --- the gateway, describe ------------------------------------------------------------------------------------------------

def test_gateway_started_without_run_token(short, monkeypatch):
    for name in ("VATAGA_RUN", "AGENT_DIR", "TMPDIR"):
        monkeypatch.setenv(name, "synthetic")
    monkeypatch.setenv("FAKE_STOPPED", "1")
    monkeypatch.setenv("FAKE_ENV", "VATAGA_RUN,AGENT_DIR,TMPDIR")
    run = Run(short, monkeypatch, "final")
    plain, start = [json.loads(line) for line in run.log.read_text().splitlines()]
    assert plain["argv"] == ["-p", "work", "gateway", "attach", "--json"]
    assert start["argv"][:6] == ["-p", "work", "gateway", "attach", "--json", "--start"]
    for started in (plain, start):
        assert started["env"] == {"VATAGA_RUN": None, "AGENT_DIR": None, "TMPDIR": None} and started["cwd"] == str(Path.home())


def test_describe_reports_plugin_and_isolates_false(short, monkeypatch):
    with FakeGateway(recording("describe")) as fake:
        monkeypatch.setenv("FAKE_URL", fake.url)
        monkeypatch.setenv("FAKE_LOG", str(short / "log"))
        found = hermes.describe({"binary": FAKE, "profile": "work"})
    assert fake.problem is None
    assert found["capabilities"] == {"isolates": False, "endpoint": True, "mcp": False, "usage": True, "limits": False,
                                     "events": ["before_tool", "after_tool", "prompt"]}
    assert (found["protocol"], found["plugin"], found["hook_timeout"], found["version"]) == (1, gate.PLUGIN, 30, "1.0.4")
    assert "test-driven-development" in found["skills"]


@pytest.mark.parametrize("set_to,expected", [("45", 45), ("0", None)])
def test_describe_hook_timeout_of_the_profile(short, monkeypatch, set_to, expected):
    monkeypatch.setenv("FAKE_HOOK_TIMEOUT", set_to)
    monkeypatch.setenv("FAKE_LOG", str(short / "log"))
    with FakeGateway(recording("describe")) as fake:
        monkeypatch.setenv("FAKE_URL", fake.url)
        assert hermes.describe({"binary": FAKE})["hook_timeout"] == expected


def test_describe_plugin_null_when_not_loaded(short, monkeypatch):
    entries = recording("describe")
    for _, frame in entries:
        if "plugins" in (frame.get("result") or {}):
            frame["result"]["plugins"] = [p for p in frame["result"]["plugins"] if p["name"] != "vataga"]
    monkeypatch.setenv("FAKE_LOG", str(short / "log"))
    with FakeGateway(entries) as fake:
        monkeypatch.setenv("FAKE_URL", fake.url)
        assert hermes.describe({"binary": FAKE})["plugin"] is None


def describe_with_catalog(short, monkeypatch, **changed):
    """`describe` over the recording, the answer of `commands.catalog` changed by `changed`."""
    entries = recording("describe")
    catalog = next(frame["result"] for _, frame in entries if "skill_count" in (frame.get("result") or {}))
    catalog.update({key: value(catalog[key]) for key, value in changed.items()})
    monkeypatch.setenv("FAKE_LOG", str(short / "log"))
    with FakeGateway(entries) as fake:
        monkeypatch.setenv("FAKE_URL", fake.url)
        return hermes.describe({"binary": FAKE, "profile": "work"}), fake


def test_describe_lists_the_skills_of_plugins_too(short, monkeypatch):
    row = {"usage": 0, "origin": "local"}
    found, fake = describe_with_catalog(short, monkeypatch, skills=lambda skills: {**skills, "/superpowers:verification-before-completion": row})
    assert fake.problem is None
    assert "superpowers:verification-before-completion" in found["skills"] and "test-driven-development" in found["skills"]
    assert not [name for name in found["skills"] if name.startswith("/")]
    assert [frame["params"] for frame in fake.seen if frame["method"] == "commands.catalog"] == [{"profile": "work"}]


def test_describe_fails_when_hermes_cannot_tell_the_skills_of_plugins(short, monkeypatch):
    with pytest.raises(RuntimeError, match="no module named x"):
        describe_with_catalog(short, monkeypatch, plugin_discovery_error=lambda _: "no module named x")


# --- the program ------------------------------------------------------------------------------------------------------------

def test_sigterm_interrupts(short):
    """The real adapter program: SIGTERM during a turn interrupts it, the outcome says `stopped` and the exit is 0."""
    home = short / "run"
    home.mkdir()
    protocol.write_run(home, spec(folder=str(short), tmpdir=str(short), hooks=(), endpoint=None, tools=(), mcp_servers={}, resume=None,
                                  model="fake", client={"binary": FAKE, "profile": "work"}, title="T"))
    with FakeGateway(recording("interrupt")) as fake:
        env = {**os.environ, "HOME": str(short), "FAKE_URL": fake.url, "FAKE_LOG": str(short / "log"),
               "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}
        adapter = subprocess.Popen([sys.executable, "-P", "-m", "vataga.agents.hermes", "run", str(home)], env=env, stdin=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        adapter.stdin.write(json.dumps({"hidden": [], "secret_env": {}}))
        adapter.stdin.close()
        deadline = time.monotonic() + 30
        while not any(f["method"] == "prompt.submit" for f in fake.seen) and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)
        adapter.send_signal(signal.SIGTERM)
        with adapter.stderr:
            assert adapter.wait(timeout=30) == 0, adapter.stderr.read()
    assert fake.problem is None and [f["method"] for f in fake.seen] == ["session.create", "prompt.submit", "session.interrupt"]
    assert protocol.read_outcome(home)["verdict"] == "stopped" and (home / "exit").read_text() == "0"
    assert list((short / ".local" / "state" / "vataga" / "hermes-sessions").iterdir()) == []


# --- the failure kind of a failed turn ---------------------------------------------------------------------------

@pytest.mark.parametrize("code,kind,scope", [
    ("rate_limit", "limit", None),
    ("upstream_rate_limit", "limit", "model"),
    ("free_plan_limit", "limit", "provider"),
    ("usage_window", "limit", "provider"),
    ("free_tier_rate_limited", "limit", "provider"),
    ("free_tier_at_capacity", "unavailable", None),
    ("free_tier_outage", "unavailable", None),
    ("overloaded", "unavailable", None),
    ("server_error", "unavailable", None),
    ("timeout", "unavailable", None),
    ("stream_drop", "unavailable", None),
    ("upstream_blocked", "unavailable", "model"),
    ("region_blocked", "unavailable", "model"),
    ("provider_policy_blocked", "unavailable", "model"),
    ("auth_permanent", "auth", "provider"),
    ("billing", "auth", "provider"),
    ("billing_unverified", "auth", "provider"),
    ("auth", "auth", "provider"),
    ("free_tier_refused", "auth", "provider"),
    ("model_entitlement", "auth", "model"),
    ("model_not_found", "auth", "model"),
    ("context_overflow", "too large", "model"),
    ("payload_too_large", "too large", "model"),
    ("long_context_tier", "too large", "model"),
    ("format_error", "client", None),
])
def test_hermes_failure_table(code, kind, scope):
    failure = hermes._hermes_failure({"code": code}, "the provider said no")
    assert (failure["kind"], failure["scope"]) == (kind, scope)
    assert failure["stage"] is None and failure["retry_after"] is None


def test_hermes_free_tier_limit_drops_retry_after_and_checks_its_type():
    free = hermes._hermes_failure({"code": "free_tier_rate_limited", "resets_at": 1900000000}, "slow down")
    assert free["kind"] == "limit" and free["retry_after"] is None
    assert hermes._hermes_failure({"code": "rate_limit", "resets_at": 1900000000}, "x")["retry_after"] == 1900000000
    assert hermes._hermes_failure({"code": "rate_limit", "resets_at": "soon"}, "x")["retry_after"] is None


def test_hermes_unknown_code_with_a_5xx_is_unavailable():
    assert hermes._hermes_failure({"code": "unknown"}, "HTTP 502: bad gateway")["kind"] == "unavailable"
    assert hermes._hermes_failure({"code": "unknown"}, "HTTP 429: rate limited")["kind"] == "client"


def test_hermes_http_status_without_a_classification():
    def status(text):
        return hermes._hermes_failure(None, text)
    assert (status("HTTP 429: rate limited")["kind"], status("HTTP 429: rate limited")["scope"]) == ("limit", None)
    assert (status("HTTP 403: forbidden")["kind"], status("HTTP 403: forbidden")["scope"]) == ("unavailable", "model")
    assert (status("HTTP 413: too large")["kind"], status("HTTP 413: too large")["scope"]) == ("too large", None)
    assert (status("HTTP 502: bad gateway")["kind"], status("HTTP 502: bad gateway")["scope"]) == ("unavailable", None)
    assert status("the client gave up")["kind"] == "client"


def test_hermes_failure_detail_is_capped():
    failure = hermes._hermes_failure({"code": "rate_limit"}, "x" * 900)
    assert len(failure["detail"]) == 500


def test_failed_429_recording_is_a_limit(short, monkeypatch):
    """The recorded turn of a stock Hermes against a provider that answered 429: its code is `rate_limit`, so the run is a limit of no scope."""
    run = Run(short, monkeypatch, "failed_429")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "limit" and run.outcome["failure"]["scope"] is None
    assert run.outcome["failure"]["detail"].startswith("custom rate-limited")


def test_failed_turn_without_a_classification_reads_the_http_status(short, monkeypatch):
    def edit(entries):
        found = []
        for who, frame in entries:
            if who == "server" and (frame.get("params") or {}).get("type") == "message.complete":
                payload = {**frame["params"]["payload"], "error_surface": None, "error": "HTTP 502: bad gateway", "text": "different message"}
                frame = {**frame, "params": {**frame["params"], "payload": payload}}
            found.append([who, frame])
        return found
    run = Run(short, monkeypatch, "failed_429", edit=edit)
    assert run.outcome["failure"]["kind"] == "unavailable" and run.outcome["failure"]["scope"] is None
    assert run.outcome["failure"]["detail"] == "HTTP 502: bad gateway"


def test_failed_503_recording_is_unavailable(short, monkeypatch):
    """The recorded turn of a stock Hermes against a provider that answered 503: its code is `overloaded`, so the run is unavailable."""
    run = Run(short, monkeypatch, "failed_503")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "unavailable" and run.outcome["failure"]["scope"] is None
    assert "HTTP 503" in run.outcome["failure"]["detail"]


def test_failed_413_recording_is_too_large(short, monkeypatch):
    """The recorded turn of a stock Hermes against a provider that answered 413: its code is `context_overflow`, so the run is too large for the model."""
    run = Run(short, monkeypatch, "failed_413")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "too large" and run.outcome["failure"]["scope"] == "model"


def test_a_nous_free_plan_429_is_a_free_plan_limit():
    """What a stock Hermes gives for the night's case: a 429 of the Nous Portal's free models is classified `free_plan_limit`
    (the gateway stamps the free plan on the 429 and `error_surface._with_limit_details` renames the code), which the table
    reads as a limit of the provider. The recordings above use a plain custom provider, so they show `rate_limit`."""
    assert hermes._HERMES_FAILURES["free_plan_limit"] == ("limit", "provider")
    assert hermes._hermes_failure({"code": "free_plan_limit", "resets_at": 1900000000}, "HTTP 429: free plan") == {
        "kind": "limit", "scope": "provider", "retry_after": 1900000000, "stage": None, "detail": "HTTP 429: free plan"}


def test_invalid_result_failure_kind(short, monkeypatch):
    run = Run(short, monkeypatch, "retry", result_retries=0)
    assert run.outcome["failure"]["kind"] == "no result"


def test_refused_resume_reports_stage(short, monkeypatch):
    def refuse(entries):
        for who, frame in entries:
            if who == "server" and frame.get("id") == 1 and "result" in frame:
                frame.pop("result")
                frame["error"] = {"code": -32000, "message": "session missing"}
                break
        return entries

    run = Run(short, monkeypatch, "resume", edit=refuse, resume=session_of("resume"))
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "client"
    assert run.outcome["failure"]["stage"] == "resume"
    assert "session missing" in run.outcome["failure"]["detail"]
