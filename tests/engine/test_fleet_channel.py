"""The hub's poll channel and command queue (C5, C6, C9): `vataga/engine/fleet/channel.py`, `keys.py`, the poll routes."""
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import api, settings
from vataga.engine.fleet import admission, channel, claims, clock, keys, replica, store
from vataga.engine.fleet.ports import Hold


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(channel, "SEEN", {})
    return tmp_path


@pytest.fixture
def loaded(folder):
    (folder / "engine.toml").write_text(
        f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{folder / "api.token"}"\n[hub]\nport = 1\npoll_wait = 1\n')
    return settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)


@pytest.fixture
def server(loaded, folder):
    found = api.Server(SimpleNamespace(state=folder / "state"), loaded, ports=(0, 0))
    class EphemeralPort(int):
        def __bool__(self):
            return True

    value = loaded.value
    loaded.value = lambda key: EphemeralPort(0) if key == "hub.port" else value(key)
    try:
        found.start()
    finally:
        loaded.value = value
    yield found
    found.stop()


def test_hub_starts_when_an_old_probe_port_is_occupied(request, monkeypatch):
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        monkeypatch.setitem(globals(), "free_port", lambda: occupied.getsockname()[1])
        server = request.getfixturevalue("server")
        assert server.hub_port != occupied.getsockname()[1]


def joined(server, name="beta", token="tok-beta"):
    import hashlib
    store.save_machine(server.state, store.Machine(name, hashlib.sha256(token.encode()).hexdigest(), store.now_text(), None))
    return token


def hub(server, path, body, token):
    headers = {"authorization": f"Machine {token}"} if token else {}
    status, _, content = api.route("hub", "POST", path, {}, headers, json.dumps(body).encode())
    return status, json.loads(content)


def owner(server, path):
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "GET", path, {}, headers, b"")
    return status, json.loads(content)


def test_poll_updates_snapshot_and_sent_at(server):
    token = joined(server)
    status, body = hub(server, "/api/hub/poll", {"machine": "beta", "sent_at": "2030-01-01T00:00:00+00:00", "version": "1.2",
                       "commit": "abc", "api_url": "https://b", "slots_free": 2, "slots_total": 3, "leases": ["owner/app#1"],
                       "capabilities": {"agents": ["claude"]}}, token)
    assert status == 200 and {"term", "hub_url", "hub_commit", "commands", "keys", "keys_sha", "tokens", "acks", "ledger"} <= set(body)
    row = store.machines(server.state)["beta"]
    assert (row.version, row.commit, row.api_url, row.slots_free, row.slots_total) == ("1.2", "abc", "https://b", 2, 3)
    assert row.poll_sent_at == "2030-01-01T00:00:00+00:00" and row.last_seen and row.capabilities == {"agents": ["claude"]}
    by = {r["name"]: r for r in owner(server, "/api/machines")[1]}
    assert by["beta"]["slots"] == {"free": 2, "total": 3} and by["beta"]["commit"] == "abc"


def test_poll_renews_listed_leases(server):
    token = joined(server)
    lease = store.grant(server.state, "owner/app#1", "beta", (1, "alpha"))
    hub(server, "/api/hub/poll", {"machine": "beta", "leases": ["owner/app#1"]}, token)
    assert store.leases(server.state)["owner/app#1"].renewed != lease.renewed


def test_poll_returns_pending_commands(server):
    token = joined(server)
    one = store.enqueue(server.state, "beta", "wake", {"reference": "owner/app#1"})
    store.enqueue(server.state, "gamma", "wake", {})
    status, body = hub(server, "/api/hub/poll", {"machine": "beta"}, token)
    assert status == 200 and [c["id"] for c in body["commands"]] == [one.id] and body["commands"][0]["kind"] == "wake"


def test_poll_held_until_command_or_wait(server):
    token = joined(server)
    began = time.monotonic()
    status, body = hub(server, "/api/hub/poll", {"machine": "beta", "wait": True}, token)
    assert status == 200 and body["commands"] == [] and time.monotonic() - began >= 0.9
    found = []
    thread = threading.Thread(target=lambda: found.append(hub(server, "/api/hub/poll", {"machine": "beta", "wait": True}, token)))
    thread.start()
    time.sleep(0.2)
    store.enqueue(server.state, "beta", "wake", {})
    thread.join(5)
    assert found and len(found[0][1]["commands"]) == 1 and time.monotonic() - began < 2.5


def test_result_recorded_once(server):
    token = joined(server)
    command = store.enqueue(server.state, "beta", "wake", {})
    first = hub(server, "/api/hub/result", {"id": command.id, "outcome": "ok", "detail": {"n": 1}}, token)
    again = hub(server, "/api/hub/result", {"id": command.id, "outcome": "refused", "detail": {}}, token)
    assert first == (200, {"ok": True}) and again[0] == 200
    assert store.result_of(server.state, command.id).outcome == "ok" and store.pending(server.state, "beta") == []
    assert hub(server, "/api/hub/result", {"id": "nope", "outcome": "ok"}, token)[0] == 404
    assert hub(server, "/api/hub/result", {"outcome": "ok"}, token)[0] == 400


def test_poll_unknown_token_401_refused(server):
    joined(server)
    assert hub(server, "/api/hub/poll", {"machine": "beta"}, "wrong") == (401, {"error": "refused"})
    assert hub(server, "/api/hub/poll", {"machine": "beta"}, None) == (401, {"error": "refused"})
    assert hub(server, "/api/hub/result", {"id": "x", "outcome": "ok"}, "wrong")[0] == 401


def test_results_in_poll_body_recorded(server):
    token = joined(server)
    command = store.enqueue(server.state, "beta", "wake", {})
    status, body = hub(server, "/api/hub/poll", {"machine": "beta", "results": [{"id": command.id, "outcome": "ok", "detail": {}}]}, token)
    assert status == 200 and body["commands"] == [] and store.result_of(server.state, command.id).outcome == "ok"


def test_poll_higher_term_409(server):
    token = joined(server)
    store.set_term(server.state, 3, "alpha", "http://h")
    assert hub(server, "/api/hub/poll", {"machine": "beta", "term": [4, "beta"]}, token) == (409, {"term": [3, "alpha"], "hub_url": "http://h"})
    assert hub(server, "/api/hub/poll", {"machine": "beta", "term": [3, "alpha"]}, token)[0] == 200


def test_poll_bad_body_400(server):
    token = joined(server)
    assert hub(server, "/api/hub/poll", {"machine": "gamma"}, token)[0] == 400


def test_machines_online_from_last_seen(server, monkeypatch):
    token = joined(server)
    now = [1000.0]
    monkeypatch.setattr(clock, "elapsed", lambda: now[0])
    assert not {r["name"]: r for r in owner(server, "/api/machines")[1]}["beta"]["online"]
    hub(server, "/api/hub/poll", {"machine": "beta"}, token)
    assert {r["name"]: r for r in owner(server, "/api/machines")[1]}["beta"]["online"]
    now[0] += 120 + 1 + server.loaded.value("hub.poll_wait") - 1      # ttl + wait is the limit
    assert {r["name"]: r for r in owner(server, "/api/machines")[1]}["beta"]["online"]
    now[0] += 2
    assert not {r["name"]: r for r in owner(server, "/api/machines")[1]}["beta"]["online"]



def test_answer_tokens_are_hashes(server):
    token = joined(server)
    status, body = hub(server, "/api/hub/poll", {"machine": "beta"}, token)
    assert token not in json.dumps(body) and store.machines(server.state)["beta"].token_sha256 in body["tokens"].values()


def test_keys_render_non_own_only(folder):
    (folder / "engine.toml").write_text('[machine]\nname = "alpha"\n[queue]\norder = ["a"]\n[hub]\nport = 5\n'
                                        '[repositories."owner/app"]\ndelivery = "pr"\n')
    loaded = settings.load("owner/app", machine_file=folder / "machine.toml", shipped=shipped.DIR)
    sent = keys.render({"owner/app": loaded})
    assert set(sent) == {"", "owner/app"}
    assert "queue.order" in sent[""] and "machine" not in sent[""] and "hub.port" not in sent[""]
    assert 'delivery = "pr"' in sent[""]
    assert "own" not in sent["owner/app"] and keys.sha(sent) == keys.sha(dict(sent)) != keys.sha({})


def test_keys_write_atomic_and_prunes(tmp_path):
    assert keys.write(tmp_path, {"": "queue.order = [\"a\"]\n", "owner/app": "x = 1\n", "owner/old": "y = 1\n"}) is True
    assert (tmp_path / "fleet.toml").read_text() == 'queue.order = ["a"]\n' and (tmp_path / "fleet" / "owner" / "app.toml").is_file()
    assert keys.write(tmp_path, {"": "queue.order = [\"a\"]\n", "owner/app": "x = 1\n", "owner/old": "y = 1\n"}) is False
    assert keys.write(tmp_path, {"": "", "owner/app": "x = 1\n"}) is True
    assert not (tmp_path / "fleet" / "owner" / "old.toml").exists() and (tmp_path / "fleet" / "owner" / "app.toml").is_file()
    assert keys.write(tmp_path, {"": ""}) is True
    assert not (tmp_path / "fleet").exists() or not list((tmp_path / "fleet").rglob("*"))
    assert not [p for p in tmp_path.rglob("*") if p.name.endswith(".tmp")]


def test_hub_commit_and_version_filled(server):
    token = joined(server)
    _, body = hub(server, "/api/hub/poll", {"machine": "beta"}, token)
    by = {r["name"]: r for r in owner(server, "/api/machines")[1]}
    assert body["hub_commit"] and by["alpha"]["commit"] == body["hub_commit"] and by["alpha"]["version"]


def test_poll_malformed_term_or_slots_400(server):
    token = joined(server)
    assert hub(server, "/api/hub/poll", {"machine": "beta", "term": ["a", 1]}, token)[0] == 400
    assert hub(server, "/api/hub/poll", {"machine": "beta", "slots_free": "x"}, token)[0] == 400


def test_poll_appends_journal_and_acknowledges(server):
    token = joined(server)
    batch = [{'repository': 'owner/app', 'name': '0', 'offset': 0, 'lines': ['{"asked":"help"}\n']}]
    status, body = hub(server, '/api/hub/poll', {'machine': 'beta', 'journal': batch}, token)
    assert status == 200 and body['acks']['journal'] == {'owner/app#0': 17}
    assert (server.state / 'fleet/replica/beta/journal/owner/app/0.jsonl').read_bytes() == b'{"asked":"help"}\n'


def rejoin(server, token):
    store.remove_machine(server.state, "beta")
    return joined(server, token=token)


def test_stale_heartbeat_cannot_restore_a_revoked_token(server):
    joined(server, token="old")
    stale = store.machines(server.state)["beta"]
    rejoin(server, "new")
    fresh = store.machines(server.state)["beta"]
    lease = store.grant(server.state, "owner/app#1", "beta", (1, "alpha"))
    now = datetime.now(timezone.utc) + timedelta(seconds=5)
    body = {"version": "old", "leases": ["owner/app#1"]}
    assert channel.heartbeat(server.state, "beta", stale.token_sha256, body, now) is None
    assert store.machines(server.state)["beta"] == fresh
    assert store.leases(server.state)["owner/app#1"] == lease and "beta" not in channel.SEEN
    assert hub(server, "/api/hub/poll", {"machine": "beta", **body}, "old") == (401, {"error": "refused"})
    assert store.machines(server.state)["beta"] == fresh


@pytest.mark.parametrize("rejoined", [True, False])
def test_poll_revoked_after_authentication_records_nothing(server, monkeypatch, rejoined):
    old = joined(server, token="old")
    command = store.enqueue(server.state, "beta", "wake", {})
    found_by_token = store.by_token
    fresh = {}

    def revoke_meanwhile(state, token):
        found = found_by_token(state, token)
        if rejoined:
            rejoin(server, "new")
            fresh["command"] = store.enqueue(state, "beta", "wake", {})
        else:
            store.remove_machine(state, "beta")
        fresh["rows"] = store.machines(state)
        return found

    monkeypatch.setattr(store, "by_token", revoke_meanwhile)
    batch = [{"repository": "owner/app", "name": "0", "offset": 0, "lines": ["{}\n"]}]
    results = [{"id": key, "outcome": "ok", "detail": {}} for key in (command.id,)]
    assert hub(server, "/api/hub/poll", {"machine": "beta", "results": results, "journal": batch}, old) == (401, {"error": "refused"})
    assert store.machines(server.state) == fresh["rows"]
    assert store.result_of(server.state, command.id) is None
    assert not (server.state / "fleet" / "replica").exists()
    if rejoined:
        assert [c.id for c in store.pending(server.state, "beta")] == [fresh["command"].id]


# A poll registers its claims before ingesting its journal lines, through the real listener.

A, B = "a" * 32, "b" * 32
ONE, TWO = "owner/app#1", "owner/app#2"


def send(server, token, body):
    request = urllib.request.Request(f"http://127.0.0.1:{server.hub_port}/api/hub/poll", json.dumps(body).encode(),
                                     {"Authorization": f"Machine {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def sequenced(epoch, seq, offsets, line=None, offset=0):
    body = {"machine": "beta", "runner_epoch": epoch, "poll_seq": seq, "begun_offsets": offsets}
    if line is not None:
        body["journal"] = [{"repository": "owner/app", "name": "1", "offset": offset, "lines": [line]}]
    return body


def replicated(server):
    file = server.state / "fleet" / "replica" / "beta" / "journal" / "owner" / "app" / "1.jsonl"
    return file.read_bytes() if file.exists() else b""


class Pause:
    """Stops the calling thread until the test lets it go."""

    def __init__(self):
        self.reached, self.go = threading.Event(), threading.Event()

    def __call__(self):
        self.reached.set()
        assert self.go.wait(10)


def in_thread(server, token, body):
    found = []
    thread = threading.Thread(target=lambda: found.append(send(server, token, body)), daemon=True)
    thread.start()
    return thread, found


def test_claim_visible_while_ingest_paused(server, monkeypatch):
    token = joined(server)
    pause, append = Pause(), replica.append

    def paused(*args):
        pause()
        return append(*args)

    monkeypatch.setattr(replica, "append", paused)
    thread, found = in_thread(server, token, sequenced(A, 1, {ONE: 120}, "{}\n"))
    assert pause.reached.wait(10)
    assert claims.holders(server.state, ONE) == {"beta": 120} and replicated(server) == b""
    pause.go.set()
    thread.join(10)
    assert found[0][0] == 200 and found[0][1]["acks"]["journal"] == {ONE: 3}


def test_paused_poll_blocks_grant(server, monkeypatch):
    token = joined(server)
    pause, append = Pause(), replica.append

    def paused(*args):
        pause()
        return append(*args)

    monkeypatch.setattr(replica, "append", paused)
    poll, _ = in_thread(server, token, sequenced(A, 1, {ONE: 120}, "{}\n"))
    assert pause.reached.wait(10)
    found = []
    grant = threading.Thread(target=lambda: found.append(admission.grant_if_clear(server.state, ONE, "alpha", (1, "alpha"))),
                             daemon=True)
    grant.start()
    grant.join(10)
    assert found == [Hold("claimed by beta")] and replicated(server) == b""
    pause.go.set()
    poll.join(10)


@pytest.mark.parametrize("change, field", [({"poll_seq": 0}, "poll_seq"), ({"runner_epoch": "x"}, "runner_epoch")])
def test_invalid_claims_change_nothing(server, change, field):
    token = joined(server)
    assert send(server, token, sequenced(A, 1, {ONE: 1}, "{}\n"))[0] == 200
    command = store.enqueue(server.state, "beta", "wake", {})
    seen, kept = store.machines(server.state)["beta"], replicated(server)
    body = {**sequenced(A, 2, {TWO: 1}, "{}\n", 3), "results": [{"id": command.id, "outcome": "ok"}], **change}
    assert send(server, token, body) == (400, {"error": f"invalid claim fields: {field}"})
    assert store.machines(server.state)["beta"] == seen and replicated(server) == kept
    assert store.result_of(server.state, command.id) is None
    assert claims.holders(server.state, ONE) == {"beta": 1} and claims.holders(server.state, TWO) == {}


def test_replayed_poll_is_acknowledged_again(server):
    token = joined(server)
    body = sequenced(A, 1, {ONE: 1}, "{}\n")
    first, again = send(server, token, body), send(server, token, body)
    assert first[1]["acks"]["journal"] == again[1]["acks"]["journal"] == {ONE: 3} and replicated(server) == b"{}\n"


def test_stale_poll_keeps_newer_claims(server):
    token = joined(server)
    assert send(server, token, sequenced(A, 5, {ONE: 5}))[0] == 200
    status, body = send(server, token, sequenced(A, 4, {TWO: 4}, "{}\n"))
    assert status == 200 and body["acks"]["journal"] == {} and replicated(server) == b""
    assert claims.holders(server.state, ONE) == {"beta": 5} and claims.holders(server.state, TWO) == {}


def test_legacy_poll_ingested_only_before_the_first_epoch(server):
    token = joined(server)
    batch = sequenced(A, 1, {}, "{}\n")["journal"]
    status, body = send(server, token, {"machine": "beta", "begun": [TWO], "journal": batch})
    assert status == 200 and body["acks"]["journal"] == {ONE: 3} and claims.holders(server.state, TWO) == {"beta": None}
    assert send(server, token, sequenced(A, 1, {ONE: 1}))[0] == 200
    later = sequenced(A, 2, {}, "{}\n", 3)["journal"]
    status, body = send(server, token, {"machine": "beta", "journal": later})
    assert status == 200 and body["acks"]["journal"] == {} and replicated(server) == b"{}\n"


def test_old_epoch_poll_cannot_write_after_new_epoch(server, monkeypatch):
    token = joined(server)
    pause, register, record = Pause(), claims.register, channel.record
    folder = server.state / "fleet" / "replica" / "beta"

    def paused(state, machine, sha, report):
        if report.epoch == B and folder.exists():
            folder.rename(folder.with_name("beta.aside"))      # stands for the set-aside of a new epoch (plan F12)
        return register(state, machine, sha, report)

    def held(state, loaded, row, results):     # after the admission lock and before the ingest
        if row.version == "a" and not pause.reached.is_set():
            pause()
        return record(state, loaded, row, results)

    monkeypatch.setattr(claims, "register", paused)
    monkeypatch.setattr(channel, "record", held)
    first, found_a = in_thread(server, token, {**sequenced(A, 1, {ONE: 1}, '{"a":1}\n'), "version": "a"})
    assert pause.reached.wait(10)
    second, found_b = in_thread(server, token, {**sequenced(B, 1, {TWO: 1}, '{"b":1}\n'), "version": "b"})
    second.join(0.5)
    assert second.is_alive() and store.machines(server.state)["beta"].version == "a"     # B has not begun
    pause.go.set()
    first.join(10)
    second.join(10)
    assert found_a[0][1]["acks"]["journal"] == {ONE: 8} and found_b[0][1]["acks"]["journal"] == {ONE: 8}
    assert replicated(server) == b'{"b":1}\n'
    status, body = send(server, token, sequenced(A, 2, {ONE: 1}, '{"a":2}\n', 8))
    assert status == 200 and body["acks"]["journal"] == {} and replicated(server) == b'{"b":1}\n'
    assert claims.holders(server.state, TWO) == {"beta": 1} and claims.holders(server.state, ONE) == {}


def test_new_epoch_moves_the_replica_aside(server):
    token = joined(server)
    assert send(server, token, sequenced(A, 1, {ONE: 1}, '{"a":1}\n'))[0] == 200
    assert replicated(server) == b'{"a":1}\n'
    status, body = send(server, token, sequenced(B, 1, {TWO: 1}, '{"b":1}\n'))
    assert status == 200 and body["acks"]["journal"] == {ONE: 8}
    assert replicated(server) == b'{"b":1}\n'          # the fresh replica starts at 0
    moved = list((server.state / "fleet" / "replica-aside").iterdir())
    assert len(moved) == 1 and moved[0].name.startswith("beta-") and moved[0].name.endswith("-new-epoch")
    assert (moved[0] / "journal" / "owner" / "app" / "1.jsonl").read_bytes() == b'{"a":1}\n'
    assert send(server, token, sequenced(B, 2, {ONE: 1}, '{"c":1}\n', 8))[0] == 200
    assert replicated(server) == b'{"b":1}\n{"c":1}\n'   # the new replica continues as ordinary


def test_new_epoch_move_is_redone_after_a_failure(server, monkeypatch):
    """The move belongs to accepting the epoch: a failure leaves the record at the old epoch, so the next poll redoes it."""
    token = joined(server)
    assert send(server, token, sequenced(A, 1, {ONE: 1}, '{"a":1}\n'))[0] == 200
    assert replicated(server) == b'{"a":1}\n'
    calls, real = [], replica.set_aside

    def failing(state, machine, reason):
        calls.append((machine, reason))
        raise OSError("the disk is full")

    monkeypatch.setattr(replica, "set_aside", failing)
    status, _ = send(server, token, sequenced(B, 1, {TWO: 1}, '{"b":1}\n'))
    assert status == 500 and calls == [("beta", "new-epoch")]
    assert claims.current_epoch(server.state, "beta") == A        # nothing was saved: the record still names the old epoch
    assert replicated(server) == b'{"a":1}\n'                     # the old replica is in place and nothing was ingested
    monkeypatch.setattr(replica, "set_aside", real)
    status, body = send(server, token, sequenced(B, 2, {TWO: 1}, '{"b":1}\n'))
    assert status == 200 and body["acks"]["journal"] == {ONE: 8}
    assert replicated(server) == b'{"b":1}\n'                     # the retried poll moved the old replica aside, fresh at 0
    moved = list((server.state / "fleet" / "replica-aside").iterdir())
    assert len(moved) == 1 and (moved[0] / "journal" / "owner" / "app" / "1.jsonl").read_bytes() == b'{"a":1}\n'


def test_revoked_during_pause(server, monkeypatch):
    old = joined(server, token="old")
    pause, register = Pause(), claims.register

    def paused(*args):
        pause()
        return register(*args)

    monkeypatch.setattr(claims, "register", paused)
    thread, found = in_thread(server, old, sequenced(A, 1, {ONE: 1}, "{}\n"))
    assert pause.reached.wait(10)
    rejoin(server, "new")
    pause.go.set()
    thread.join(10)
    assert found == [(401, {"error": "refused"})]
    assert claims.holders(server.state, ONE) == {} and replicated(server) == b""


def test_machines_route_shows_local(server):
    token = joined(server)
    entry = {"runtime": "system", "state": "ready", "open": False, "reason": "paused by the owner always", "reopens": None,
             "paused_until": "always", "at": "2026-01-01T00:00:00+00:00"}
    hub(server, "/api/hub/poll", {"machine": "beta", "capabilities": {"local": {"box": entry}}}, token)
    by = {r["name"]: r for r in owner(server, "/api/machines")[1]}
    assert by["beta"]["local"] == {"box": entry}
