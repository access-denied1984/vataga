"""`run.capability_lacks`: a model whose client cannot be used, or cannot run a hook of the repository, is closed with its reason."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import describe, run, settings

REPO = "acme/app"
BASE = f'[repositories."{REPO}"]\npath = "/x"\n'
ANSWER = {"protocol": 1, "capabilities": {"isolates": True, "endpoint": False, "mcp": False, "usage": True, "limits": False,
                                          "events": ["before_tool", "after_tool"]}, "skills": [], "plugin": None, "hook_timeout": None, "version": "1"}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def ctx_of(tmp_path, text="", repository=REPO):
    loaded = settings.load(None, tmp_path / "machine.toml", BASE + text, shipped=shipped.DIR)
    engine = SimpleNamespace(repository=repository, now=lambda: datetime.now(timezone.utc))
    return SimpleNamespace(loaded=loaded, engine=engine, role="worker")


def answering(monkeypatch, answer):
    calls = []
    monkeypatch.setattr(describe, "of", lambda loaded, adapter, client, now: calls.append((adapter, client)) or answer)
    return calls


def test_capability_lacks_none_without_a_model(tmp_path, monkeypatch):
    calls = answering(monkeypatch, ANSWER)
    assert run.capability_lacks(ctx_of(tmp_path), models=[]) is None and calls == []


def test_a_closure_is_lazy_and_asks_only_for_its_model(tmp_path, monkeypatch):
    calls = answering(monkeypatch, ANSWER)
    ctx = ctx_of(tmp_path, '[roles.worker]\nmodels = ["claude:sonnet", "hermes:sonnet"]\n[providers.hermes]\nagent = "hermes"\n')
    lacks = run.capability_lacks(ctx)
    assert callable(lacks) and calls == []                          # nothing is described until the choice asks
    assert lacks("claude:sonnet") is None
    assert len(calls) == 1 and calls[0][0] == "claude" and calls[0][1]["binary"] == "claude" and calls[0][1]["provider"] == "claude"


def test_failed_describe_closes_the_model(tmp_path, monkeypatch):
    answering(monkeypatch, "the client binary is gone")
    lacks = run.capability_lacks(ctx_of(tmp_path), "worker")
    assert lacks("claude:sonnet") == "claude is not usable: the client binary is gone"


def test_capability_lacks_event(tmp_path, monkeypatch):
    answering(monkeypatch, ANSWER)
    text = f'[repositories."{REPO}".hooks.ask]\nevent = "prompt"\nmatcher = ""\ncommand = "question-first"\ntimeout = 5\n'
    lacks = run.capability_lacks(ctx_of(tmp_path, text), "worker")
    assert lacks("claude:sonnet") == "claude cannot run hook ask on prompt"
    assert run.capability_lacks(ctx_of(tmp_path), "worker")("claude:sonnet") is None      # the shipped gate is before_tool


def test_no_hooks_without_a_repository(tmp_path, monkeypatch):
    answering(monkeypatch, {**ANSWER, "capabilities": {**ANSWER["capabilities"], "events": []}})
    assert run.capability_lacks(ctx_of(tmp_path, repository=None), "worker")("claude:sonnet") is None


def test_either_composes_the_closures():
    none, tool, client = (lambda model: None), (lambda model: "no tool browser"), (lambda model: "claude is not usable: x")
    assert run.either(None, None) is None and run.either(tool, None) is tool and run.either(None, client) is client
    assert run.either(tool, client)("m") == "no tool browser" and run.either(none, client)("m") == "claude is not usable: x"


HERMES = '[roles.worker]\nmodels = ["hermes:sonnet"]\nwrites_code = {writes}\n[providers.hermes]\nagent = "hermes"\n[agents.hermes.profiles]\nhermes = "alt"\n'
GATED = {**ANSWER, "capabilities": {**ANSWER["capabilities"], "isolates": False, "events": ["before_tool", "after_tool", "prompt"]},
         "plugin": 1, "hook_timeout": 30}


def hermes_ctx(tmp_path, writes="true", repository=REPO, role="worker"):
    return ctx_of(tmp_path, HERMES.format(writes=writes).replace("roles.worker", f"roles.{role}"), repository=repository)


def test_isolated_run_closed_on_hermes(tmp_path, monkeypatch):
    calls = answering(monkeypatch, GATED)
    ctx = hermes_ctx(tmp_path)
    assert run.capability_lacks(ctx, "worker")("hermes:sonnet") is None
    monkeypatch.setattr(run, "isolated", lambda ctx: {"isolate": True})
    assert run.capability_lacks(ctx, "worker")("hermes:sonnet") == "hermes runs tools outside the isolation boundary"
    assert calls[0][1]["profile"] == "alt"


def test_isolated_run_takes_the_next_model(tmp_path, monkeypatch):
    answering(monkeypatch, GATED)
    monkeypatch.setattr(run, "isolated", lambda ctx: {"isolate": True})
    ctx = ctx_of(tmp_path, '[roles.worker]\nmodels = ["hermes:sonnet", "claude:sonnet"]\n[providers.hermes]\nagent = "hermes"\n')
    lacks = run.capability_lacks(ctx, "worker")
    monkeypatch.setattr(describe, "of", lambda loaded, adapter, client, now: {**GATED, "capabilities": {**GATED["capabilities"], "isolates": adapter == "claude"}})
    assert lacks("hermes:sonnet") and lacks("claude:sonnet") is None


@pytest.mark.parametrize("plugin", [None, 2])
def test_plugin_missing_closes_write_role(tmp_path, monkeypatch, plugin):
    answering(monkeypatch, {**GATED, "plugin": plugin})
    lacks = run.capability_lacks(hermes_ctx(tmp_path), "worker")
    assert lacks("hermes:sonnet") == "the vataga plugin is not enabled in Hermes profile alt: run vataga engine setup --host hermes"


def test_read_role_without_hooks_runs_without_plugin(tmp_path, monkeypatch):
    answering(monkeypatch, {**GATED, "plugin": None})
    lacks = run.capability_lacks(hermes_ctx(tmp_path, "false", repository=None, role="qa"), "qa")
    assert lacks("hermes:sonnet") is None


def test_read_role_with_the_repository_hooks_needs_the_plugin(tmp_path, monkeypatch):
    answering(monkeypatch, {**GATED, "plugin": None})
    assert "plugin is not enabled" in run.capability_lacks(hermes_ctx(tmp_path, "false", role="qa"), "qa")("hermes:sonnet")


def test_hook_wait_not_under_the_profile_timeout_closes_the_model(tmp_path, monkeypatch):
    answering(monkeypatch, {**GATED, "hook_timeout": 20})
    lacks = run.capability_lacks(hermes_ctx(tmp_path), "worker")("hermes:sonnet")
    assert "agents.hook_wait = 20" in lacks and "plugins.hook_callback_timeout = 20" in lacks and "alt" in lacks


def test_a_disabled_profile_timeout_never_closes(tmp_path, monkeypatch):
    answering(monkeypatch, {**GATED, "hook_timeout": None})
    assert run.capability_lacks(hermes_ctx(tmp_path), "worker")("hermes:sonnet") is None


# a model reached by address (an endpoint provider)

ENDPOINT = ('[providers.box]\nkind = "local"\nruntime = "external"\nurl = "http://127.0.0.1:9"\nendpoint = true\nmodels = ["q"]\n'
            '[providers.box]\nagent = "{agent}"\n{key}[roles.worker]\nmodels = ["box:q"]\n')


def endpoint_ctx(tmp_path, agent, key=""):
    text = ENDPOINT.replace('[providers.box]\nagent', 'agent').format(agent=agent, key=f'key_file = "{key}"\n' if key else "")
    return ctx_of(tmp_path, text)


def test_claude_endpoint_closed(tmp_path, monkeypatch):
    answering(monkeypatch, ANSWER)         # `endpoint: False`, as Claude's `describe`
    assert run.capability_lacks(endpoint_ctx(tmp_path, "claude"), "worker")("box:q") == "claude cannot reach a model by address"


def test_endpoint_adapter_may_reach_by_address(tmp_path, monkeypatch):
    answering(monkeypatch, {**ANSWER, "capabilities": {**ANSWER["capabilities"], "endpoint": True}})
    assert run.capability_lacks(endpoint_ctx(tmp_path, "codex"), "worker")("box:q") is None


def test_a_cloud_model_is_not_asked_for_an_endpoint(tmp_path, monkeypatch):
    answering(monkeypatch, ANSWER)
    assert run.capability_lacks(ctx_of(tmp_path), "worker")("claude:sonnet") is None


def test_keyed_endpoint_closed_only_when_isolated(tmp_path, monkeypatch):
    answering(monkeypatch, {**ANSWER, "capabilities": {**ANSWER["capabilities"], "endpoint": True}})
    ctx = endpoint_ctx(tmp_path, "codex", key=tmp_path / "key")
    assert run.capability_lacks(ctx, "worker")("box:q") is None
    monkeypatch.setattr(run, "isolated", lambda ctx: {"isolate": True})
    assert run.capability_lacks(ctx, "worker")("box:q") == "a keyed local model cannot be reached inside the isolation boundary"
    assert run.capability_lacks(endpoint_ctx(tmp_path, "codex"), "worker")("box:q") is None      # no key: open


def test_the_isolation_reason_comes_before_the_endpoint_one(tmp_path, monkeypatch):
    answering(monkeypatch, ANSWER)
    monkeypatch.setattr(run, "isolated", lambda ctx: {"isolate": True})
    assert run.capability_lacks(endpoint_ctx(tmp_path, "claude", key=tmp_path / "key"), "worker")("box:q") == "claude cannot reach a model by address"
