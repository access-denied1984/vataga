"""The cleanup of the lost-run steps: no real process of a scenario outlives it."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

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


def left_of(record):
    """The processes that still hold the token of the run `record`."""
    info = json.loads(record.read_text())
    return processes.owned(info["run_token"], None, info.get("token_env", processes.TOKEN_ENV))


def is_left(record, seconds=30):
    """Whether a process of the run remains; a killed one gets a moment to end."""
    end = time.monotonic() + seconds
    while True:
        found = left_of(record)
        left = bool(found.fds)
        found.close()
        if not left or time.monotonic() > end:
            return left
        time.sleep(0.02)


@pytest.mark.timeout(120)       # a pytest of its own runs two scenarios over real processes
def test_nothing_left_running_cleans_up_after_a_failing_scenario(tmp_path):
    (tmp_path / "forced_failure.py").write_text(FAILING)
    base = tmp_path / "inner"
    records = []
    try:
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=line", "-rN", "-n", "0", "-p", "no:cacheprovider",
                              "-p", "forced_failure", f"--basetemp={base}", *(f"tests/product/test_features.py::{name}" for name in SCENARIOS)],
                             cwd=ROOT, env={**os.environ, "PYTHONPATH": str(tmp_path)}, capture_output=True, text=True)
        folders = [folder for folder in base.iterdir() if not folder.is_symlink()]      # pytest links the last one as `<name>current`
        records = [record for folder in folders for made in ("agents/*/agent.json", "checks/*/run.json")
                   for record in folder.glob(f"scene/{made}")]
        assert run.stdout.count("forced_failure.py:4: RuntimeError") == 2, run.stdout + run.stderr
        assert {record.name for record in records} == {"agent.json", "run.json"}, "each scenario started a real run"
        assert [str(record.relative_to(base)) for record in records if is_left(record)] == []
    finally:
        for record in records:      # a red test leaves nothing either
            found = left_of(record)
            for fd in found.fds:
                try:
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            found.close()
