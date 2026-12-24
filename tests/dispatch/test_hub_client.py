"""A runner's HTTP client of its hub's leases (`remote.client`) against the hub's routes."""
import contextlib
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from tests.dispatch.hub_world import HubWorld
from vataga import shipped
from vataga.dispatch.adapters import remote
from vataga.engine import settings
from vataga.engine.fleet import routes


@pytest.fixture
def hub(tmp_path):
    found = HubWorld(tmp_path / "hub", on='["beta"]')
    found.polled()
    yield found
    found.close()


@pytest.fixture
def served(hub, tmp_path):
    """`(client, seen tokens)`: the client of the machine beta, whose hub answers on a local port."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.headers["Authorization"])
            body = self.rfile.read(int(self.headers["Content-Length"]))
            status, answer = routes.HUB_ROUTES[("POST", self.path)](hub.server, {}, {":machine": "beta"}, body)
            content = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    folder = tmp_path / "beta"
    folder.mkdir()
    (folder / "token").write_text("synthetic-token\n")
    machine = folder / "machine.toml"
    machine.write_text("")
    (folder / "engine.toml").write_text(f'[machine]\nname = "beta"\n[hub]\nurl = "http://127.0.0.1:{server.server_port}/"\ntoken_file = "{folder / "token"}"\n')
    loaded = settings.load(None, machine, shipped=shipped.DIR)
    yield SimpleNamespace(post=remote.client(lambda: loaded, machine), seen=seen, server=server)
    server.shutdown()
    server.server_close()


def executor():
    return {"machine": "beta", "epoch": 1}


def test_a_runner_takes_renews_and_reports_over_http(hub, served):
    hub.ready(1)
    status, taken = served.post("take", {"executor": executor(), "slots": {"app": 1}, "capabilities": {"repositories": ["app"]}})
    [lease] = taken["leases"]
    assert status == 200 and lease["reference"] == "app#1" and served.seen == ["Machine synthetic-token"]
    held = {"reference": "app#1", "generation": lease["generation"]}
    assert served.post("renew", {"executor": executor(), "leases": [held]})[1]["lost"] == []
    assert served.post("done", {"executor": executor(), **held, "outcome": {"decision": "wait"}})[0] == 200
    assert hub.leases() == {}


def test_a_lease_given_away_is_answered_not_raised(served):
    status, answer = served.post("done", {"executor": executor(), "reference": "app#1", "generation": [1, "alpha", 1],
                                          "outcome": {"decision": "wait"}})
    assert (status, answer) == (409, {"error": "lost"})


@pytest.mark.parametrize("body", [{}, {"executor": {"machine": "gamma", "epoch": 1}}])
def test_a_refused_request_is_unreachable(served, body):
    with pytest.raises(remote.Unreachable):
        served.post("take", body)


@pytest.mark.parametrize("granted", [None, 30])         # the hub's `ttl`, once it has said it, may be shorter than the runner's `lease.ttl`
def test_a_call_of_the_hub_cannot_outlast_a_lease(tmp_path, monkeypatch, granted):
    """The core's turn waits for these calls, and renews no lease meanwhile: three of them fit in a third of a lease."""
    (tmp_path / "token").write_text("synthetic-token\n")
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(f'[machine]\nname = "beta"\n[hub]\nurl = "https://hub.invalid"\ntoken_file = "{tmp_path / "token"}"\n')
    loaded = settings.load(None, machine, shipped=shipped.DIR)
    waits = []

    def urlopen(request, timeout):
        waits.append(timeout)
        rows = [] if granted is None else [{"reference": "app#1", "ttl": granted}]
        content = json.dumps({"leases": rows}).encode()
        return contextlib.nullcontext(SimpleNamespace(status=200, read=lambda: content))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    post = remote.client(lambda: loaded, machine)
    for what in ("take", "renew", "done"):
        post(what, {})
    ttl = granted or loaded.value("lease.ttl")
    assert all(3 * wait < ttl / 3 for wait in waits[1:]) and 3 * waits[0] < loaded.value("lease.ttl") / 3
