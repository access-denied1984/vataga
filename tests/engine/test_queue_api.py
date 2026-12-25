"""`POST /api/queue/tasks` and `DELETE /api/queue/tasks`: queueing through the tracker's status."""
import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from vataga.engine import api, daemon, events


def load(name, file):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        sys.modules[name] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[name]


dfakes = load("engine_test_daemon_fakes", "test_daemon.py")


class NoStatus(Exception):
    reason = "invalid"


class RecordingTracker(dfakes.FakeTracker):
    """Records `(event, n)`; `backlog` may be unmapped, as without `statuses.backlog`."""

    def __init__(self, mapped=("queue", "backlog")):
        super().__init__()
        self.sets, self.mapped = [], mapped

    def set_status(self, number, event):
        if event not in self.mapped:
            raise NoStatus(f"engine: no status for the event {event!r}: set repositories.<name>.statuses.{event}")
        self.sets.append((event, number))
        self.tasks[number] = replace(self.tasks[number], status=event)
        return True


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = dfakes.Machine(tmp_path, "[queue]\nparallel = 1\n")
    found.tracker = RecordingTracker()
    return found


def call(found, method, query=None, body=None):
    server = api.Server(found, found.loaded, log=events.Log(found.state, 100))
    raw = json.dumps(body).encode() if body is not None else b""
    status, out = api.ROUTES[(method, "/api/queue/tasks")](server, query or {}, {}, raw)
    return status, out, server


def test_queue_add_sets_tracker_status(machine):
    machine.tracker.add(1, status="backlog")
    machine.tracker.add(2, status="backlog")
    found = machine.core()
    status, body, _ = call(found, "POST", body={"ref": "demo#1"})
    assert status == 200 and body["mode"] and "order" in body
    machine.tracker.epic_tasks = lambda n: [] if n == 1 else [1]       # task 2 is an epic
    assert call(found, "POST", body={"ref": "demo#2"})[0] == 200
    assert machine.tracker.sets == [("queue", 1), ("queue", 2)]


def test_queue_remove_sets_backlog(machine):
    machine.tracker.add(1)
    found = machine.core()
    status, body, _ = call(found, "DELETE", query={"ref": "demo#1"})
    assert status == 200 and machine.tracker.sets == [("backlog", 1)]


def test_remove_without_backlog_status_409(machine):
    machine.tracker.mapped = ("queue",)
    machine.tracker.add(1)
    status, body, _ = call(machine.core(), "DELETE", query={"ref": "demo#1"})
    assert status == 409 and "repositories.<name>.statuses.backlog" in body["error"]


def test_bad_input_and_unknown_repository(machine):
    found = machine.core()
    assert call(found, "POST", body={"ref": "nonsense"})[0] == 400
    assert call(found, "POST", body={"ref": "nope#1"})[0] == 404
    assert call(found, "DELETE", query={})[0] == 400


def test_added_task_is_discovered_on_next_poll(machine):
    machine.tracker.add(1, status="backlog")
    found = machine.core()
    found.poll()
    assert "demo#1" not in {reference for reference, *_ in found.core.store.refs()}
    assert call(found, "POST", body={"ref": "demo#1"})[0] == 200
    found.poll()
    assert "demo#1" in {reference for reference, *_ in found.core.store.refs()}


# ---- one repository's mode, schedule and cap

def two_machine(tmp_path):
    found = dfakes.Two(tmp_path)
    found.tracker = RecordingTracker()
    return found


def put(found, name, body, listener_body=None):
    server = api.Server(found, found.loaded, log=events.Log(found.state, 100))
    status, _, content = api.dispatch(server, "PUT", f"/api/queue/repositories/{name}", {}, {}, json.dumps(body).encode())
    return status, json.loads(content), server


def test_put_one_repository_mode_leaves_other(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = two_machine(tmp_path)
    engine = found.daemon()
    status, body, server = put(engine, "demo", {"mode": "pause"})
    assert status == 200 and body == {"name": "demo", "mode": "pause", "schedule": [], "parallel": 4, "in_use": 0}
    assert not engine.may_start("demo") and engine.may_start("other")
    listed = api.ROUTES[("GET", "/api/queue")](server, {}, {}, b"")[1]["repositories"]
    assert [(one["name"], one["mode"]) for one in listed] == [("demo", "pause"), ("other", "always")]
    assert [one["kind"] for one in server.events.after(0)] == ["queue"]
    status, body, _ = put(engine, "demo", {"schedule": ["22:00-07:00"], "parallel": 2})
    assert status == 200 and body == {"name": "demo", "mode": "pause", "schedule": ["22:00-07:00"], "parallel": 2, "in_use": 0}


@pytest.mark.parametrize("body, field", [({"parallel": 0}, "parallel"), ({"parallel": "2"}, "parallel"), ({"parallel": True}, "parallel"),
                                         ({"mode": "never"}, "mode"), ({"schedule": ["night"]}, "schedule"),
                                         ({"schedule": "22:00-07:00"}, "schedule"), ({"order": []}, "order"), ({}, "mode")])
def test_put_invalid_parallel_400(tmp_path, monkeypatch, body, field):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = two_machine(tmp_path)
    engine = found.daemon()
    before = found.engine_file.read_text()
    status, answer, _ = put(engine, "demo", body)
    assert status == 400 and field in answer["error"]
    assert found.engine_file.read_text() == before


def test_put_unknown_repository_404(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = two_machine(tmp_path)
    assert put(found.daemon(), "nope", {"mode": "pause"})[0] == 404


def test_put_repository_not_handed_over_400_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = two_machine(tmp_path)
    found.configure(other='[repositories.idle]\ntracker = "github:acme/idle"')
    engine = found.daemon()
    before = found.engine_file.read_text()
    status, answer, server = put(engine, "idle", {"mode": "pause"})
    assert status == 400 and "repositories.idle.engine" in answer["error"]
    assert found.engine_file.read_text() == before and server.events.after(0) == []
