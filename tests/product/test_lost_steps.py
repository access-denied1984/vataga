"""The cleanup of the lost-run steps: no real process of a scenario outlives it."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.product.patience import WAIT
from tests.product.steps.lost_steps import RUN_LIFE
from vataga.engine import processes

ROOT = Path(__file__).resolve().parents[2]
# the steps that leave a real run: of the command check, and of an adapter whose environ the scenario makes unreadable
FAILING = '''
def pytest_bdd_after_step(step):
    if step.name.endswith(("and its command runs", "whose owner cannot be told")):
        raise RuntimeError("forced after a step")
'''
SCENARIOS = ("test_a_command_node_that_ran_when_the_daemon_was_killed_is_recorded_as_lost",
             "test_no_worker_is_started_beside_what_is_left_of_a_lost_run_that_cannot_be_told_apart")
# the bounds only end a hang (see `patience`): a loaded host takes many times longer than an idle one
LEFT_WAIT = 3 * WAIT       # for a killed process to end
RUN_WAIT = 420             # the inner pytest: above its two scenarios' own limits (180 s each, `test_features`)
LIMIT = RUN_WAIT + 3 * LEFT_WAIT


def left_of(record):
    """The processes that still hold the token of the run `record`."""
    info = json.loads(record.read_text())
    return processes.owned(info["run_token"], None, info.get("token_env", processes.TOKEN_ENV))


def records_of(base):
    """The records of the runs the scenes under `base` started."""
    folders = [folder for folder in base.glob("*") if not folder.is_symlink()]      # pytest links the last one as `<name>current`
    return [record for folder in folders for made in ("agents/*/agent.json", "checks/*/run.json")
            for record in folder.glob(f"scene/{made}")]


def is_left(record, seconds=LEFT_WAIT):
    """Whether a process of the run remains; a killed one gets a moment to end."""
    end = time.monotonic() + seconds
    while True:
        found = left_of(record)
        left = bool(found.fds)
        found.close()
        if not left or time.monotonic() > end:
            return left
        time.sleep(0.1)       # a look reads the environ of every process of the user


@pytest.mark.timeout(LIMIT)       # a pytest of its own runs two scenarios over real processes
def test_nothing_left_running_cleans_up_after_a_failing_scenario(tmp_path):
    (tmp_path / "forced_failure.py").write_text(FAILING)
    base = tmp_path / "inner"
    try:
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=line", "-rN", "-n", "0", "-p", "no:cacheprovider",
                              "-p", "forced_failure", f"--basetemp={base}", *(f"tests/product/test_features.py::{name}" for name in SCENARIOS)],
                             cwd=ROOT, env={**os.environ, "PYTHONPATH": str(tmp_path)}, capture_output=True, text=True, timeout=RUN_WAIT)
        records = records_of(base)
        assert run.stdout.count("forced_failure.py:4: RuntimeError") == 2, run.stdout + run.stderr
        assert {record.name for record in records} == {"agent.json", "run.json"}, "each scenario started a real run"
        assert [str(record.relative_to(base)) for record in records if is_left(record)] == []
    finally:
        for record in records_of(base):      # a red test or a hung inner run leaves nothing either
            found = left_of(record)
            for fd in found.fds:
                try:
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            found.close()


def run_record(folder, token):
    record = folder / "scene" / "agents" / "one" / "agent.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"run_token": token}))
    return record


def test_a_run_of_a_scene_does_not_end_by_itself_within_the_limit_of_the_check():
    assert RUN_LIFE > LIMIT


def test_a_process_that_remains_is_reported_as_left(monkeypatch, tmp_path):
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setitem(globals(), "left_of", lambda record: SimpleNamespace(fds=[1], close=lambda: None))
    assert is_left(tmp_path, seconds=0.1)


def test_a_killed_process_that_ends_late_on_a_loaded_host_is_not_left(monkeypatch, tmp_path):
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + 1))
    monkeypatch.setitem(globals(), "left_of", lambda record: SimpleNamespace(fds=[1] if clock[0] < 100 else [], close=lambda: None))
    assert not is_left(tmp_path)


def test_a_hung_inner_run_leaves_no_process(monkeypatch, tmp_path):
    sent = []

    def hang(command, **options):
        base = Path(next(arg for arg in command if arg.startswith("--basetemp=")).partition("=")[2])
        token = f"hung-{tmp_path}"
        run_record(base / "test_scenario0", token)
        raise subprocess.TimeoutExpired(command, options.get("timeout"))

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "run", hang)
        patched.setitem(globals(), "left_of", lambda record: SimpleNamespace(fds=[123], close=lambda: None))
        patched.setattr(signal, "pidfd_send_signal", lambda fd, sig: sent.append((fd, sig)))
        with pytest.raises(subprocess.TimeoutExpired):
            test_nothing_left_running_cleans_up_after_a_failing_scenario(tmp_path)
    assert sent == [(123, signal.SIGKILL)]
