"""A fake Hermes for the engine tests: the recordings tests/agents/data/hermes_<case>.jsonl served by tests/agents/fake_gateway.py.

`install(tmp_path, monkeypatch)` starts a gateway in the test process (`describe`'s two calls are answered from the `describe` recording,
every other connection from `case`), points `agents.hermes.client.binary` at the stand-in `hermes` command and returns those machine
settings. The recording's result (`RECORDED`) can be replaced by `result`. `log(tmp_path)` is what the stand-in command saw. `stop()` shuts
the gateways started. HOME is moved into `tmp_path`: the adapter keeps its session map under it."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from tests.agents.fake_gateway import FakeGateway

AGENTS = Path(__file__).resolve().parent.parent / "agents"
RECORDED = {"verdict": "done", "data": {"summary": "all done"}}
SESSION = "local-0f7078a13235232a34bc7722a10ecf1a30a0b3b64a98dca1ce916e1019ed39c2"       # the session of the `final` recording
STARTED: list = []
AVAILABLE = importlib.util.find_spec("websockets") is not None       # a declared runtime dependency; an environment without it skips the gateway tests
needs_gateway = pytest.mark.skipif(not AVAILABLE, reason="websockets is not installed")


def recording(case) -> list:
    return [json.loads(line) for line in (AGENTS / "data" / f"hermes_{case}.jsonl").read_text().splitlines()]


class Replay:
    """The first frame already read, then the socket: lets a gateway choose its recording by what the client asks first."""

    def __init__(self, socket, first):
        self.socket, self.first = socket, first

    def send(self, data):
        self.socket.send(data)

    def __iter__(self):
        yield self.first
        yield from self.socket


class Gateway(FakeGateway):
    def __init__(self, entries):
        super().__init__(entries)
        self.describe = recording("describe")

    def _serve(self, socket) -> None:
        first = socket.recv()
        entries = self.describe if json.loads(first)["method"] == "plugins.list" else self.entries
        one = FakeGateway(entries)
        one.seen = self.seen        # a frame is seen when it arrives, not when the connection closes: the run may be over before that
        one._serve(Replay(socket, first))
        self.problem = self.problem or one.problem


def install(tmp_path, monkeypatch, result=None, case="final", profile=None) -> str:
    if not AVAILABLE:
        return ""                   # the tests that need the gateway carry `needs_gateway`; the others do without it
    entries = recording(case)
    if result is not None:
        text = json.dumps(entries).replace(json.dumps(json.dumps(RECORDED))[1:-1], json.dumps(json.dumps(result))[1:-1])
        entries = json.loads(text)
    gateway = Gateway(entries)
    gateway.__enter__()
    STARTED.append(gateway)
    binary = tmp_path / "bin" / "hermes"
    binary.parent.mkdir(exist_ok=True)
    binary.write_text(f'#!/bin/sh\nFAKE_URL="{gateway.url}" FAKE_LOG="{tmp_path / "hermes.log"}" exec "{sys.executable}" "{AGENTS / "fake_gateway.py"}" "$@"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    install.gateway = gateway
    return f"[agents.hermes.client]\nbinary = {json.dumps(str(binary))}\n"


def stop() -> None:
    while STARTED:
        STARTED.pop().__exit__()


def log(tmp_path) -> list[dict]:
    return [json.loads(line) for line in (tmp_path / "hermes.log").read_text().splitlines()]


def sent(method) -> list[dict]:
    return [frame["params"] for frame in install.gateway.seen if frame["method"] == method]
