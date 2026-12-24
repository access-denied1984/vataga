"""Runs started without isolation hold the writes of their repository (W8): `vataga/engine/writes/legacy.py`."""
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from tests.engine.test_write_ledger import GENERATION, REFERENCE, REPOSITORY, op
from vataga.engine import processes
from vataga.engine.writes import context, gate, ledger, legacy

HANDLE = "h1"
TOKEN = "tok-5f0c1b2a9d7e4c3b8a6f"


@pytest.fixture(autouse=True)
def clean():
    legacy._UNPROVEN.clear()
    yield
    context.set_generation_source(None)
    legacy._UNPROVEN.clear()


class Loaded:
    def __init__(self, require="all", machines=()):
        self.values = {"isolation.require": require, f"repositories.{REPOSITORY}.machines": list(machines)}

    def value(self, key, default=None):
        return self.values.get(key, default)


def engine(tmp_path, require="all", writer=None):
    state = tmp_path / "state"
    return SimpleNamespace(loaded=Loaded(require), repository=REPOSITORY, state=state, writer=writer or gate.LocalWriter(state))


def homes(tmp_path):
    return {"agent": tmp_path / "agents", "command": tmp_path / "checks"}


def started(isolation=None, **more):
    entry = {"started": "work", "handle": HANDLE, "runs": "agent", "source": "engine", **more}
    if isolation is not None:
        entry["isolation"] = isolation
    return entry


def record(tmp_path, process=None, token=TOKEN, kind="agent", **changes):
    """The folder of a run the engine started: its record names the leader of `process` and the token that marks its processes."""
    home = homes(tmp_path)[kind] / HANDLE
    home.mkdir(parents=True)
    info = {"pid": process.pid if process else 99999999, "started": processes.process_start(process.pid) if process else 1,
            "folder": str(tmp_path), "run_token": token, "created": time.time() - 100, "launch_wait": 1, "launch_grace": 1, **changes}
    (home / "agent.json" if kind == "agent" else home / "run.json").write_text(json.dumps(info))
    return home


def spawn(code, token=TOKEN):
    return subprocess.Popen([sys.executable, "-c", code], env={**os.environ, processes.TOKEN_ENV: token},
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, start_new_session=True)


def sweep(tmp_path, eng, entries=None):
    return legacy.sweep(eng, REFERENCE, entries or [started()], homes(tmp_path))


def until(done, step):
    """`step` again until `done()`: a scan that meets a process in the middle of exec cannot tell, and then settles nothing yet."""
    for _ in range(100):
        step()
        if done():
            return
        time.sleep(0.1)


def write(eng, **changes):
    return ledger.admit(eng.state, op(**changes), REFERENCE)


def test_a_live_unprotected_run_is_registered_as_a_legacy_operation(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        assert sweep(tmp_path, eng) == []
        (open_,) = ledger.open_ops(eng.state, REPOSITORY)
        assert open_.legacy and open_.reference == REFERENCE
        assert open_.op == legacy.Op(f"legacy:{REFERENCE}:{HANDLE}", REPOSITORY, "run", "legacy", ("repo",),
                                     context.NO_GENERATION, "", {"handle": HANDLE})
    finally:
        child.kill(); child.wait()


def test_the_registration_is_made_at_the_current_generation_of_the_lease(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    context.set_generation_source(lambda reference: GENERATION)
    try:
        record(tmp_path, child)
        sweep(tmp_path, eng)
        assert ledger.open_ops(eng.state, REPOSITORY)[0].op.generation == GENERATION
    finally:
        child.kill(); child.wait()


def test_a_live_run_holds_every_overlapping_write_and_is_registered_once(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        sweep(tmp_path, eng)
        sweep(tmp_path, eng)
        assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1
        for number, scopes in enumerate((("issue:1",), ("pr:2",), ("branch:x",), ("merges",), ("new-issues",), ("repo",))):
            held = write(eng, id=f"w{number}", scopes=scopes)
            assert isinstance(held, ledger.Held) and held.blocking == (f"legacy:{REFERENCE}:{HANDLE}",)
    finally:
        child.kill(); child.wait()


def test_a_surviving_child_keeps_the_hold_after_the_leader_ended(tmp_path):
    eng = engine(tmp_path)
    leader = spawn("import subprocess, sys, os; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])")
    survivor = None
    try:
        leader.wait()
        record(tmp_path, leader)
        for _ in range(100):            # the child's environ is readable once it has exec'd
            if processes.owned_left({"run_token": TOKEN, "created": time.time()}):
                break
            time.sleep(0.05)
        assert sweep(tmp_path, eng) == []
        assert ledger.open_ops(eng.state, REPOSITORY)
        assert isinstance(write(eng, id="w"), ledger.Held)
    finally:
        found = processes.owned(TOKEN)
        for fd in found.fds:
            import signal
            signal.pidfd_send_signal(fd, signal.SIGKILL)
        found.close()
    for _ in range(100):
        if not processes.owned_left({"run_token": TOKEN, "created": time.time()}):
            break
        time.sleep(0.05)
    until(lambda: not ledger.open_ops(eng.state, REPOSITORY), lambda: sweep(tmp_path, eng))
    assert ledger.open_ops(eng.state, REPOSITORY) == []
    assert isinstance(write(eng, id="w"), ledger.Granted)


def test_a_stopped_tree_is_settled_done_by_call(tmp_path):
    eng = engine(tmp_path)
    leader = spawn("pass")
    leader.wait()
    record(tmp_path, leader)
    until(lambda: not ledger.open_ops(eng.state, REPOSITORY), lambda: sweep(tmp_path, eng))
    assert ledger.open_ops(eng.state, REPOSITORY) == []
    lines = [json.loads(line) for line in (next((eng.state / "writes").glob("*.jsonl"))).read_text().splitlines()]
    assert [line.get("t") for line in lines[1:]] == ["legacy", "settle"]
    assert (lines[2]["outcome"], lines[2]["by"]) == ("done", "call")
    assert isinstance(write(eng, id="w"), ledger.Granted)


def test_the_token_is_never_written_to_the_ledger(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        sweep(tmp_path, eng)
        text = "".join(p.read_text() for p in (eng.state / "writes").glob("*.jsonl"))
        assert TOKEN not in text and "legacy:" in text
    finally:
        child.kill(); child.wait()


def test_a_confirmation_that_cannot_be_made_leaves_the_hold(tmp_path, monkeypatch):
    eng = engine(tmp_path)
    leader = spawn("pass")
    leader.wait()
    record(tmp_path, leader)
    monkeypatch.setattr(processes, "owned_left", lambda info: True)       # what a scan that cannot read an environ answers
    sweep(tmp_path, eng)
    assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1
    (tmp_path / "agents" / HANDLE / "agent.json").write_text("{not json")
    monkeypatch.undo()
    sweep(tmp_path, eng)
    assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1


def test_a_run_still_being_launched_is_not_stopped(tmp_path):
    eng = engine(tmp_path)
    record(tmp_path, None, pid=None, started=None, created=time.time())
    sweep(tmp_path, eng)
    assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1


def test_a_command_run_is_found_in_the_command_state(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child, kind="command")
        sweep(tmp_path, eng, [started(runs="command")])
        assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1
    finally:
        child.kill(); child.wait()


@pytest.mark.parametrize("entries", [[started("bwrap")], [started("none")], [{"started": "work", "source": "engine"}]])
def test_isolated_runs_and_starts_without_a_handle_hold_nothing_when_only_some_are_unprotected(tmp_path, entries):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        sweep(tmp_path, eng, entries)
        assert len(ledger.open_ops(eng.state, REPOSITORY)) == (1 if entries[0].get("isolation") == "none" else 0)
    finally:
        child.kill(); child.wait()


def test_a_repository_that_does_not_require_isolation_registers_nothing(tmp_path):
    eng, child = engine(tmp_path, require="shared"), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        assert sweep(tmp_path, eng) == []
        assert ledger.open_ops(eng.state, REPOSITORY) == []
        assert isinstance(write(eng, id="w"), ledger.Granted)
    finally:
        child.kill(); child.wait()


class Remote:
    """A writer that is not this machine's ledger: it admits what it is given."""
    def __init__(self):
        self.admitted, self.settled = [], []

    def admit(self, op_, reference):
        self.admitted.append(op_)
        return ledger.Granted(op_.id)

    def settle(self, repository, id, outcome, result):
        self.settled.append((id, outcome))


def test_without_a_lease_a_remote_writer_gets_no_registration_and_the_repository_is_held(tmp_path):
    remote = Remote()
    eng, child = engine(tmp_path, writer=remote), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        (reason,) = sweep(tmp_path, eng)
        assert remote.admitted == [] and "no lease" in reason
        assert legacy.unproven(REPOSITORY)
        with pytest.raises(gate.WriteHeld):
            _held(remote)
        context.set_generation_source(lambda reference: GENERATION)       # the lease arrives
        assert sweep(tmp_path, eng) == []
        assert [one.generation for one in remote.admitted] == [GENERATION] and not legacy.unproven(REPOSITORY)
    finally:
        child.kill(); child.wait()


def _held(writer):
    legacy_gate = gate._Gate(REPOSITORY, writer, SimpleNamespace(tracker=SimpleNamespace(find_comment=None)))
    legacy_gate.write("tracker", "comment", lambda *a, **k: None, 1, "hi")


def test_a_remote_settle_is_made_only_after_the_tree_stopped(tmp_path):
    remote = Remote()
    eng = engine(tmp_path, writer=remote)
    context.set_generation_source(lambda reference: GENERATION)
    leader = spawn("pass")
    leader.wait()
    record(tmp_path, leader)
    until(lambda: remote.settled, lambda: sweep(tmp_path, eng))
    assert remote.settled == [(f"legacy:{REFERENCE}:{HANDLE}", "done")]


def test_a_run_that_cannot_be_registered_because_of_a_hold_is_asked_again(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    try:
        record(tmp_path, child)
        ledger.hold(eng.state, REPOSITORY, "loss", "beta", "e1")
        assert sweep(tmp_path, eng)
        assert ledger.open_ops(eng.state, REPOSITORY) == []
        ledger.release_hold(eng.state, REPOSITORY, "loss", "beta", "e1")
        assert sweep(tmp_path, eng) == [] and len(ledger.open_ops(eng.state, REPOSITORY)) == 1
    finally:
        child.kill(); child.wait()


def test_a_registered_run_is_settled_without_its_journal_once_its_tree_is_gone(tmp_path):
    eng, child = engine(tmp_path), spawn("import time; time.sleep(30)")
    home = record(tmp_path, child)
    sweep(tmp_path, eng)
    legacy.settle_open(eng, homes(tmp_path))
    assert len(ledger.open_ops(eng.state, REPOSITORY)) == 1
    child.kill(); child.wait()
    until(lambda: not ledger.open_ops(eng.state, REPOSITORY), lambda: legacy.settle_open(eng, homes(tmp_path)))
    assert ledger.open_ops(eng.state, REPOSITORY) == [] and (home / legacy.SETTLED).exists()


def test_legacy_homes_name_the_default_agent_folder_when_the_agent_has_none(tmp_path):
    from vataga.engine import run
    from vataga.engine.adapters.command_check import CommandCheck
    eng = SimpleNamespace(agent=SimpleNamespace(state=None), command=CommandCheck(state=tmp_path / "checks"))
    assert run.legacy_homes(eng) == {"agent": processes.STATE, "command": tmp_path / "checks"}
    eng = SimpleNamespace(agent=SimpleNamespace(state=tmp_path / "agents"), command=eng.command)
    assert run.legacy_homes(eng)["agent"] == tmp_path / "agents"


def test_settle_legacy_settles_through_the_run_wiring_without_a_journal(tmp_path):
    from vataga.engine import run
    from vataga.engine.adapters.command_check import CommandCheck
    eng = engine(tmp_path)
    eng.agent, eng.command = SimpleNamespace(state=tmp_path / "agents"), CommandCheck(state=tmp_path / "checks")
    leader = spawn("pass")
    leader.wait()
    home = record(tmp_path, leader)
    legacy.sweep(eng, REFERENCE, [started()], run.legacy_homes(eng))
    until(lambda: (home / legacy.SETTLED).exists(), lambda: run.settle_legacy(eng))
    assert ledger.open_ops(eng.state, REPOSITORY) == [] and (home / legacy.SETTLED).exists()


def test_a_remote_registration_is_settled_after_its_round_ended(tmp_path):
    remote = Remote()
    eng = engine(tmp_path, writer=remote)
    context.set_generation_source(lambda reference: GENERATION)
    child = spawn("import time; time.sleep(30)")
    home = record(tmp_path, child)
    try:
        sweep(tmp_path, eng)
        legacy.settle_open(eng, homes(tmp_path))
        assert remote.settled == []
    finally:
        child.kill(); child.wait()
    until(lambda: remote.settled, lambda: legacy.settle_open(eng, homes(tmp_path)))
    assert remote.settled == [(f"legacy:{REFERENCE}:{HANDLE}", "done")] and (home / legacy.SETTLED).exists()


def test_a_folder_without_its_record_is_not_stopped_while_it_is_new(tmp_path):
    home = homes(tmp_path)["agent"] / HANDLE
    home.mkdir(parents=True)
    assert legacy.stopped(home, "agent.json", time.time()) is False
    assert legacy.stopped(home, "agent.json", time.time() + 3600) is True


def test_an_unproven_note_is_cleared_once_the_tree_stopped_without_any_round(tmp_path):
    remote = Remote()
    eng, child = engine(tmp_path, writer=remote), spawn("import time; time.sleep(30)")
    home = record(tmp_path, child)
    try:
        sweep(tmp_path, eng)
        assert legacy.unproven(REPOSITORY)
        legacy.settle_open(eng, homes(tmp_path))
        assert legacy.unproven(REPOSITORY)          # the tree is alive: still held
        with pytest.raises(gate.WriteHeld):
            _held(remote)
    finally:
        child.kill(); child.wait()
    until(lambda: not legacy.unproven(REPOSITORY), lambda: legacy.settle_open(eng, homes(tmp_path)))
    assert not legacy.unproven(REPOSITORY) and (home / legacy.SETTLED).exists() and remote.admitted == []
    _held(remote)


def test_an_unproven_note_of_a_handle_without_a_folder_is_cleared(tmp_path):
    eng = engine(tmp_path, writer=Remote())
    legacy._note(REPOSITORY, legacy.op_id(REFERENCE, HANDLE), "no lease")
    legacy.settle_open(eng, homes(tmp_path))
    assert not legacy.unproven(REPOSITORY)


def test_advance_registers_before_and_after_the_step_and_a_sweep_error_does_not_block_it(tmp_path, monkeypatch):
    from vataga.engine import run
    calls = []
    monkeypatch.setattr(run, "sweep_legacy", lambda engine, ref, entries: calls.append(list(entries)))
    monkeypatch.setattr(run, "advance_step", lambda ctx: "stepped")
    ctx = SimpleNamespace(engine=None, ref=None, entries=[1], journal=SimpleNamespace(read=lambda: [1, 2]))
    assert run.advance(ctx) == "stepped" and calls == [[1], [1, 2]]

    def broken(engine, ref, entries):
        raise OSError("disk")
    monkeypatch.setattr(run, "sweep_legacy", broken)
    assert run.advance(ctx) == "stepped"


def test_the_daemon_pass_settles_through_sweep_legacy_runs(tmp_path, monkeypatch):
    from vataga.engine import daemon, run
    seen = []
    monkeypatch.setattr(run, "settle_legacy", lambda engine: seen.append(engine))
    fake = SimpleNamespace(next_legacy=0.0, looped=lambda: ["a", "b"], engine=lambda repository: None if repository == "b" else repository,
                           log=lambda text: None)
    daemon.Daemon.sweep_legacy_runs(fake, 1000.0)
    assert seen == ["a"] and fake.next_legacy > 1000.0
    daemon.Daemon.sweep_legacy_runs(fake, 1000.0)
    assert seen == ["a"]
    fake.next_legacy = 0.0
    monkeypatch.setattr(run, "settle_legacy", lambda engine: 1 / 0)
    daemon.Daemon.sweep_legacy_runs(fake, 2000.0)      # one failing repository is logged, not raised
