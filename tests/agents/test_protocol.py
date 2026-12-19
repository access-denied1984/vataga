"""The run files of vataga/agents/protocol.py; every value here is synthetic."""
import json
import os
import stat

import pytest

from vataga.agents import protocol


from tests.agents.specs import spec


def test_run_json_round_trip(tmp_path):
    protocol.write_run(tmp_path, spec())
    assert stat.S_IMODE(os.stat(tmp_path / "run.json").st_mode) == 0o600
    assert json.loads((tmp_path / "run.json").read_text())["protocol"] == 1
    assert protocol.read_run(tmp_path) == spec()
    protocol.write_run(tmp_path, spec(endpoint=None, resume=None, effort=None, hooks=(), mcp_servers={}))
    assert protocol.read_run(tmp_path) == spec(endpoint=None, resume=None, effort=None, hooks=(), mcp_servers={})


def test_run_json_other_protocol_refused(tmp_path):
    protocol.write_run(tmp_path, spec())
    data = json.loads((tmp_path / "run.json").read_text())
    (tmp_path / "run.json").write_text(json.dumps({**data, "protocol": 2}))
    with pytest.raises(protocol.ProtocolError, match="protocol"):
        protocol.read_run(tmp_path)
    del data["prompt"]
    (tmp_path / "run.json").write_text(json.dumps(data))
    with pytest.raises(protocol.ProtocolError, match="prompt"):
        protocol.read_run(tmp_path)


def test_events_skip_bad_lines(tmp_path):
    protocol.append_event(tmp_path, {"type": "message", "text": "a"})
    with (tmp_path / "events.jsonl").open("a") as out:
        out.write("not json\n[1]\n")
    protocol.append_event(tmp_path, {"type": "session", "id": "s"})
    assert protocol.read_events(tmp_path) == [{"type": "message", "text": "a"}, {"type": "session", "id": "s"}]
    assert protocol.read_events(tmp_path / "none") == []


def test_outcome_atomic(tmp_path):
    assert protocol.read_outcome(tmp_path) is None
    protocol.write_outcome(tmp_path, {"verdict": "done", "data": {}, "session": None, "usage": None})
    assert protocol.read_outcome(tmp_path)["verdict"] == "done"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["outcome.json"]       # no temporary file is left
    (tmp_path / "outcome.json").write_text("{")
    assert protocol.read_outcome(tmp_path) is None


def test_validate_unknown_verdict():
    assert protocol.validate(spec(result_schema=None), {"verdict": "done", "data": {}}) == []
    errors = protocol.validate(spec(result_schema=None), {"verdict": "nope", "data": {}})
    assert errors and "nope" in errors[0]
    assert protocol.validate(spec(), {"verdict": "done"})


def test_result_schema_extends_data():
    schema = protocol.result_schema(spec())
    assert schema["properties"]["data"] == {"type": "object", "required": ["summary"]}
    assert schema["properties"]["verdict"] == {"enum": ["done", "split"]}
    assert protocol.validate(spec(), {"verdict": "done", "data": {}}) != []
    assert protocol.validate(spec(), {"verdict": "done", "data": {"summary": "x"}}) == []


def test_hidden_values_masked_in_events_and_outcome(tmp_path):
    protocol.hide(["synthetic-secret-1"])
    try:
        protocol.append_event(tmp_path, {"type": "message", "text": "has synthetic-secret-1"})
        protocol.write_outcome(tmp_path, {"verdict": "done", "data": {"k": "synthetic-secret-1"}})
    finally:
        protocol.hide([])
    assert "synthetic-secret-1" not in (tmp_path / "events.jsonl").read_text() + (tmp_path / "outcome.json").read_text()


def test_failure_of_normalizes_a_failure(tmp_path):
    assert protocol.failure_of({"kind": "limit", "scope": "model", "retry_after": 5, "stage": None, "detail": "x"}) == {
        "kind": "limit", "scope": "model", "retry_after": 5, "stage": None, "detail": "x"}
    assert protocol.failure_of({"kind": "nope"})["kind"] == "client"          # an unknown kind reads as client
    assert protocol.failure_of({"kind": "lost", "detail": "process gone"})["kind"] == "client"   # adapter kinds exclude lost
    assert protocol.failure_of(protocol.Failure("auth", "provider", 7))["retry_after"] == 7
    assert protocol.failure_of({"kind": "client", "detail": "x" * 900})["detail"] == "x" * 500
    assert protocol.failure_of(None) is None and protocol.failure_of("limit") is None


def test_the_session_file_names_the_session_as_soon_as_it_is_known(tmp_path):
    assert protocol.read_session(tmp_path) is None
    protocol.write_session(tmp_path, "s1")
    assert protocol.read_session(tmp_path) == "s1"
    assert (tmp_path / "session").read_text() == "s1"
    protocol.write_session(tmp_path, "s2")
    assert protocol.read_session(tmp_path) == "s2"
