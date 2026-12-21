"""The output capture (`python -m vataga.engine.capture`): an agent with live-check values runs under it; it redacts the values
out of out.jsonl and err.txt line by line, and the death of the capture is not the end of the agent."""
import json
import os
import signal
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from vataga.engine import processes, run
from vataga.engine.adapter_agent import AdapterAgent
from vataga.engine.agents import RoutedAgent

SECRET = 'zq"7-secret'


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


@pytest.fixture
def setup(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    clock, made = Clock(), []

    def make(**options):
        found = processes.ProcessAgent("sh -c {prompt}", lambda lines: None, usage_of, state=tmp_path / "agents", clock=clock, **options)
        made.append(found)
        return found

    make.work, make.clock, make.tmp, make.children = work, clock, tmp_path, []
    yield make
    for child in make.children:
        child.kill()
        child.wait()
    for found in made:
        for home in (tmp_path / "agents").glob("*"):
            info = json.loads((home / "agent.json").read_text())
            owned = processes.owned(info["run_token"])
            for fd in owned.fds:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            owned.close()


def usage_of(lines):
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and "usage" in event:
            return event["usage"]
    return None


def until(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError("never happened")


def start(setup, adapter, script, env=None):
    return adapter.start("worker", "p:m", str(setup.work), script, handle="h", env=env or {"LC_TOKEN": SECRET})


def home(setup):
    return setup.tmp / "agents" / "h"


def test_capture_redacts_while_running(setup):
    adapter = setup()
    script = ('printf "%s\\n" "$LC_TOKEN"; printf "{\\"say\\": \\"zq\\\\\\"7-secret\\"}\\n"; echo "err $LC_TOKEN" >&2; '
              'echo \'{"usage": {"input": 3}}\'; printf partial-$LC_TOKEN; sleep 30')
    start(setup, adapter, script)
    out, err = home(setup) / "out.jsonl", home(setup) / "err.txt"
    until(lambda: "usage" in out.read_text() and "err" in err.read_text())
    assert adapter.poll("h") == "running"
    for text in (out.read_text(), err.read_text()):
        assert SECRET not in text and 'zq\\"7-secret' not in text and "partial" not in text     # the partial line is only in memory
    assert (home(setup) / "agent.json").exists() and SECRET not in (home(setup) / "agent.json").read_text()
    again = setup()                                       # the daemon was restarted meanwhile: the capture lives on
    assert again.poll("h") == "running"
    info = json.loads((home(setup) / "agent.json").read_text())
    for fd in processes.owned(info["run_token"]).fds:
        signal.pidfd_send_signal(fd, signal.SIGTERM)
    until(lambda: again.poll("h") == "finished")
    done = again.result("h")
    assert done["usage"] == {"input": 3} and done["verdict"] == "lost"      # ended by a signal with no result file
    assert SECRET not in (out.read_text() + err.read_text()) and "partial-" in out.read_text()    # the end of the stream flushes the partial line, redacted


def kill_capture(setup):
    info = json.loads((home(setup) / "agent.json").read_text())
    os.kill(info["pid"], signal.SIGKILL)
    until(lambda: not processes.alive(info))
    return info


def lost(setup, script):
    adapter = setup()
    start(setup, adapter, script)
    until(lambda: (setup.work / "ready").exists())
    info = kill_capture(setup)
    assert not (home(setup) / "exit").exists()
    assert adapter.poll("h") == "running"                  # the leader is gone, its processes are not: no result, no cleanup
    assert not (home(setup) / "result.json").exists()
    return adapter, info


def finish(setup, adapter, info):
    setup.clock.now += 1000                               # past `daemon.stop_grace`: what ignored SIGTERM gets SIGKILL
    until(lambda: adapter.poll("h") == "finished")
    assert not processes.owned(info["run_token"]).fds
    done = adapter.result("h")
    assert done["verdict"] == "lost" and done["data"] == {"reason": "process gone", "exit": None}


def test_capture_death_setsid_child(setup):
    adapter, info = lost(setup, "setsid sh -c 'touch ready; sleep 60' & sleep 60")
    finish(setup, adapter, info)


def test_capture_death_silent_child(setup):
    adapter, info = lost(setup, "touch ready; sleep 60")
    finish(setup, adapter, info)


def test_capture_death_child_ignores_sigpipe(setup):
    adapter, info = lost(setup, "touch ready; trap '' PIPE TERM; while :; do echo tick; sleep 0.1; done")
    finish(setup, adapter, info)


def recovering(monkeypatch, adapter):
    """One pass of the step's recover over the run `h`, over a journal that keeps the waits."""
    monkeypatch.setattr(run, "live_check_env", lambda ctx, role: {"LC_TOKEN": SECRET})
    entries = []
    ctx = SimpleNamespace(entries=entries, agent=adapter, flow=SimpleNamespace(role_of_node=lambda step: step))

    def step():
        found = run.role_recover(ctx, "worker", [{"started": "worker", "handle": "h"}])
        if isinstance(found, run.Pending) and found.wait:
            entries.append({"waiting": "worker", **found.wait})
        return found

    return step


def blind_to(monkeypatch, token):
    """The environment of the run's processes cannot be read: their owner cannot be told."""
    real = processes.environ_of

    def environ_of(pid):
        found = real(pid)
        if processes.has_token(found, token):
            raise PermissionError(pid)
        return found

    monkeypatch.setattr(processes, "environ_of", environ_of)


def adapter_run(setup, outcome=False):
    """A run of an adapter agent (`capture`) whose leader is gone with no exit code while a child of it goes on."""
    adapter = AdapterAgent.__new__(AdapterAgent)
    adapter.state, adapter.children, adapter.clock, adapter.stop_grace = setup.tmp / "agents", {}, setup.clock, 10
    home(setup).mkdir(parents=True)
    token = "adapter-run-" + setup.tmp.name
    info = {"pid": 2 ** 22 + 1, "started": processes.boot_ticks(time.time()) - 100, "folder": str(setup.work), "run_token": token, "created": 0, "capture": True}
    (home(setup) / "agent.json").write_text(json.dumps(info))
    if outcome:
        (home(setup) / "outcome.json").write_text(json.dumps({"verdict": "done", "data": {}}))
    child = subprocess.Popen(["sleep", "60"], env={**os.environ, processes.TOKEN_ENV: token}, start_new_session=True)
    setup.children.append(child)
    until(lambda: processes.has_token(processes.environ_of(child.pid), token))
    return adapter, info


@pytest.fixture(params=["command", "adapter"])
def orphaned(request, setup):
    if request.param == "command":
        return lost(setup, "trap '' TERM; touch ready; sleep 60")       # it outlives the capture's own SIGTERM
    return adapter_run(setup)


def untouched_output(setup):
    assert not (home(setup) / "result.json").exists() and not (home(setup) / "scrubbed").exists()


def test_recover_gives_up_on_a_leftover_whose_owner_cannot_be_told(setup, orphaned, monkeypatch):
    adapter, info = orphaned
    blind_to(monkeypatch, info["run_token"])
    step = recovering(monkeypatch, adapter)
    for _ in range(3):
        with pytest.raises(processes.LeftoverUnknown):
            step()
    assert adapter.poll("h") == "running"        # only the recover raises
    untouched_output(setup)


def test_recover_gives_up_on_a_leftover_that_outlives_sigkill(setup, orphaned, monkeypatch):
    adapter, info = orphaned
    monkeypatch.setattr(signal, "pidfd_send_signal", lambda fd, sent: None)
    step = recovering(monkeypatch, adapter)
    assert [step().wait for _ in range(2)] == [{"leftover": "h"}, {"leftover": "h", "forced": True}]
    for _ in range(2):
        with pytest.raises(processes.LeftoverUnknown):
            step()
    assert adapter.poll("h") == "running"
    untouched_output(setup)


def test_recover_stops_a_leftover_and_records_the_loss(setup, orphaned, monkeypatch):
    adapter, info = orphaned
    step = recovering(monkeypatch, adapter)
    setup.clock.now += 1000                               # past `daemon.stop_grace`
    for child in setup.children:
        threading.Thread(target=child.wait, daemon=True).start()     # reaped, so a killed one is no zombie
    found = until(lambda: isinstance(done := step(), run.Aborted) and done)
    assert (found.lost, found.handle) == ("process gone", "h")


def test_an_adapter_run_with_an_outcome_is_not_lost_while_a_child_runs(setup, monkeypatch):
    adapter, _ = adapter_run(setup, outcome=True)
    assert adapter.leftover("h") is None
    assert recovering(monkeypatch, adapter)().note == "agent h is running"


def test_the_routed_agent_tells_a_leftover(setup):
    adapter, _ = adapter_run(setup)
    routed = RoutedAgent.__new__(RoutedAgent)
    routed.of = lambda handle: adapter
    assert routed.leftover("h") == "process gone"
    routed.of = lambda handle: None
    assert routed.leftover("h") is None
