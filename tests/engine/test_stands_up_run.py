"""`stands up` running the stands' `up` commands: outputs, failures, recovery (real processes)."""
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.engine import command_node, run, stand_actions, stands, tools, walk  # noqa: F401 - command_node binds `run.workspace` before it is patched
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.walk.scenarios import Scenario, Selection, Step
from tests.engine.cases import facts
from tests.engine.test_settings import home  # noqa: F401

FIXTURE = Path(__file__).parents[1] / "fixtures" / "stand" / "stand.sh"
OWNER = ("owner/app", "owner/app#12", 0)


def test_fixture_starts_without_a_separate_port_probe(tmp_path):
    wrapper = tmp_path / "python3"
    wrapper.write_text(f'#!/bin/sh\ncase "$*" in *"s.bind"*) exit 1;; esac\nexec {shlex.quote(sys.executable)} "$@"\n')
    wrapper.chmod(0o755)
    env = {**os.environ, "TMPDIR": str(tmp_path), "PATH": f'{tmp_path}:{os.environ["PATH"]}'}
    try:
        result = subprocess.run(["sh", str(FIXTURE), "up", "app", "1"], env=env, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        with urllib.request.urlopen(result.stdout.strip().removeprefix("url="), timeout=5) as answer:
            assert answer.status == 200
    finally:
        subprocess.run(["sh", str(FIXTURE), "down", "app", "1"], env=env, check=True)


class Journal:
    def __init__(self):
        self.entries = []

    def append(self, entry):
        self.entries.append(entry)

    def read(self):
        return self.entries


def python(code, *args):
    return shlex.join([sys.executable, "-c", code, *args])


def config(app, db=None, extra=""):
    found = ""
    for name, up, surface in (("app", app, "web"), ("db", db, "api")):
        if up is None:
            continue
        found += f'[stands.{name}]\nup = {json.dumps(up)}\ndown = ""\n'
        found += f'[repositories."owner/app".live_check.surfaces.{surface}]\nstand = "{name}"\n'
    return found + '[repositories."owner/app".live_check]\nroles = ["qa"]\n' + extra


@pytest.fixture
def context(home, tmp_path, monkeypatch):
    def make(text):
        home.machine_layer(text)
        loaded = home.load()
        engine = SimpleNamespace(repository="owner/app", loaded=loaded, state=tmp_path, now=lambda: 42,
                                 command=CommandCheck(state=tmp_path / "checks"))
        ctx = SimpleNamespace(loaded=loaded, engine=engine, args={"role": "qa"}, entries=[], round=[],
                              ref=SimpleNamespace(text=lambda: "owner/app#12"), branch="task/12",
                              facts=facts(head="abc"), flow=SimpleNamespace(per_of=lambda step: []), journal=Journal())
        monkeypatch.setattr(run, "workspace", lambda ctx: str(tmp_path))
        monkeypatch.setattr(walk, "select", lambda *args: Selection([Scenario("example", "body", [Step("Then", "ready")])]))
        monkeypatch.setattr(tools, "pick", lambda *args: "ok")
        monkeypatch.setattr(run, "marks", lambda *args: {})
        return ctx
    yield make
    for stand in ("app", "db"):
        subprocess.run(["sh", str(FIXTURE), "down", stand, "1"], env={"TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin"})


def stand_up(tmp_path):
    return f"env TMPDIR={tmp_path} sh {FIXTURE} up {{stand}} {{slot}}"


def start(ctx):
    return run.ACTIONS["stands up"].run(ctx, "bring up")


def recover(ctx):
    return run.ACTIONS["stands up"].recover(ctx, "bring up", ctx.journal.entries)


def reconcile(ctx):
    """What the reconcile (#766) does with a stopping claim whose `down` succeeded."""
    for claim in stands.read(stands.folder(ctx.loaded)):
        if claim.state == "stopping":
            stands.release(stands.folder(ctx.loaded), claim.stand, claim.slot)


def drive(ctx, found=None, between=lambda ctx: None):
    found = start(ctx) if found is None else found
    for _ in range(300):
        if not isinstance(found, run.Pending):
            return found
        time.sleep(0.05)
        between(ctx)
        found = recover(ctx)
    raise AssertionError(f"no result: {found.note}; {ctx.journal.entries}")


def handles(ctx):
    return [e["handle"] for e in ctx.journal.entries if e.get("handle")]


def claims(ctx):
    return {claim.stand: claim.state for claim in stands.read(stands.folder(ctx.loaded))}


def test_up_runs_and_outputs_url(context, tmp_path):
    ctx = context(config(stand_up(tmp_path)))
    first = start(ctx)
    assert isinstance(first, run.Pending) and first.started
    entry = ctx.journal.entries[-1]
    assert entry["runs"] == "command" and entry["handle"] == stands.read(stands.folder(ctx.loaded))[0].up
    assert entry["stands"] == [{"stand": "app", "slot": 1}]
    result = drive(ctx, first)
    assert result.result == "ok", result.data
    assert claims(ctx) == {"app": "held"}
    with urllib.request.urlopen(result.data["stands"][0]["outputs"]["url"], timeout=5) as answer:
        assert answer.status == 200


def test_up_words_replaced(context, tmp_path):
    ctx = context(config(python("import sys; print('words=' + ' '.join(sys.argv[1:]))", "{slot}", "{head}", "{stand}",
                                "{ref}", "{branch}", "{folder}")))
    result = drive(ctx)
    assert result.data["stands"][0]["outputs"] == {"words": f"1 abc app owner/app#12 task/12 {tmp_path}"}


def test_printed_output_overrides_fixed_and_last_wins(context):
    text = config(python("print('url=one'); print('url=two'); print('Not=an output')"),
                  extra='[stands.app.outputs]\nurl = "fixed"\nuser = "u"\n')
    assert drive(context(text)).data["stands"][0]["outputs"] == {"url": "two", "user": "u"}


def test_up_failure_is_failed_with_tail(context):
    ctx = context(config(python("print('broken here'); raise SystemExit(3)")))
    result = drive(ctx, between=reconcile)
    assert result.result == "failed"
    [failed] = result.data["failed"]
    assert (failed["stand"], failed["slot"], failed["exit"]) == ("app", 1, 3)
    assert "broken here" in failed["tail"]
    assert claims(ctx) == {}


def test_failed_waits_until_the_claim_is_released_or_dirty(context):
    ctx = context(config(python("raise SystemExit(3)")))
    found = start(ctx)
    for _ in range(100):
        time.sleep(0.05)
        found = recover(ctx)
        if claims(ctx) == {"app": "stopping"}:
            break
    assert isinstance(found, run.Pending) and "app" in found.note
    assert isinstance(recover(ctx), run.Pending)
    stands.update(stands.folder(ctx.loaded), "app", 1, state="dirty")
    result = recover(ctx)
    assert result.result == "failed" and result.data["failed"][0]["exit"] == 3
    assert len(handles(ctx)) == 1


def test_up_timeout_killed(context):
    ctx = context(config(python("import time; print('slow', flush=True); time.sleep(60)"))
                  .replace("[stands.app]\n", "[stands.app]\ntimeout = 1\n", 1))
    began = time.monotonic()
    result = drive(ctx, between=reconcile)
    assert result.result == "failed" and "slow" in result.data["failed"][0]["tail"]
    assert time.monotonic() - began < 30
    assert ctx.engine.command.stop(handles(ctx)[0], force=True) == "gone"


@pytest.mark.parametrize("code", [0, 1])
def test_output_holding_secret_is_masked(context, tmp_path, monkeypatch, code):
    surface = tmp_path / "surface"
    surface.write_text("surface-secret\n")
    monkeypatch.setenv("STAND_ONLY", "command-secret")
    up = python("import sys; print('login=' + open(sys.argv[1]).read().strip()); print('pass=' + sys.argv[2]); sys.exit(int(sys.argv[3]))",
                str(surface), "{env:STAND_ONLY}", str(code))
    ctx = context(config(up, extra=f'[repositories."owner/app".live_check.surfaces.web.env]\nPASSWORD = "{{file:{surface}}}"\n'))
    result = drive(ctx, between=reconcile)
    shown = str((result.data, ctx.journal.entries))
    assert "surface-secret" not in shown and "command-secret" not in shown
    if code:
        assert "***" in result.data["failed"][0]["tail"]
    else:
        assert result.data["stands"][0]["outputs"] == {"login": "***", "pass": "***"}
    out = ctx.engine.command.state / handles(ctx)[0] / "out.txt"
    assert not out.exists() or "secret" not in out.read_text()


@pytest.mark.parametrize("code", [0, 1])
def test_unverifiable_values_withhold_output(context, tmp_path, code):
    value = tmp_path / "value"
    value.write_text("old-secret")
    up = python("import sys; print('login=' + sys.argv[1]); sys.exit(int(sys.argv[2]))", f"{{file:{value}}}", str(code))
    ctx = context(config(up, extra='[stands.app.outputs]\nurl = "fixed"\n'))
    first = start(ctx)
    handle = handles(ctx)[0]
    for _ in range(100):
        if ctx.engine.command.poll(handle) == "finished":
            break
        time.sleep(0.05)
    value.unlink()
    result = drive(ctx, recover(ctx), between=reconcile)
    assert isinstance(first, run.Pending)
    assert "old-secret" not in str((result.data, ctx.journal.entries))
    if code:
        assert result.data["failed"][0]["tail"] == "***"
    else:
        assert result.data["stands"][0]["outputs"] == {"url": "***"}


def test_crash_before_launch(context, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    ctx = context(config(python("open(__import__('sys').argv[1], 'a').write('up\\n')", str(runs))))
    launch = stands.launch

    def crash(*args, **kwargs):
        raise RuntimeError("crash")
    monkeypatch.setattr(stands, "launch", crash)
    with pytest.raises(RuntimeError):
        start(ctx)
    [lost] = handles(ctx)
    monkeypatch.setattr(stands, "launch", launch)
    result = drive(ctx, recover(ctx))
    assert result.result == "ok"
    assert len(handles(ctx)) == 2 and handles(ctx)[1] != lost
    assert runs.read_text() == "up\n"


def test_restart_during_up_recovers(context, tmp_path):
    runs, gate = tmp_path / "runs", tmp_path / "gate"
    ctx = context(config(python("import os, sys, time\nopen(sys.argv[1], 'a').write('up\\n')\n"
                                "while not os.path.exists(sys.argv[2]):\n    time.sleep(0.02)", str(runs), str(gate))))
    start(ctx)
    ctx.engine.command = CommandCheck(state=tmp_path / "checks")
    assert isinstance(recover(ctx), run.Pending)
    gate.touch()
    assert drive(ctx, recover(ctx)).result == "ok"
    assert runs.read_text() == "up\n" and len(handles(ctx)) == 1


def test_two_stands_one_fails(context):
    ctx = context(config(python("print('url=app')"), python("raise SystemExit(1)")))
    states = []

    def between(ctx):
        states.append(claims(ctx).get("db"))
        reconcile(ctx)
    result = drive(ctx, between=between)
    assert result.result == "failed"
    assert [item["stand"] for item in result.data["failed"]] == ["db"]
    assert result.data["stands"] == [{"stand": "app", "slot": 1, "outputs": {"url": "app"}}]
    assert "stopping" in states and claims(ctx) == {"app": "held"}
    assert len(handles(ctx)) == 2
    assert all(e["stands"] == [{"stand": "app", "slot": 1}, {"stand": "db", "slot": 1}]
               for e in ctx.journal.entries if e.get("handle"))


def test_first_stand_failing_still_starts_the_next(context):
    ctx = context(config(python("raise SystemExit(1)"), python("print('url=db')")))
    result = drive(ctx, between=reconcile)
    assert [item["stand"] for item in result.data["failed"]] == ["app"]
    assert [item["stand"] for item in result.data["stands"]] == ["db"]


def test_retry_keeps_held_outputs_and_retakes_failed(context, tmp_path):
    runs, ready = tmp_path / "runs", tmp_path / "ready"
    ctx = context(config(python("import sys; open(sys.argv[1], 'a').write('app\\n'); print('url=app')", str(runs)),
                         python("import os, sys; sys.exit(not os.path.exists(sys.argv[1]))", str(ready))))
    assert drive(ctx, between=reconcile).result == "failed"
    ready.touch()
    ctx.journal = Journal()
    result = drive(ctx)
    assert result.result == "ok"
    assert [(item["stand"], item["outputs"]) for item in result.data["stands"]] == [("app", {"url": "app"}), ("db", {})]
    assert runs.read_text() == "app\n"


def test_without_keeps_held_and_lists_unavailable(context, monkeypatch):
    ctx = context(config(python("print('url=app')"), python("raise SystemExit(1)")))
    failed = drive(ctx, between=reconcile)
    ctx.round = [{"step": "bring up", "result": "failed", "data": failed.data}]
    monkeypatch.setattr(run, "action_of", lambda flow, node: ("stands up", {"role": "qa"}))
    ctx.args["without"] = True
    result = start(ctx)
    assert result.result == "ok" and result.data["unavailable"] == ["db"]
    assert result.data["stands"] == [{"stand": "app", "slot": 1, "outputs": {"url": "app"}}]


def test_refused_launch_says_the_stand_was_taken_back(context, monkeypatch):
    ctx = context(config(python("pass")))
    monkeypatch.setattr(stands, "launch", lambda *args, **kwargs: None)
    result = start(ctx)
    assert result.result == "failed" and result.data["reason"] == "the stand was taken back"


@pytest.mark.parametrize("up", ["{env:NOT_SET_ANYWHERE}", "/no/such/program 'unclosed"])
def test_command_that_cannot_be_formed_fails_the_stand(context, up):
    ctx = context(config(up))
    result = drive(ctx, between=reconcile)
    assert result.result == "failed" and result.data["failed"][0]["stand"] == "app"
    assert claims(ctx) == {}


def test_up_timeout_of_a_handle(context):
    ctx = context(config(python("pass"), extra="[stand_defaults]\ntimeout = 7\n"))
    start(ctx)
    assert stand_actions.up_timeout(ctx.loaded, handles(ctx)[0]) == 7
    assert stand_actions.up_timeout(ctx.loaded, "other") is None


def test_engine_runs_up_and_hands_outputs_to_the_role(tmp_path, monkeypatch):
    from tests.engine.test_qa_prompt import feature
    from tests.engine.test_scheme_run import PROBE, REF, journal, probe

    nodes = '''
[workflows."probe".nodes."bring up"]
kind = "action"
do = "stands up"
args = { role = "qa" }
passes = ["ok"]
next = "reviewer"
'''
    text = PROBE.replace('next = "reviewer"', 'next = "bring up"', 1)
    text = text.replace('role = "reviewer"', 'role = "qa"', 1).replace("result == 'no_go'", "result == 'fail'") + nodes
    text += f'\n[stands.app]\nup = {json.dumps(python("print(chr(117) + chr(61) + str(42))"))}\ndown = ""\n'
    repository = 'live_check = { roles = ["qa"], surfaces = { web = { stand = "app" } } }\n'
    world, agent, engine = probe(tmp_path, text, {"worker": [("done", {})], "qa": [("pass", {})]}, repository)
    engine.command = CommandCheck(state=tmp_path / "checks")
    monkeypatch.setattr(tools, "pick", lambda *args: "ok")
    original_start = agent.start
    monkeypatch.setattr(agent, "start", lambda *args, env=None, **kwargs: original_start(*args, **kwargs))
    for _ in range(100):
        outcome = run.step(engine, REF)
        name = getattr(outcome.decision, "name", None)
        if name == "worker" and outcome.result == "started":
            feature(tmp_path / "sp-7", "product/a.feature", "task-7", "original")
        if name == "reviewer" and outcome.result == "started":
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"role did not start: {journal(engine)}")
    [result] = [e for e in journal(engine) if e.get("step") == "bring up" and "result" in e]
    assert result["result"] == "ok" and result["data"]["stands"][0]["outputs"] == {"u": "42"}
    assert "u=42" in agent.started[-1]["prompt"]
    assert len([e for e in journal(engine) if e.get("started") == "bring up" and e.get("handle")]) == 1


def test_daemon_kills_an_overdue_up_while_an_update_waits(context):
    from vataga.engine.daemon import Daemon

    ctx = context(config(python("import time; time.sleep(60)"), extra="[stand_defaults]\ntimeout = 1\n"))
    start(ctx)
    [handle] = handles(ctx)
    time.sleep(1.2)
    Daemon.kill_overdue(SimpleNamespace(log=lambda text: None), ctx.engine, "7", ctx.journal.entries, "bring up", handle)
    result = drive(ctx, recover(ctx), between=reconcile)
    assert result.result == "failed"
