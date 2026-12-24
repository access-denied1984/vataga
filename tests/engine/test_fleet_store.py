"""The hub store (C4): `vataga/engine/fleet/store.py`."""
import base64
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from vataga.engine.fleet import store

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


def machine(name="beta", token="secret-token"):
    return store.Machine(name, hashlib.sha256(token.encode()).hexdigest(), "2030-01-01T00:00:00+00:00", None)


def test_machine_round_trip(tmp_path):
    row = store.Machine("beta", "ab", "t0", "t1", version="1", slots_free=2, slots_total=3,
                        capabilities={"agents": ["claude"]}, poll_sent_at="t2")
    store.save_machine(tmp_path, row)
    assert store.machines(tmp_path) == {"beta": row}
    assert store.remove_machine(tmp_path, "beta") is True
    assert store.remove_machine(tmp_path, "beta") is False
    assert store.machines(tmp_path) == {}


def test_by_token_matches_hash_only(tmp_path):
    store.save_machine(tmp_path, machine("beta", "secret-token"))
    assert store.by_token(tmp_path, "secret-token").name == "beta"
    assert store.by_token(tmp_path, "other") is None
    assert store.by_token(tmp_path, "") is None
    for path in (tmp_path / "fleet").iterdir():
        assert b"secret-token" not in path.read_bytes()


def test_term(tmp_path):
    assert store.term(tmp_path) is None
    store.set_term(tmp_path, 3, "alpha", "https://hub.example")
    assert store.term(tmp_path) == (3, "alpha")


def test_code_single_use_and_expiry(tmp_path):
    code = store.make_code(tmp_path, 600, NOW)
    assert store.use_code(tmp_path, code, NOW + timedelta(seconds=10)) is True
    assert store.use_code(tmp_path, code, NOW + timedelta(seconds=11)) is False
    late = store.make_code(tmp_path, 600, NOW)
    assert store.use_code(tmp_path, late, NOW + timedelta(seconds=601)) is False
    assert store.use_code(tmp_path, late, NOW) is False       # an expired code is gone
    assert store.use_code(tmp_path, "unknown", NOW) is False
    for path in (tmp_path / "fleet").iterdir():
        assert code.encode() not in path.read_bytes()


def test_code_is_128_bits(tmp_path):
    code = store.make_code(tmp_path, 600, NOW)
    assert len(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))) == 16
    assert store.make_code(tmp_path, 600, NOW) != code


def test_commands_pending_oldest_first_per_machine(tmp_path):
    first = store.enqueue(tmp_path, "beta", "wake", {"reference": "owner/app#1"})
    other = store.enqueue(tmp_path, "gamma", "wake", {})
    second = store.enqueue(tmp_path, "beta", "stop", {})
    assert len(first.id) == 32 and first.id != second.id
    assert [c.id for c in store.pending(tmp_path, "beta")] == [first.id, second.id]
    store.record_result(tmp_path, store.Result(first.id, "ok", {}, "t"), 10)
    assert [c.id for c in store.pending(tmp_path, "beta")] == [second.id]
    assert [c.id for c in store.pending(tmp_path, "gamma")] == [other.id]


def test_result_recorded_once(tmp_path):
    command = store.enqueue(tmp_path, "beta", "wake", {})
    kept = store.record_result(tmp_path, store.Result(command.id, "ok", {"a": 1}, "t1"), 10)
    again = store.record_result(tmp_path, store.Result(command.id, "refused", {}, "t2"), 10)
    assert again == kept
    assert store.result_of(tmp_path, command.id).outcome == "ok"
    assert store.result_of(tmp_path, "missing") is None


def test_results_cut_to_keep(tmp_path):
    for number in range(15):
        store.record_result(tmp_path, store.Result(f"id{number}", "ok", {}, "t"), 10)
    assert store.result_of(tmp_path, "id0") is None
    assert store.result_of(tmp_path, "id4") is None
    assert store.result_of(tmp_path, "id5").id == "id5"
    assert store.result_of(tmp_path, "id14").id == "id14"


def test_atomic_write_keeps_old_on_crash(tmp_path, monkeypatch):
    store.save_machine(tmp_path, machine("beta"))
    before = (tmp_path / "fleet" / "machines.json").read_bytes()

    def crash(*args):
        raise OSError("crash")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        store.save_machine(tmp_path, machine("gamma"))
    monkeypatch.undo()
    assert (tmp_path / "fleet" / "machines.json").read_bytes() == before
    assert sorted(p.name for p in (tmp_path / "fleet").iterdir()) == [".lock", "machines.json"]
    assert list(store.machines(tmp_path)) == ["beta"]


def test_touch_machine_changes_only_the_row_of_the_same_token(tmp_path):
    row = machine("beta", "a")
    assert store.touch_machine(tmp_path, "beta", row.token_sha256, {"version": "2"}) is None      # no row
    assert store.machines(tmp_path) == {}
    store.save_machine(tmp_path, row)
    assert store.touch_machine(tmp_path, "beta", machine("beta", "b").token_sha256, {"version": "2"}) is None
    assert store.machines(tmp_path) == {"beta": row}
    touched = store.touch_machine(tmp_path, "beta", row.token_sha256, {"version": "2", "slots_free": 1})
    assert (touched.version, touched.slots_free, touched.joined_at) == ("2", 1, row.joined_at)
    assert store.machines(tmp_path) == {"beta": touched}


@pytest.mark.parametrize("key", ["name", "token_sha256", "joined_at", "hub", "unknown"])
def test_touch_machine_refuses_identity_fields(tmp_path, key):
    row = machine()
    store.save_machine(tmp_path, row)
    with pytest.raises(ValueError):
        store.touch_machine(tmp_path, "beta", row.token_sha256, {key: "x"})
    assert store.machines(tmp_path) == {"beta": row}


def test_revoke_drops_pending_commands(tmp_path):
    store.save_machine(tmp_path, machine("beta", "a"))
    store.enqueue(tmp_path, "beta", "wake", {})
    kept = store.enqueue(tmp_path, "gamma", "wake", {})
    assert store.remove_machine(tmp_path, "beta") is True
    store.save_machine(tmp_path, machine("beta", "b"))
    assert store.pending(tmp_path, "beta") == []
    assert [c.id for c in store.pending(tmp_path, "gamma")] == [kept.id]
