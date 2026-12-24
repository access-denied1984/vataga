import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import vataga
from vataga.agents import codex, hooks, protocol
from tests.agents.specs import spec
from tests.collector import as_given

HERE = Path(__file__).parent
DATA = HERE / "data"
FIX = HERE / "fixtures"
FAKE = str(HERE / "fake_app_server.py")


@pytest.fixture(autouse=True)
def fixture_hooks(monkeypatch):
    monkeypatch.setattr(hooks, "_argv", lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py"), *words[1:]])
    yield
    protocol.hide([])


def recording(name):
    return [json.loads(line) for line in (DATA / f"codex_{name}.jsonl").read_text().splitlines()]


def kind(entry):
    return entry[1].get("method") or "response"


class Run:
    """One adapter run against the replay of a recording; `seen` is every message the adapter sent to the app-server."""

    def __init__(self, tmp_path, monkeypatch, case, edit=None, hook=None, matcher="shell", secrets=None, **more):
        tmp_path = Path(tempfile.mkdtemp(dir=tmp_path))     # a test may run several times
        entries = recording(case)
        if edit:
            entries = edit(entries)
        (tmp_path / "case.jsonl").write_text("\n".join(json.dumps(e) for e in entries) + "\n")
        self.log = tmp_path / "fake.log"
        self.hook_log = tmp_path / "hook.log"
        self.home = tmp_path / "home"
        self.home.mkdir(exist_ok=True)
        monkeypatch.setenv("FAKE_CASE", str(tmp_path / "case.jsonl"))
        monkeypatch.setenv("FAKE_LOG", str(self.log))
        monkeypatch.setenv("FAKE_ENV", "VATAGA_MODEL_KEY,TMPDIR,PYTHONPATH,A")
        entries_h = (protocol.HookEntry("h", "before_tool", matcher, hook, 10),) if hook else ()
        client = more.pop("client", {})
        (tmp_path / "work").mkdir(exist_ok=True)
        self.spec = spec(folder=str(tmp_path / "work"), tmpdir=str(tmp_path / "tmp"), title=more.pop("title", "T"), hooks=more.pop("hooks", entries_h), endpoint=more.pop("endpoint", None),
                         tools=more.pop("tools", ()), mcp_servers=more.pop("mcp_servers", {}), resume=more.pop("resume", None), model="m", question_reply="no",
                         client={"binary": FAKE, **client}, tool_env={"A": "b", "HOOK_LOG": str(self.hook_log)}, **more)
        self.outcome = codex.run(self.home, self.spec, secrets or {"hidden": [], "secret_env": {}})

    @property
    def lines(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    @property
    def seen(self):
        return self.lines[1:]

    def sent(self, method):
        return [m for m in self.seen if m.get("method") == method]

    def results(self):
        return [m for m in self.seen if "method" not in m]

    @property
    def events(self):
        return protocol.read_events(self.home)

    @property
    def payloads(self):
        return [json.loads(line) for line in self.hook_log.read_text().splitlines()] if self.hook_log.exists() else []


def session_of(case):
    return next(e[1]["result"]["thread"]["id"] for e in recording(case) if e[0] == "server" and "thread" in (e[1].get("result") or {}))


def test_thread_started_session_event(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "final")
    assert run.events[0] == {"type": "session", "id": session_of("final")}
    assert run.outcome["session"] == session_of("final")


def test_every_command_judged(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "allow", hook="log")
    [payload] = run.payloads
    assert payload["hook_event_name"] == "PreToolUse" and payload["tool_name"] == "Bash" and payload["tool_input"]["command"] == "ls"
    assert {"id": 0, "result": {"decision": "accept"}} in run.results()
    [tool] = [e for e in run.events if e["type"] == "tool"]
    assert tool["kind"] == "shell" and tool["decision"] == "allow" and tool["input"]["command"] == "ls"
    assert run.outcome["verdict"] == "done"


def test_decline_message_reaches_model(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "decline", hook="deny_exit_2")
    [steer] = run.sent("turn/steer")
    turn = next(m["params"]["turnId"] for m in (e[1] for e in recording("decline")) if m.get("method") == "item/commandExecution/requestApproval")
    assert steer["params"] == {"threadId": session_of("decline"), "expectedTurnId": turn, "input": [{"type": "text", "text": "no shell today"}]}
    assert {"id": 0, "result": {"decision": "decline"}} in run.results()
    assert run.seen.index(steer) < run.seen.index({"id": 0, "result": {"decision": "decline"}})
    [tool] = [e for e in run.events if e["type"] == "tool"]
    assert tool["decision"] == "deny" and tool["output_sha"] is None


def test_hook_crash_refuses(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "decline", hook="crash")
    assert run.sent("turn/steer")[0]["params"]["input"][0]["text"].startswith("hook h failed")
    assert {"id": 0, "result": {"decision": "decline"}} in run.results()


def test_file_change_judged_as_edit(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "filechange", hook="deny_log", matcher="edit")
    [payload] = run.payloads
    assert payload["tool_name"] == "Edit" and payload["tool_input"]["file_path"] == "/work/note.txt"
    assert {"id": 0, "result": {"decision": "decline"}} in run.results()
    assert run.sent("turn/steer")[0]["params"]["input"][0]["text"] == "no edits today"
    assert [e["kind"] for e in run.events if e["type"] == "tool"] == ["edit"]


def test_command_cwd_into_workdir(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "allow", hook="log")
    [payload] = run.payloads
    assert payload["tool_input"]["workdir"] == "/work" and payload["cwd"] == run.spec.folder and payload["session_id"] == session_of("allow")
    assert payload["tool_input"]["command"] == "ls"     # not the server's `/bin/bash -lc ls`


def test_final_message_json_validated(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "final")
    assert run.outcome["verdict"] == "done" and run.outcome["data"] == {"summary": "all done"}
    assert protocol.read_outcome(run.home) is None      # the outcome file is the CLI's to write
    assert run.events[-1]["type"] in ("message", "limits", "usage")


def test_result_retry_then_failed(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "retry")
    first, second = [m["params"]["input"][0]["text"] for m in run.sent("turn/start")]
    assert first == "go" and "not a valid result" in second and "not a JSON object" in second
    assert run.outcome["verdict"] == "done"
    run = Run(tmp_path, monkeypatch, "retry_failed")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["data"]["errors"] == ["data: 'summary' is a required property", "verdict: 'nope' is not one of ['done', 'split']"]
    run = Run(tmp_path, monkeypatch, "retry", result_retries=0)
    assert run.outcome["verdict"] == "failed" and len(run.sent("turn/start")) == 1
    assert "not a JSON object" in run.outcome["data"]["errors"][0]


def test_no_output_schema_sent(tmp_path, monkeypatch):
    for case in ("final", "chat"):
        run = Run(tmp_path, monkeypatch, case, kind="chat" if case == "chat" else "role")
        assert run.sent("turn/start") and all("outputSchema" not in m["params"] for m in run.sent("turn/start"))


def test_user_input_answered(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "user_input")
    assert {"id": 0, "result": {"answers": {"q1": {"answers": ["no"]}}}} in run.results()
    [question] = [e for e in run.events if e["type"] == "question"]
    assert question == {"type": "question", "text": "Which one?", "options": ["A"], "reply": "no"}


def test_other_requests_declined(tmp_path, monkeypatch):
    asks = [(100, "item/permissions/requestApproval"), (101, "mcpServer/elicitation/request"), (102, "execCommandApproval"),
            (103, "applyPatchApproval"), (104, "item/somethingNew/request")]

    def edit(entries):
        at = next(i for i, e in enumerate(entries) if e[1].get("method") == "turn/started") + 1
        injected = [x for number, method in asks for x in (["server", {"id": number, "method": method, "params": {}}], ["client", {"id": number, "result": {}}])]
        return entries[:at] + injected + entries[at:]
    run = Run(tmp_path, monkeypatch, "final", edit=edit)
    answers = {m["id"]: m for m in run.results()}
    assert answers[100]["result"] == {"permissions": {}, "scope": "turn"}
    assert answers[101]["result"] == {"action": "decline"}
    assert answers[102]["result"] == answers[103]["result"] == {"decision": "denied"}
    assert "error" in answers[104] and run.outcome["verdict"] == "done"


def test_usage_summed(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "decline", hook="deny_exit_2")
    assert run.outcome["usage"] == {"input": 16, "output": 10, "cache_read": 4, "cache_write": 0, "reasoning": 2}
    assert len([e for e in run.events if e["type"] == "usage"]) == 2
    assert [e["type"] for e in run.events if e["type"] == "limits"] == ["limits", "limits"]


def test_sigterm_interrupts(tmp_path, monkeypatch):
    """The real adapter program: SIGTERM during a turn interrupts it, the outcome says `stopped` and the exit is 0."""
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "fake.log"
    protocol.write_run(home, spec(folder=str(tmp_path), tmpdir=str(tmp_path), hooks=(), endpoint=None, tools=(), mcp_servers={}, resume=None, model="m",
                                  client={"binary": FAKE}, title="T"))
    env = {**os.environ, "FAKE_CASE": str(DATA / "codex_interrupt.jsonl"), "FAKE_LOG": str(log),
           "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}
    proc = subprocess.Popen([sys.executable, "-P", "-m", "vataga.agents.codex", "run", str(home)], stdin=subprocess.PIPE, env=env, text=True,
                            stderr=subprocess.PIPE)
    proc.stdin.write("{}")
    proc.stdin.close()
    deadline = time.time() + 20
    while time.time() < deadline and not (log.exists() and "turn/start" in log.read_text()):
        time.sleep(0.05)
    time.sleep(0.5)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 0, proc.stderr.read()
    assert protocol.read_outcome(home)["verdict"] == "stopped"
    assert "turn/interrupt" in log.read_text()


def test_sandbox_by_permission(tmp_path, monkeypatch):
    def started(run):
        assert run.sent("thread/start")[0]["params"]["cwd"] == run.spec.folder
        return run.sent("thread/start")[0]["params"]
    write = started(Run(tmp_path, monkeypatch, "final", permission="write"))
    read = started(Run(tmp_path, monkeypatch, "final", permission="read"))
    assert (write["sandbox"], read["sandbox"]) == ("danger-full-access", "workspace-write")
    assert write["approvalPolicy"] == "untrusted" and write["approvalsReviewer"] == "user"
    set_modes = started(Run(tmp_path, monkeypatch, "final", permission="read", client={"read_mode": "read-only", "approval_policy": {"granular": {"rules": True}}}))
    assert set_modes["sandbox"] == "read-only" and set_modes["approvalPolicy"] == {"granular": {"rules": True}}
    assert started(Run(tmp_path, monkeypatch, "final", client={"approval_policy": "on-request"}))["approvalPolicy"] == "on-request"


def test_thread_named_after_role(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "final", title="worker #5")
    assert run.sent("thread/name/set")[0]["params"] == {"threadId": session_of("final"), "name": "worker #5"}
    assert run.sent("turn/start")[0]["params"]["effort"] == "high" and run.sent("thread/start")[0]["params"]["model"] == "m"


def test_resume_keeps_gate(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "resume", hook="deny_exit_2", resume=session_of("resume"), permission="read")
    [resumed] = run.sent("thread/resume")
    assert run.sent("thread/start") == []
    started = {"threadId": session_of("resume"), "model": "m", "cwd": run.spec.folder, "sandbox": "workspace-write", "approvalPolicy": "untrusted",
               "approvalsReviewer": "user", "config": {}}
    assert resumed["params"] == started
    assert {"id": 0, "result": {"decision": "decline"}} in run.results() and run.sent("turn/steer")[0]["params"]["input"][0]["text"] == "no shell today"


def test_describe_skills_list(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CASE", str(DATA / "codex_describe.jsonl"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    found = codex.describe({"binary": FAKE})
    assert found["protocol"] == 1 and found["skills"] == ["create-statusline", "imagegen", "openai-docs", "review-agent", "skill-creator", "skill-installer"]
    assert found["capabilities"] == {"isolates": True, "endpoint": True, "mcp": True, "usage": True, "limits": True, "events": ["before_tool", "prompt"]}
    assert found["version"] == "0.178.0" and found["plugin"] is None


def test_limits_reads_rate_limits(tmp_path, monkeypatch):
    # No recording of an account that is logged in exists (the temporary CODEX_HOME has none): the real refusal is recorded, the answer is
    # the schema's GetAccountRateLimitsResponse written by hand.
    with pytest.raises(codex.AppServerError, match="authentication required"):
        monkeypatch.setenv("FAKE_CASE", str(DATA / "codex_limits.jsonl"))
        monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
        codex.limits({"binary": FAKE})
    entries = recording("limits")
    entries[-1] = ["server", {"id": 2, "result": {"ordinaryUsageAllowed": False, "rateLimits": {
        "primary": {"usedPercent": 41, "resetsAt": 1800000000, "windowDurationMins": 300}, "secondary": None,
        "credits": {"hasCredits": True, "unlimited": False}, "rateLimitReachedType": "primary", "spendControlReached": False}}}]
    (tmp_path / "case.jsonl").write_text("\n".join(json.dumps(e) for e in entries))
    monkeypatch.setenv("FAKE_CASE", str(tmp_path / "case.jsonl"))
    assert codex.limits({"binary": FAKE}) == {
        "windows": [{"kind": "primary", "percent": 41, "resets_at": "2027-01-15T08:00:00+00:00"}],
        "credits": {"ordinary_allowed": False, "reached_type": "primary", "spend_control_reached": False, "has_credits": True}}


def test_secret_masked_in_events(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("synthetic-endpoint-key\n")

    def edit(entries):
        return json.loads(json.dumps(entries).replace("just a reply", "leak synthetic-endpoint-key and tok-9"))
    run = Run(tmp_path, monkeypatch, "chat", edit=edit, kind="chat", endpoint=protocol.Endpoint("http://x/v1", str(key)),
              secrets={"hidden": [], "secret_env": {"K": "tok-9"}})
    text = (run.home / "events.jsonl").read_text() + json.dumps(codex.protocol.masked(run.outcome))
    assert "synthetic-endpoint-key" not in text and "tok-9" not in text and "leak ***" in text
    # the key travels in the server's environment, never on its command line or in the thread's config
    argv_line = run.lines[0]
    assert argv_line["env"]["VATAGA_MODEL_KEY"] == "synthetic-endpoint-key" and "synthetic-endpoint-key" not in json.dumps(argv_line["argv"])
    config = run.sent("thread/start")[0]["params"]["config"]
    assert config["model_providers"]["vataga"] == {"name": "vataga", "base_url": "http://x/v1", "wire_api": "responses", "env_key": "VATAGA_MODEL_KEY"}
    assert "synthetic-endpoint-key" not in json.dumps(run.seen)
    assert argv_line["env"]["A"] == "b" and argv_line["env"]["TMPDIR"] == run.spec.tmpdir
    assert as_given(argv_line["env"])["PYTHONPATH"] == str(Path(vataga.__file__).resolve().parent.parent)


def test_codex_model_provider_env_key(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("synthetic-endpoint-key\n")
    run = Run(tmp_path, monkeypatch, "final", endpoint=protocol.Endpoint("http://x/v1", str(key)))
    [params] = [m["params"] for m in run.sent("thread/start")]
    assert params["modelProvider"] == "vataga"
    assert params["config"]["model_providers"] == {"vataga": {"name": "vataga", "base_url": "http://x/v1", "wire_api": "responses", "env_key": "VATAGA_MODEL_KEY"}}
    assert "synthetic-endpoint-key" not in json.dumps(run.seen) and run.lines[0]["env"]["VATAGA_MODEL_KEY"] == "synthetic-endpoint-key"


def test_codex_no_key_file_sets_no_env_key(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "final", endpoint=protocol.Endpoint("http://x/v1", None))
    provider = run.sent("thread/start")[0]["params"]["config"]["model_providers"]["vataga"]
    assert "env_key" not in provider and run.lines[0]["env"]["VATAGA_MODEL_KEY"] is None


def test_codex_resume_keeps_provider(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("synthetic-endpoint-key\n")
    run = Run(tmp_path, monkeypatch, "resume", hook="deny_exit_2", resume=session_of("resume"), permission="read",
              endpoint=protocol.Endpoint("http://x/v1", str(key)))
    [resumed] = [m["params"] for m in run.sent("thread/resume")]
    assert resumed["modelProvider"] == "vataga" and resumed["config"]["model_providers"]["vataga"]["env_key"] == "VATAGA_MODEL_KEY"
    assert run.lines[0]["env"]["VATAGA_MODEL_KEY"] == "synthetic-endpoint-key"


def test_codex_endpoint_key_change_read_at_next_start(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("first-key\n")
    endpoint = protocol.Endpoint("http://x/v1", str(key))
    assert Run(tmp_path, monkeypatch, "final", endpoint=endpoint).lines[0]["env"]["VATAGA_MODEL_KEY"] == "first-key"
    key.write_text("second-key\n")
    assert Run(tmp_path, monkeypatch, "final", endpoint=endpoint).lines[0]["env"]["VATAGA_MODEL_KEY"] == "second-key"


def test_codex_key_nowhere_but_the_server_environment(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("synthetic-endpoint-key\n")
    run = Run(tmp_path, monkeypatch, "final", endpoint=protocol.Endpoint("http://x/v1", str(key)))
    files = [path for path in run.home.rglob("*") if path.is_file()]
    assert files        # the run's own files: events, the hooks' socket data
    assert not [path for path in files if "synthetic-endpoint-key" in path.read_text(errors="replace")]
    assert "synthetic-endpoint-key" not in json.dumps(run.lines[0]["argv"])


def test_chat_kind_no_validation(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "chat", kind="chat")
    assert run.outcome == {"verdict": "replied", "data": {}, "session": session_of("chat"), "usage": run.outcome["usage"]}
    assert [e["text"] for e in run.events if e["type"] == "message"][-1] == "just a reply"
    assert len(run.sent("turn/start")) == 1


def test_prompt_hook_refuses_before_the_turn(tmp_path, monkeypatch):
    entry = protocol.HookEntry("p", "prompt", "", "deny_exit_2", 10)
    run = Run(tmp_path, monkeypatch, "final", hooks=(entry,))
    assert run.outcome["verdict"] == "failed" and run.outcome["data"]["errors"] == ["no shell today"] and run.sent("turn/start") == []


def test_describe_includes_enabled_plugin_skills(tmp_path, monkeypatch):
    entries = recording('describe')[:-2]
    entries += [
        ['client', {'id': 3, 'method': 'plugin/list', 'params': {}}],
        ['server', {'id': 3, 'result': {'marketplaces': [{'name': 'market', 'path': '/market', 'plugins': [
            {'name': 'superpowers', 'installed': True, 'enabled': True},
            {'name': 'disabled', 'installed': True, 'enabled': False},
            {'name': 'available', 'installed': False, 'enabled': False}]}]}}],
        ['client', {'id': 4, 'method': 'plugin/read', 'params': {'pluginName': 'superpowers', 'marketplacePath': '/market'}}],
        ['server', {'id': 4, 'result': {'plugin': {'skills': [
            {'name': 'test-driven-development', 'enabled': True},
            {'name': 'systematic-debugging', 'enabled': True}, {'name': 'hidden', 'enabled': False}]}}}],
    ]
    (tmp_path / 'case.jsonl').write_text('\n'.join(json.dumps(e) for e in entries))
    monkeypatch.setenv('FAKE_CASE', str(tmp_path / 'case.jsonl'))
    monkeypatch.setenv('FAKE_LOG', str(tmp_path / 'log'))
    skills = codex.describe({'binary': FAKE})['skills']
    assert set(skills) == {
        'create-statusline', 'imagegen', 'openai-docs', 'review-agent', 'skill-creator', 'skill-installer',
        'superpowers:test-driven-development', 'superpowers:systematic-debugging',
    }
    assert 'superpowers:hidden' not in skills


def _describe_with(tmp_path, monkeypatch, extra):
    entries = recording('describe')[:-2] + extra
    (tmp_path / 'case.jsonl').write_text('\n'.join(json.dumps(e) for e in entries))
    monkeypatch.setenv('FAKE_CASE', str(tmp_path / 'case.jsonl'))
    monkeypatch.setenv('FAKE_LOG', str(tmp_path / 'log'))
    return codex.describe({'binary': FAKE})['skills']


def test_describe_propagates_plugin_list_failure(tmp_path, monkeypatch):
    with pytest.raises(codex.AppServerError, match="plugin/list: boom"):
        _describe_with(tmp_path, monkeypatch, [
            ['client', {'id': 3, 'method': 'plugin/list', 'params': {}}],
            ['server', {'id': 3, 'error': {'code': -1, 'message': 'boom'}}]])


def test_describe_propagates_plugin_read_failure(tmp_path, monkeypatch):
    with pytest.raises(codex.AppServerError, match="plugin/read: boom"):
        _describe_with(tmp_path, monkeypatch, [
            ['client', {'id': 3, 'method': 'plugin/list', 'params': {}}],
            ['server', {'id': 3, 'result': {'marketplaces': [{'name': 'market', 'path': '/market', 'plugins': [
                {'name': 'broken', 'installed': True, 'enabled': True}]}]}}],
            ['client', {'id': 4, 'method': 'plugin/read', 'params': {'pluginName': 'broken', 'marketplacePath': '/market'}}],
            ['server', {'id': 4, 'error': {'code': -1, 'message': 'boom'}}]])


def test_describe_reads_a_remote_marketplace_plugin_by_name(tmp_path, monkeypatch):
    skills = _describe_with(tmp_path, monkeypatch, [
        ['client', {'id': 3, 'method': 'plugin/list', 'params': {}}],
        ['server', {'id': 3, 'result': {'marketplaces': [{'name': 'openai-curated-remote', 'plugins': [
            {'name': 'superpowers', 'installed': True, 'enabled': True}]}]}}],
        ['client', {'id': 4, 'method': 'plugin/read', 'params': {'pluginName': 'superpowers', 'remoteMarketplaceName': 'openai-curated-remote'}}],
        ['server', {'id': 4, 'result': {'plugin': {'skills': [{'name': 'verification-before-completion', 'enabled': True}]}}}]])
    assert 'superpowers:verification-before-completion' in skills


# --- the failure kind of a failed turn ---------------------------------------------------------------------------

def test_usage_limit_is_a_limit_of_the_provider(tmp_path, monkeypatch):
    """A hand-made turn (the frames of `codex_final` with the failure written in, not a recording) whose turn/completed error is
    `usageLimitExceeded`, with the spent window's reset. The error names are those of `CodexErrorInfo` in the schema of codex-cli 0.178.0
    (`codex app-server generate-json-schema`): usageLimitExceeded, unauthorized, contextWindowExceeded, serverOverloaded, internalServerError,
    and the httpConnectionFailed, responseStreamConnectionFailed, responseStreamDisconnected and responseTooManyFailedAttempts objects."""
    run = Run(tmp_path, monkeypatch, "usage_limit")
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"] == {"kind": "limit", "scope": "provider", "retry_after": 1900000000,
                                      "stage": None, "detail": "usage limit exceeded"}


@pytest.mark.parametrize("info,kind,scope", [("unauthorized", "auth", None), ("contextWindowExceeded", "too large", "model"),
                                             ({"httpConnectionFailed": {"httpStatusCode": 503}}, "unavailable", None),
                                             ({"httpConnectionFailed": {"httpStatusCode": 404}}, "client", None),
                                             ({"httpConnectionFailed": {"httpStatusCode": 429}}, "client", None),
                                             ({"httpConnectionFailed": {}}, "unavailable", None),
                                             ("serverOverloaded", "unavailable", None), ("internalServerError", "unavailable", None),
                                             ("badRequest", "client", None)])
def test_codex_failure_codes(info, kind, scope):
    failure = codex._codex_failure({"message": "the turn failed", "codexErrorInfo": info}, 1900000000)
    assert (failure["kind"], failure["scope"]) == (kind, scope)


def test_session_is_persisted(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, "final")
    assert (run.home / "session").read_text() == run.outcome["session"]


def test_spent_secondary_window_reset(tmp_path, monkeypatch):
    def edit(entries):
        for who, frame in entries:
            if who == "server" and frame.get("method") == "account/rateLimits/updated":
                limits = frame["params"]["rateLimits"]
                limits["primary"]["usedPercent"] = 20
                limits["secondary"] = {"usedPercent": 100, "resetsAt": 1900001000}
        return entries
    run = Run(tmp_path, monkeypatch, "usage_limit", edit=edit)
    assert run.outcome["failure"]["retry_after"] == 1900001000


def test_refused_resume_reports_stage(tmp_path, monkeypatch):
    def refuse(entries):
        for who, frame in entries:
            if who == "server" and frame.get("id") == 2 and "result" in frame:
                frame.pop("result")
                frame["error"] = {"code": -32000, "message": "session missing"}
                break
        return entries

    run = Run(tmp_path, monkeypatch, "resume", edit=refuse, resume=session_of("resume"))
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "client"
    assert run.outcome["failure"]["stage"] == "resume"
    assert "session missing" in run.outcome["failure"]["detail"]
