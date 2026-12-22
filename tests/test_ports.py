"""`tests/ports.py`: a port given to a test stays free until its server takes it."""
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests import ports

ROOT = Path(__file__).resolve().parent.parent


def test_the_system_never_gives_the_port_to_another_socket():
    """An outgoing connection, or a bind to port 0, takes a port of the system's own range."""
    low, high = map(int, Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split())
    assert all(not low <= ports.free_port() <= high for _ in range(50))


def test_two_test_processes_never_get_the_same_port():
    program = "import sys; from tests import ports; ports.candidates = lambda: [int(sys.argv[1])]; print(ports.free_port())"
    done = subprocess.run([sys.executable, "-c", program, str(ports.free_port())], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
                          capture_output=True, text=True, timeout=20)
    assert done.returncode != 0 and "no free port" in done.stderr


def test_a_port_a_server_listens_on_is_passed_over(monkeypatch):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        monkeypatch.setattr(ports, "candidates", lambda: [taken.getsockname()[1]], raising=False)
        with pytest.raises(RuntimeError, match="no free port"):
            ports.free_port()
