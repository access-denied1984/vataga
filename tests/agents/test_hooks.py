import json
import sys
from pathlib import Path

import pytest

import vataga
from vataga.agents import hooks, protocol
from tests.agents.specs import spec
from tests.collector import as_given

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def fixture_scripts(monkeypatch):
    """`command` is `<fixture> <args>`: run the fixture script where the real `vataga hook` would run."""
    monkeypatch.setattr(hooks, "_argv", lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py"), *words[1:]])


def entry(name, command, event="before_tool", matcher="shell", timeout=10):
    return protocol.HookEntry(name, event, matcher, command, timeout)


def run(*entries, event="before_tool", kind="shell", **more):
    return hooks.run_hooks(Path("/home/x"), spec(hooks=tuple(entries)), more.pop("secret_env", {}), event, kind,
                           more.pop("tool_input", {"command": "ls"}), "s1", **more)


def test_allow_when_no_entry():
    assert run() == hooks.Decision(True)
    assert run(entry("a", "allow")) == hooks.Decision(True)


def test_matcher_filters_kind():
    deny = entry("d", "deny_exit_2", matcher="read")
    assert run(deny, kind="shell").allow
    assert not run(deny, kind="read").allow
    assert not run(entry("d", "deny_exit_2", matcher=""), kind="other").allow
    assert run(entry("d", "deny_exit_2", event="after_tool"), event="before_tool").allow


def test_deny_exit_2_message():
    assert run(entry("d", "deny_exit_2")) == hooks.Decision(False, "no shell today")


def test_deny_json_decision():
    assert run(entry("d", "deny_json")) == hooks.Decision(False, "blocked by json")


def test_hook_crash_refuses():
    got = run(entry("c", "crash"))
    assert not got.allow and got.message == "hook c failed: boom happened"


def test_hook_timeout_refuses():
    got = run(entry("h", "hang", timeout=1))
    assert not got.allow and got.message.startswith("hook h failed:")


def test_garbage_refuses():
    got = run(entry("g", "garbage"))
    assert not got.allow and got.message.startswith("hook g failed:")


def test_first_deny_wins_in_name_order():
    got = run(entry("b", "deny_json"), entry("a", "deny_exit_2"))
    assert got.message == "no shell today"


def test_output_rewrite_chained():
    got = run(entry("a", "rewrite_output 1", event="after_tool"), entry("b", "rewrite_output 2", event="after_tool"),
              event="after_tool", response="out")
    assert got == hooks.Decision(True, output="out+1+2")


def test_context_under_hook_specific_output():
    assert run(entry("a", "context")).context == "remember this"


def test_env_has_tool_env_secret_env_run_home_pythonpath():
    got = json.loads(run(entry("e", "echo"), secret_env={"SECRET": "s3"}).context)
    assert as_given(got["env"]) == {"A": "b", "SECRET": "s3", "VATAGA_RUN_HOME": "/home/x",
                          "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}


def test_payload_shape():
    got = json.loads(run(entry("e", "echo"), tool_input={"command": "ls", "workdir": "/w/sub"}).context)["payload"]
    assert got == {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls", "workdir": "/w/sub"},
                   "cwd": "/w", "session_id": "s1"}
    got = json.loads(run(entry("e", "echo", event="after_tool"), event="after_tool", response={"stdout": "o", "stderr": ""}).context)["payload"]
    assert got["hook_event_name"] == "PostToolUse" and got["tool_response"] == {"stdout": "o", "stderr": ""}
    got = json.loads(run(entry("e", "echo", event="prompt", matcher=""), event="prompt", kind="", tool_input={}, prompt="hi").context)["payload"]
    assert got["hook_event_name"] == "UserPromptSubmit" and got["prompt"] == "hi"


def test_argv_runs_vataga_hook(monkeypatch):
    monkeypatch.undo()
    assert hooks._argv(["gate", "--x"]) == [sys.executable, "-P", "-m", "vataga", "hook", "gate", "--x"]
