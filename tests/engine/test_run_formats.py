"""The state of a run is read by the next release (ADR 0004): one folder of each format, and what a newer format does."""
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.engine import command_node, inbox, orphans, processes, run, stand_actions, stands
from vataga.engine.adapter_agent import AdapterAgent
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.journal import Journal
from vataga.engine.processes import ProcessAgent

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "run_formats"
NEWER = processes.FORMAT + 1


def folder(root, handle, fmt, name="agent.json", **info):
    home = Path(root) / handle
    home.mkdir(parents=True)
    record = {"pid": os.getpid(), "started": processes.process_start(os.getpid()), "folder": "/work", "run_token": "token",
              "created": 1.0, **({"format": fmt} if fmt is not None else {}), **info}
    (home / name).write_text(json.dumps(record))
    return home


def test_there_is_a_run_folder_of_every_format():
    assert sorted(int(p.name) for p in FIXTURES.iterdir()) == list(range(processes.FORMAT + 1))


@pytest.mark.parametrize("fmt", range(processes.FORMAT + 1))
@pytest.mark.parametrize("home, token", [("agents/a0", "t-agent"), ("checks/c0", "t-check")])
def test_every_format_is_read(fmt, home, token):
    path = FIXTURES / str(fmt) / home
    info = processes.read_launch(path)
    assert (info["format"], info["run_token"], info["folder"]) == (fmt, token, "/work/sp-1")
    assert processes.format_of(path) == fmt


def test_a_newer_folder_is_not_read(tmp_path):
    home = folder(tmp_path, "h", NEWER)
    assert processes.read_launch(home) is None
    assert processes.format_of(home) == NEWER


def test_the_writers_record_the_format(tmp_path):
    runner = CommandCheck(tmp_path / "checks")
    runner.start("c", tmp_path, "true")
    runner.start_argv("v", tmp_path, ["true"], {})
    agent = ProcessAgent("true", lambda lines: None, state=tmp_path / "agents")
    handle = agent.start("worker", "claude:x", tmp_path, "p")
    for home in (tmp_path / "checks" / "c", tmp_path / "checks" / "v", agent.home(handle)):
        assert processes.read_launch(home)["format"] == processes.FORMAT
    for one in (*runner.children.values(), *agent.children.values()):
        one.wait()


@pytest.mark.parametrize("cls", [ProcessAgent, AdapterAgent])
def test_an_agent_of_a_newer_format_runs_and_is_not_signalled(tmp_path, monkeypatch, cls):
    home = folder(tmp_path, "h", NEWER)
    (home / "exit").write_text("0")
    agent = cls.__new__(cls)
    agent.state, agent.clock, agent.children, agent.stop_grace = tmp_path, lambda: 1e9, {}, 0
    monkeypatch.setattr(processes, "stop_run", lambda *a: pytest.fail("signalled"))
    assert agent.poll("h") == "running"
    assert agent.stop("h", force=True) == "unknown"
    assert not (home / "stopped_at").exists()


def test_a_command_of_a_newer_format_runs_is_not_signalled_and_never_overdue(tmp_path, monkeypatch):
    home = folder(tmp_path, "h", NEWER, "run.json")
    (home / "exit").write_text("0")
    monkeypatch.setattr(processes, "stop_run", lambda *a: pytest.fail("signalled"))
    runner = CommandCheck(tmp_path, clock=lambda: 1e9)
    assert runner.poll("h") == "running"
    assert runner.stop("h", force=True) == "unknown"
    assert runner.kill("h") == "unknown"
    assert not (home / "timeout").exists()
    assert runner.age("h") == 0


def test_the_watcher_skips_a_newer_folder(tmp_path):
    folder(tmp_path, "new", NEWER)
    folder(tmp_path, "old", None, run_token="mine")
    assert [info["run_token"] for info in orphans.candidates([tmp_path])] == ["mine"]


def engine_of(tmp_path):
    agent = ProcessAgent("true", lambda lines: None, state=tmp_path / "agents")
    return SimpleNamespace(agent=agent, command=CommandCheck(tmp_path / "checks"), state=tmp_path / "state", repository="alpha",
                           loaded=None)


def context(engine, entries):
    return SimpleNamespace(engine=engine, agent=engine.agent, entries=entries, ref=SimpleNamespace(text=lambda: "alpha#1"),
                           loaded=None, args={"role": "reviewer"}, flow=SimpleNamespace(role_of_node=lambda step: "worker"))


def notices(engine):
    return Journal("alpha", 0, engine.state).read()


@pytest.mark.parametrize("kind", ["role", "command", "setup", "command node", "stands up", "stands down"])
def test_a_recover_of_a_newer_run_waits_and_names_it(tmp_path, monkeypatch, kind):
    engine = engine_of(tmp_path)
    agent_run = kind == "role"
    folder(tmp_path / ("agents" if agent_run else "checks"), "h", NEWER, "agent.json" if agent_run else "run.json")
    started = [{"started": "x", "handle": "h", "check": "c", "surfaces": []}]
    ctx = context(engine, started)
    if kind == "stands down":
        claim = SimpleNamespace(stand="s", slot=0, up=None, down="h")
        monkeypatch.setattr(stands, "folder", lambda loaded: tmp_path)
        monkeypatch.setattr(stands, "claims_of", lambda where, owner: [claim])
        started = [{"started": "x", "handle": None, "stands": [{"stand": "s", "slot": 0}]}]
    recover = {"role": run.role_recover, "command": run.command_recover, "setup": run.setup_recover,
               "command node": command_node.recover, "stands up": stand_actions.up_recover,
               "stands down": stand_actions.down_recover}[kind]
    for _ in range(2):
        found = recover(ctx, "x", started)
        assert found == run.Pending("a newer release started the run h")
    [notice] = notices(engine)
    assert notice["asked"] == run.NEWER_RUNS and "h" in notice["reason"]


def test_one_notice_lists_every_newer_run(tmp_path):
    engine = engine_of(tmp_path)
    for handle in ("one", "two"):
        folder(tmp_path / "agents", handle, NEWER)
        run.newer_run(context(engine, []), handle)
    last = inbox.open_ask(notices(engine))
    assert "one" in last["reason"] and "two" in last["reason"]
    assert len(notices(engine)) == 2


def test_the_notice_is_closed_when_no_task_waits_on_a_newer_run(tmp_path):
    from vataga.engine.daemon import Daemon
    engine = engine_of(tmp_path)
    home = folder(tmp_path / "agents", "h", NEWER)
    Journal("alpha", 1, engine.state).append({"started": "worker", "handle": "h", "source": "engine"})
    run.newer_run(context(engine, []), "h")
    daemon = Daemon.__new__(Daemon)
    daemon.loaded_of = lambda repository: pytest.fail("no stands here")
    daemon.close_newer(engine)
    assert inbox.open_ask(notices(engine))
    shutil.rmtree(home)
    daemon.close_newer(engine)
    daemon.close_newer(engine)
    assert inbox.open_ask(notices(engine)) is None
    assert [e.get("result") for e in notices(engine)] == [None, "taken over"]


def test_a_gone_daemon_stops_no_newer_run(tmp_path, monkeypatch):
    engine = engine_of(tmp_path)
    folder(tmp_path / "agents", "h", NEWER)
    monkeypatch.setattr(inbox, "journal_of", lambda e, ref: SimpleNamespace(read=lambda: []))
    monkeypatch.setattr(run, "running_handles", lambda entries: [{"handle": "h"}, {"handle": "old"}])
    assert inbox.orphaned_handles(engine, None) == ["old"]


def test_closing_the_newer_notice_keeps_the_refusal_it_was_put_on(tmp_path):
    from vataga.engine.daemon import NOT_UPDATED, Daemon
    engine = engine_of(tmp_path)
    home = folder(tmp_path / "agents", "h", NEWER)
    Journal("alpha", 1, engine.state).append({"started": "worker", "handle": "h", "source": "engine"})
    Journal("alpha", 0, engine.state).append({"asked": NOT_UPDATED, "options": {}, "head": "x", "reason": "r", "source": "daemon"})
    run.newer_run(context(engine, []), "h")
    shutil.rmtree(home)
    daemon = Daemon.__new__(Daemon)
    daemon.close_newer(engine)
    assert inbox.open_ask(notices(engine))["asked"] == NOT_UPDATED


def test_closing_a_notice_of_several_newer_runs_keeps_the_refusal_under_it(tmp_path):
    from vataga.engine.daemon import NOT_UPDATED, Daemon
    engine = engine_of(tmp_path)
    Journal("alpha", 0, engine.state).append({"asked": NOT_UPDATED, "options": {}, "head": "x", "reason": "r", "source": "daemon"})
    homes = []
    for handle in ("h1", "h2"):
        homes.append(folder(tmp_path / "agents", handle, NEWER))
        run.newer_run(context(engine, []), handle)
    for home in homes:
        shutil.rmtree(home)
    daemon = Daemon.__new__(Daemon)
    daemon.close_newer(engine)
    assert inbox.open_ask(notices(engine))["asked"] == NOT_UPDATED
    assert not [e for e in notices(engine)[3:] if e.get("asked") == run.NEWER_RUNS]
