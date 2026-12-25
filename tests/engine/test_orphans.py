"""The watcher an earlier release left (`orphans.end_watcher`), and what a run's folder tells of its launch."""
import json
import subprocess
import sys
from pathlib import Path

from vataga.engine import orphans, processes

ROOT = Path(__file__).resolve().parents[2]
NEWER = processes.FORMAT + 1
HOLDS = """
import sys, time
from vataga.engine import orphans
with orphans.held(sys.argv[1]):
    print("held", flush=True)
    time.sleep(60)
"""


def test_the_holder_of_the_watcher_lock_is_ended(tmp_path):
    watcher = subprocess.Popen([sys.executable, "-c", HOLDS, str(tmp_path)], stdout=subprocess.PIPE, text=True,
                               env={"PYTHONPATH": str(ROOT)})
    try:
        assert watcher.stdout.readline() == "held\n"
        orphans.end_watcher(tmp_path)
        assert watcher.wait(timeout=5) is not None
        with orphans.held(tmp_path) as free:
            assert free
    finally:
        watcher.kill()
        watcher.wait()


def test_with_no_watcher_nothing_is_made(tmp_path):
    orphans.end_watcher(tmp_path / "daemon")
    assert not (tmp_path / "daemon").exists()


def test_launch_identity_reads_every_format_and_none_when_unreadable(tmp_path):
    for name, content in (("a", {"pid": 3, "run_token": "t"}), ("b", {"format": NEWER, "pid": None, "run_token": "u"})):
        (tmp_path / name).mkdir()
        (tmp_path / name / "agent.json").write_text(json.dumps(content))
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "run.json").write_text(json.dumps({"run_token": "v", "pid": 5}))
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "run.json").write_text("{")
    assert [processes.launch_identity(tmp_path / n) for n in "abcde"] == [("t", 3), ("u", None), ("v", 5), (None, None), (None, None)]
