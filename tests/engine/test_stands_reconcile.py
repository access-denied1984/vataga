"""`stands down` and the reconcile: a slot is freed only after its `down` succeeded and no `up` can still run (real processes)."""
import json
import shlex
import signal
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.engine import command_node, daemon, isolation, run, stands, tools, walk  # noqa: F401 - command_node binds `run.workspace` before it is patched
from vataga.engine.adapters import command_check
from vataga.engine import processes
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.journal import Journal
from vataga.engine.walk.scenarios import Scenario, Selection, Step
from tests.engine.cases import facts
from tests.engine.test_settings import home  # noqa: F401

FIXTURE = Path(__file__).parents[1] / "fixtures" / "stand" / "stand.sh"
REF = "owner/app#12"


def python(code, *args):
    return shlex.join([sys.executable, "-c", code, *args])


def stand(tmp_path, kind):
    return f"env TMPDIR={tmp_path} sh {FIXTURE} {kind} {{stand}} {{slot}}"


def config(up, down, extra=""):
    return (f"[stands.app]\nup = {json.dumps(up)}\ndown = {json.dumps(down)}\n"
            '[repositories."owner/app".live_check.surfaces.web]\nstand = "app"\n'
            '[repositories."owner/app".live_check]\nroles = ["qa"]\n' + extra)


@pytest.fixture
def context(home, tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    def make(up=None, down=None, extra="", state=True):
        home.machine_layer(config(stand(tmp_path, "up") if up is None else up,
                                  stand(tmp_path, "down") if down is None else down,
                                  f'[repositories."owner/app"]\npath = "{checkout}"\n' + extra))
        loaded = home.load()
        runner = CommandCheck(state=tmp_path / "checks") if state else None
        engine = SimpleNamespace(repository="owner/app", loaded=loaded, state=tmp_path, now=lambda: 42, command=runner)
        journal = Journal("owner/app", "12", tmp_path)
        worktree = tmp_path / "worktree"
        worktree.mkdir(exist_ok=True)
        ctx = SimpleNamespace(loaded=loaded, engine=engine, args={"role": "qa"}, entries=[], round=[],
                              ref=SimpleNamespace(text=lambda: REF), branch="task/12", facts=facts(head="abc"),
                              flow=SimpleNamespace(per_of=lambda step: []), journal=journal, worktree=worktree)
        monkeypatch.setattr(run, "workspace", lambda ctx: str(worktree))
        monkeypatch.setattr(walk, "select", lambda *args: Selection([Scenario("example", "body", [Step("Then", "ready")])]))
        monkeypatch.setattr(tools, "pick", lambda *args: "ok")
        monkeypatch.setattr(run, "marks", lambda *args: {})
        return ctx
    yield make
    subprocess.run(["sh", str(FIXTURE), "down", "app", "1"], env={"TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin"})


def where(ctx):
    return stands.folder(ctx.loaded)


def claims(ctx):
    return {claim.stand: claim.state for claim in stands.read(where(ctx))}


def claim(ctx):
    [found] = stands.read(where(ctx))
    return found


def start(ctx, step="bring up", name="stands up"):
    return run.ACTIONS[name].run(ctx, step)


def recover(ctx, step="bring up", name="stands up"):
    ctx.entries = ctx.journal.read()
    return run.ACTIONS[name].recover(ctx, step, ctx.entries)


def reconcile(ctx, log=lambda text: None):
    def journal_of(repository, ref):
        return ctx.journal.read() if ctx.journal.path.exists() else None
    return stands.reconcile(ctx.loaded, journal_of, run.command_runner(ctx.engine), time.time(), log=log)


def until(condition, step=lambda: None):
    for _ in range(300):
        if condition():
            return
        step()
        time.sleep(0.05)
    raise AssertionError("not reached")


def bring_up(ctx):
    found = start(ctx)
    for _ in range(300):
        if not isinstance(found, run.Pending):
            assert found.result == "ok", found.data
            return found.data["stands"][0]["outputs"].get("url")
        time.sleep(0.05)
        found = recover(ctx)
    raise AssertionError("no result")


def answers(url):
    try:
        with urllib.request.urlopen(url, timeout=1):
            return True
    except OSError:
        return False


def server(tmp_path):
    """The URL of the fixture server of app#1 once it listens, else None."""
    port = tmp_path / "stand-app-1" / "port"
    url = f"http://127.0.0.1:{port.read_text().strip()}/" if port.exists() and port.read_text() else None
    return url if url and answers(url) else None


def end_round(ctx):
    ctx.journal.append({"ended": "stopped", "source": "engine"})


def log_of(tmp_path, name):
    path = tmp_path / name
    return path.read_text().split() if path.exists() else []


def noting(path, word, code=0):
    return python("import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n'); sys.exit(int(sys.argv[3]))",
                  str(path), word, str(code))


def test_stands_down_frees_after_down(context, tmp_path):
    ctx = context()
    url = bring_up(ctx)
    assert answers(url)
    found = start(ctx, "take down", "stands down")
    assert isinstance(found, run.Pending) and claims(ctx) == {"app": "stopping"} and answers(url)
    assert isinstance(recover(ctx, "take down", "stands down"), run.Pending)
    assert reconcile(ctx) == [] and claims(ctx) == {"app": "stopping"}        # `down` launched, the slot is still held
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    result = recover(ctx, "take down", "stands down")
    assert result.result == "ok"
    assert result.data == {"stopped": [{"stand": "app", "slot": 1}], "failed": []}
    assert not answers(url)


def test_stands_down_reports_a_failed_down_as_dirty(context, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("down-secret")
    ctx = context(down=python("import sys; print('no: ' + sys.argv[1]); sys.exit(3)", f"{{file:{secret}}}"))
    bring_up(ctx)
    start(ctx, "take down", "stands down")
    until(lambda: claims(ctx) == {"app": "dirty"}, lambda: reconcile(ctx))
    result = recover(ctx, "take down", "stands down")
    assert result.result == "failed" and result.data["stopped"] == []
    [failed] = result.data["failed"]
    assert (failed["stand"], failed["slot"], failed["exit"]) == ("app", 1, 3)
    assert "no: ***" in failed["tail"]
    assert "down-secret" not in (ctx.engine.command.state / claim(ctx).down / "out.txt").read_text()


def test_dirty_claim_is_left_alone(context, tmp_path):
    runs = tmp_path / "runs"
    ctx = context(down=noting(runs, "down", 1))
    bring_up(ctx)
    end_round(ctx)
    until(lambda: claims(ctx) == {"app": "dirty"}, lambda: reconcile(ctx))
    assert reconcile(ctx) == []
    assert log_of(tmp_path, "runs") == ["down"]


def test_down_over_its_timeout_is_killed_and_dirty(context):
    ctx = context(down=python("import time; time.sleep(60)"), extra="[stand_defaults]\ntimeout = 1\n")
    bring_up(ctx)
    end_round(ctx)
    began = time.monotonic()
    until(lambda: claims(ctx) == {"app": "dirty"}, lambda: reconcile(ctx))
    assert time.monotonic() - began < 20
    assert ctx.engine.command.stop(claim(ctx).down, force=True) == "gone"


def test_claim_of_a_running_round_is_not_touched(context, tmp_path):
    ctx = context()
    url = bring_up(ctx)
    assert reconcile(ctx) == [] and claims(ctx) == {"app": "held"} and answers(url)


def test_stop_during_up_runs_down(context, tmp_path):
    ctx = context(up=f"sh -c 'env TMPDIR={tmp_path} sh {FIXTURE} up app 1 && sleep 60'")
    assert isinstance(start(ctx), run.Pending)
    until(lambda: server(tmp_path))
    url, handle = server(tmp_path), claim(ctx).up
    ctx.journal.append({"action": "stop", "aborted": ["bring up"], "source": "owner"})
    end_round(ctx)
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert ctx.engine.command.stop(handle) == "gone" and not answers(url)


def test_up_running_is_stopped_before_down(context, tmp_path):
    runs = tmp_path / "runs"
    up = python("import signal, sys, time\n"
                "def stop(*args):\n    signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(0.5); open(sys.argv[1], 'a').write('up-gone\\n'); sys.exit(1)\n"
                "signal.signal(signal.SIGTERM, stop)\nopen(sys.argv[1], 'a').write('up\\n')\ntime.sleep(60)", str(runs))
    ctx = context(up=up, down=noting(runs, "down"))
    start(ctx)
    until(lambda: log_of(tmp_path, "runs") == ["up"])
    ctx.journal.path.unlink()
    reconcile(ctx)
    assert claims(ctx) == {"app": "stopping"} and claim(ctx).down is None
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert log_of(tmp_path, "runs") == ["up", "up-gone", "down"]


def test_up_ignoring_sigterm_is_killed_after_the_stop_grace(context, tmp_path):
    runs = tmp_path / "runs"
    up = python("import signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "open(sys.argv[1], 'a').write('up\\n')\ntime.sleep(60)", str(runs))
    ctx = context(up=up, down=noting(runs, "down"), extra="[daemon]\nstop_grace = 1\n")
    start(ctx)
    until(lambda: log_of(tmp_path, "runs") == ["up"])
    end_round(ctx)
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert log_of(tmp_path, "runs") == ["up", "down"]


def test_ownership_unknown_keeps_claim(context, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    ctx = context(up=python("import time; time.sleep(60)"), down=noting(runs, "down"))
    start(ctx)
    handle = claim(ctx).up
    real = ctx.engine.command.stop
    monkeypatch.setattr(ctx.engine.command, "stop", lambda handle, force=False: "unknown")
    end_round(ctx)
    said = []
    for _ in range(3):
        reconcile(ctx, said.append)
    assert claims(ctx) == {"app": "stopping"} and claim(ctx).down is None and log_of(tmp_path, "runs") == []
    assert len(said) == 1 and REF in said[0]
    monkeypatch.setattr(ctx.engine.command, "stop", real)
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert ctx.engine.command.stop(handle) == "gone"


def test_crash_after_up_launch_journal_gone(context, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    ctx = context(up=f"sh -c 'env TMPDIR={tmp_path} sh {FIXTURE} up app 1 && sleep 60'",
                  down=f"sh -c 'echo down >> {runs}; env TMPDIR={tmp_path} sh {FIXTURE} down app 1'")
    start(ctx)                                  # the daemon dies here: nothing but the claim and the run are left
    until(lambda: server(tmp_path))
    url, handle = server(tmp_path), claim(ctx).up
    ctx.journal.path.unlink()
    ctx.engine.command = CommandCheck(state=tmp_path / "checks")
    reconcile(ctx)
    assert claim(ctx).down is None and log_of(tmp_path, "runs") == []
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert ctx.engine.command.stop(handle) == "gone" and not answers(url)
    assert log_of(tmp_path, "runs") == ["down"]


def test_journal_deleted_while_up_launch_paused(context, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    ctx = context(up=noting(runs, "up"), down=noting(runs, "down"))
    launch, released, release = stands.launch, [], stands.release
    monkeypatch.setattr(stands, "release", lambda *args, **kw: (released.append(args[1:]), release(*args, **kw))[1])

    def paused(folder, name, slot, kind, begin, **kw):
        if kind == "up":
            ctx.journal.path.unlink()
            reconcile(ctx)
            assert claims(ctx) == {"app": "stopping"}
        return launch(folder, name, slot, kind, begin, **kw)
    monkeypatch.setattr(stands, "launch", paused)
    result = start(ctx)
    assert result.result == "failed"
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    reconcile(ctx)
    assert log_of(tmp_path, "runs") == ["down"] and released == [("app", 1)]


@pytest.mark.parametrize("with_down", [True, False])
def test_up_launched_between_the_read_and_the_move_to_stopping(context, tmp_path, monkeypatch, with_down):
    runs = tmp_path / "runs"
    up = python("import sys, time; open(sys.argv[1], 'a').write('up\\n'); time.sleep(60)", str(runs))
    ctx = context(up=up, down=noting(runs, "down") if with_down else "")
    launch, paused = stands.launch, []

    class Paused(BaseException):
        pass

    def pause(*args, **kw):
        paused.append((args, kw))
        raise Paused
    monkeypatch.setattr(stands, "launch", pause)
    with pytest.raises(Paused):
        start(ctx)
    monkeypatch.setattr(stands, "launch", launch)
    handles = []

    def journal_of(repository, ref):        # the paused action resumes after the reconcile has read the claims
        [(args, kw)] = paused
        handles.append(launch(*args, **kw))
        until(lambda: log_of(tmp_path, "runs") == ["up"])
        end_round(ctx)
        return ctx.journal.read()
    stands.reconcile(ctx.loaded, journal_of, run.command_runner(ctx.engine), time.time(), log=lambda text: None)
    assert handles[0] and claims(ctx) == {"app": "stopping"} and claim(ctx).down is None
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert ctx.engine.command.stop(handles[0]) == "gone"
    assert log_of(tmp_path, "runs") == (["up", "down"] if with_down else ["up"])


def test_one_runner_folder(context, tmp_path, monkeypatch):
    monkeypatch.setattr(command_check, "STATE", tmp_path / "default-checks")
    ctx = context(up=python("pass"), down=python("pass"), state=False)
    bring_up(ctx)
    up = claim(ctx).up
    end_round(ctx)
    found = daemon_of(ctx, tmp_path, engines={})
    daemon.Daemon.reconcile_stands(found)
    down = claim(ctx).down
    assert (tmp_path / "default-checks" / up).is_dir() and (tmp_path / "default-checks" / down).is_dir()


def daemon_of(ctx, tmp_path, engines=None, said=None, engine=None):
    return SimpleNamespace(loaded=ctx.loaded, state=tmp_path, fleet=SimpleNamespace(root_of=lambda ref: None),
                           log=(said if said is not None else []).append, clock=time.time,
                           engines=lambda: {"owner/app": ctx.engine} if engines is None else engines,
                           engine=engine or (lambda repository: ctx.engine))


def test_down_is_isolated_as_the_repository_layer_says(context, home, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    ctx = context(down=noting(runs, "down"))
    bring_up(ctx)
    end_round(ctx)
    (home.repo / "engine" / "owner").mkdir()
    home.repository_layer('[isolation]\nrequire = "all"\n', "owner/app")
    engine = SimpleNamespace(repository="owner/app", loaded=home.load("owner/app"), command=ctx.engine.command)
    monkeypatch.setattr(isolation, "check", lambda loaded, folder: "no boundary here")
    said = []
    found = daemon_of(ctx, tmp_path, said=said, engine=lambda repository: engine)
    for _ in range(3):
        daemon.Daemon.reconcile_stands(found)
    assert claims(ctx) == {"app": "stopping"} and claim(ctx).down is None and log_of(tmp_path, "runs") == []
    assert len([line for line in said if "isolation required for owner/app: no boundary here" in line]) == 1


def test_down_waits_while_the_repository_engine_is_not_connected(context, tmp_path):
    runs = tmp_path / "runs"
    ctx = context(down=noting(runs, "down"))
    bring_up(ctx)
    end_round(ctx)
    said = []
    found = daemon_of(ctx, tmp_path, engines={}, said=said, engine=lambda repository: None)
    for _ in range(3):
        daemon.Daemon.reconcile_stands(found)
    assert claims(ctx) == {"app": "stopping"} and claim(ctx).down is None and log_of(tmp_path, "runs") == []
    assert len(said) == 1 and REF in said[0]
    found = daemon_of(ctx, tmp_path)
    until(lambda: claims(ctx) == {}, lambda: daemon.Daemon.reconcile_stands(found))
    assert log_of(tmp_path, "runs") == ["down"]


def test_daemon_logs_a_claim_that_fails_and_reconciles_the_rest(context, tmp_path):
    ctx = context(down="")
    bring_up(ctx)
    stands.take(where(ctx), {"other": 1}, ("owner/app", "owner/app#13", 0), {}, 1.0)
    Journal("owner/app", "13", tmp_path).path.parent.mkdir(parents=True, exist_ok=True)
    Journal("owner/app", "13", tmp_path).path.write_text("not json\n{}\n")
    end_round(ctx)
    said = []
    daemon.Daemon.reconcile_stands(daemon_of(ctx, tmp_path, said=said))
    assert claims(ctx) == {"other": "starting"}
    assert any("owner/app#13" in line for line in said)


def test_down_role_not_listed_does_nothing(context):
    ctx = context()
    url = bring_up(ctx)
    ctx.args = {"role": "reviewer"}
    result = start(ctx, "take down", "stands down")
    assert result.result == "ok" and result.data == {"stopped": [], "failed": []}
    assert claims(ctx) == {"app": "held"} and answers(url)


def test_daemon_killed_during_qa(context, tmp_path):
    ctx = context()
    url = bring_up(ctx)
    ctx.journal.append({"started": "check", "handle": "agent", "source": "engine"})
    ctx.journal.append({"stopping": [{"step": "check", "handle": "agent"}], "reason": "daemon gone", "source": "engine"})
    ctx.journal.append({"action": "stop", "aborted": ["check"], "reason": "daemon gone", "source": "engine"})
    end_round(ctx)
    until(lambda: claims(ctx) == {}, lambda: daemon.Daemon.reconcile_stands(daemon_of(ctx, tmp_path)))
    assert not answers(url)


def test_worktree_gone_uses_checkout(context, tmp_path):
    out = tmp_path / "cwd"
    down = python("import os, sys; open(sys.argv[1], 'w').write(os.getcwd())", str(out))
    ctx = context(down=down)
    bring_up(ctx)
    context_of = claim(ctx).context
    shutil.rmtree(ctx.worktree)
    end_round(ctx)
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    assert out.read_text() == context_of["checkout"] == str(tmp_path / "checkout")


def test_release_wakes_waiters(context, tmp_path):
    ctx = context(down="")
    bring_up(ctx)
    stands.add_waiter(where(ctx), "app", "owner/app", "owner/app#13")
    end_round(ctx)
    daemon.Daemon.reconcile_stands(daemon_of(ctx, tmp_path))
    assert claims(ctx) == {}
    assert sorted(daemon.wakes(tmp_path)) == [REF, "owner/app#13"]
    assert stands.take_waiters(where(ctx), "app") == []


def test_tick_reconciles_after_the_agents_are_watched():
    order = []
    names = ("reload", "migrate", "connect_notifier", "read_wakes", "read_hooks", "try_again", "notice_writes", "watch_agents", "reconcile_stands", "harvest", "flush_waiting_chats",
             "watch_repairs", "watch_idle", "watch_holds", "watch_rules_waits", "keep_code_current", "show_problems", "notify_owner", "keep_needs")
    found = SimpleNamespace(**{name: (lambda *args, name=name: order.append(name)) for name in names},
                            clock=lambda: 0.0, read_adapter_events=lambda: [], last_poll=None, next_poll=1.0, next_safety=1.0,
                            next_recheck=1.0, fleet=SimpleNamespace(tick=lambda d: None), dispatch=lambda: 0, state=None,
                            chats_queued=False, yields=False, mended=[])
    daemon.Daemon.tick(found)
    assert order.index("reconcile_stands") == order.index("watch_agents") + 1


def test_engine_takes_the_stands_down(tmp_path, monkeypatch):
    from tests.engine.test_scheme_run import PROBE, REF as TASK, journal, probe

    nodes = '''
[workflows."probe".nodes."bring up"]
kind = "action"
do = "stands up"
args = { role = "qa" }
passes = ["ok"]
next = "take down"

[workflows."probe".nodes."take down"]
kind = "action"
do = "stands down"
args = { role = "qa" }
passes = ["ok"]
next = "reviewer"
[workflows."probe".edges."take down: owner"]
from = "take down"
to = "@owner"
[workflows."probe".edges."bring up: owner"]
from = "bring up"
to = "@owner"
'''
    text = PROBE.replace('next = "reviewer"', 'next = "bring up"', 1) + nodes
    text += f'\n[stands.app]\nup = ""\ndown = {json.dumps(python("pass"))}\n'
    repository = 'live_check = { roles = ["qa"], surfaces = { web = { stand = "app" } } }\n'
    world, agent, engine = probe(tmp_path, text, {"worker": [("done", {})], "reviewer": [("go", {})]}, repository)
    engine.command = CommandCheck(state=tmp_path / "checks")
    monkeypatch.setattr(tools, "pick", lambda *args: "ok")
    from tests.engine.test_qa_prompt import feature
    for _ in range(200):
        outcome = run.step(engine, TASK)
        name = getattr(outcome.decision, "name", None)
        if name == "worker" and outcome.result == "started":
            feature(tmp_path / "sp-7", "product/a.feature", "task-7", "original", committed=True)
        if (stands.folder(engine.loaded) / stands.FILE).exists():
            stands.reconcile(engine.loaded, lambda repository, ref: journal(engine), engine.command, time.time())
        if name == "reviewer" and outcome.result == "started":
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"role did not start: {journal(engine)}")
    [result] = [e for e in journal(engine) if e.get("step") == "take down" and "result" in e]
    assert result["result"] == "ok" and result["data"] == {"stopped": [{"stand": "app", "slot": 1}], "failed": []}
    assert stands.read(stands.folder(engine.loaded)) == []


def kill_run(ctx, handle):
    """Every process of the command run `handle` is killed: it writes no exit code."""
    runner = ctx.engine.command
    info = json.loads((runner.state / handle / "run.json").read_text())
    until(lambda: processes.owned(info["run_token"], None, "RUN_DIR").fds)
    for fd in processes.owned(info["run_token"], None, "RUN_DIR").fds:
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    until(lambda: runner.poll(handle) == "finished" and not processes.owned(info["run_token"], None, "RUN_DIR").fds)


def test_a_lost_up_is_recorded_as_lost_and_started_again(context):
    ctx = context(up="sleep 300")
    start(ctx)
    handle = claim(ctx).up
    kill_run(ctx, handle)
    found = recover(ctx)
    assert (found.lost, found.handle) == ("process gone", handle) and claims(ctx) == {"app": "starting"}
    ctx.journal.append({"aborted": "bring up", "lost": found.lost, "handle": handle, "source": "engine"})
    ctx.entries = ctx.journal.read()
    assert isinstance(start(ctx), run.Pending) and claim(ctx).up != handle
    ctx.engine.command.kill(claim(ctx).up)


def test_an_up_that_dies_after_the_recover_looked_is_lost_not_failed(context, monkeypatch):
    ctx = context(up="sleep 300")
    start(ctx)
    handle = claim(ctx).up
    kill_run(ctx, handle)
    seen, real = [], ctx.engine.command.poll

    def poll(asked):
        seen.append(asked)
        return "running" if len(seen) == 1 else real(asked)       # alive at the first look, gone at the next

    monkeypatch.setattr(ctx.engine.command, "poll", poll)
    found = recover(ctx)
    assert (found.lost, found.handle) == ("process gone", handle) and claims(ctx) == {"app": "starting"}


def test_a_lost_down_is_recorded_as_lost_and_asked_for_again(context, tmp_path):
    ctx = context(down="sleep 300")
    bring_up(ctx)
    assert isinstance(start(ctx, "take down", "stands down"), run.Pending)
    reconcile(ctx)
    handle = claim(ctx).down
    kill_run(ctx, handle)
    assert reconcile(ctx) == [REF] and claims(ctx) == {"app": "stopping"}       # left for the step, not `dirty`
    found = recover(ctx, "take down", "stands down")
    assert (found.lost, found.handle) == ("process gone", handle)
    assert claims(ctx) == {"app": "stopping"} and claim(ctx).down is None
    reconcile(ctx)
    assert claim(ctx).down not in (None, handle)
    ctx.engine.command.kill(claim(ctx).down)


def test_a_lost_down_of_an_ended_round_leaves_the_claim_dirty(context):
    ctx = context(down="sleep 300")
    bring_up(ctx)
    end_round(ctx)
    reconcile(ctx)
    kill_run(ctx, claim(ctx).down)
    reconcile(ctx)
    assert claims(ctx) == {"app": "dirty"}


def test_the_recover_of_down_leaves_a_dirty_claim_to_the_owner(context):
    ctx = context(down="sleep 300")
    bring_up(ctx)
    assert isinstance(start(ctx, "take down", "stands down"), run.Pending)
    reconcile(ctx)
    handle = claim(ctx).down
    kill_run(ctx, handle)
    held = claim(ctx)
    stands.update(where(ctx), held.stand, held.slot, owner=(held.repository, held.ref, held.round), states=("stopping",),
                  state="dirty")
    recover(ctx, "take down", "stands down")
    assert claims(ctx) == {"app": "dirty"} and claim(ctx).down == handle


def lose_two_downs(context):
    """Two stands whose `down`s, launched under one `stands down`, are both lost: the context and `{stand: handle}`."""
    ctx = context(down="sleep 300", extra='[stands.db]\nup = "true"\ndown = "sleep 300"\n'
                                          '[repositories."owner/app".live_check.surfaces.data]\nstand = "db"\n')
    bring_up(ctx)
    assert isinstance(start(ctx, "take down", "stands down"), run.Pending)
    reconcile(ctx)
    handles = {c.stand: c.down for c in stands.read(where(ctx))}
    assert sorted(handles) == ["app", "db"] and all(handles.values())
    for handle in handles.values():
        kill_run(ctx, handle)
    return ctx, handles


def lost_and_run_again(ctx, handles, found):
    """`found` closes the start, then the reconcile runs before the step starts again: both `down`s run again."""
    assert isinstance(found, run.Aborted) and found.lost == "process gone"
    ctx.journal.append({"aborted": "take down", "lost": found.lost, "handle": found.handle, "source": "engine"})
    reconcile(ctx)
    again = {c.stand: (c.state, c.down) for c in stands.read(where(ctx))}
    for stand, (state, handle) in again.items():
        assert state == "stopping" and handle not in (None, handles[stand]), again
        ctx.engine.command.kill(handle)


def test_every_lost_down_of_one_step_is_run_again_not_dirty(context):
    ctx, handles = lose_two_downs(context)
    lost_and_run_again(ctx, handles, recover(ctx, "take down", "stands down"))


@pytest.mark.parametrize("left", ["app", "db"])
def test_the_start_stays_open_while_a_lost_down_is_still_being_stopped(context, monkeypatch, left):
    ctx, handles = lose_two_downs(context)
    real, leftover = ctx.engine.command.stop, {handles[left]}
    monkeypatch.setattr(ctx.engine.command, "stop",
                        lambda handle, force=False: "signalled" if handle in leftover else real(handle, force=force))
    found = recover(ctx, "take down", "stands down")
    assert isinstance(found, run.Pending) and found.wait == {"leftover": handles[left]}
    assert {c.stand: c.down for c in stands.read(where(ctx))} == {
        stand: handle if stand == left else None for stand, handle in handles.items()}
    leftover.clear()
    lost_and_run_again(ctx, handles, recover(ctx, "take down", "stands down"))
