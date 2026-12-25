"""The runner (H7): the poll thread against a fake hub speaking C5, the commands, the keys and the cut-off rule (C9)."""
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Held, Machine
from tests.product.core_driver import CoreDriver
from vataga.dispatch.adapters import remote
from vataga.engine import daemon as daemon_, holds, problems, refs
from vataga.engine.fleet import begun, clock, keys, runner as runner_
from vataga.engine.fleet.ports import Hold
from vataga.engine.journal import Journal

REPOSITORY = "owner/app"
TOKEN = "secret-token-value"
BASE = ('skills.adapter = "none"\n' f'repositories."{REPOSITORY}".tracker = "github:owner/app"\n'
        f'repositories."{REPOSITORY}".machines = ["alpha", "beta"]\n')      # what the hub sends; the engine switch of a repository is the runner's own


class FakeHub:
    """`ThreadingHTTPServer` answering C5 polls: `commands` are given out once, `status` other than 200 is answered as it is."""

    def __init__(self):
        self.polls, self.commands, self.status, self.keys, self.term = [], [], 200, {"": BASE}, [3, "alpha"]
        self.times = []
        self.delay = 0.05
        self.delay_all = False
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                hub.polls.append((dict(self.headers), body))
                hub.times.append(time.monotonic())
                if hub.status != 200:
                    self.send_response(hub.status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                commands, hub.commands = hub.commands, []
                if hub.delay_all or (not commands and body.get("wait")):
                    time.sleep(hub.delay)
                found = {"term": hub.term, "hub_url": hub.url, "hub_commit": "c0", "commands": commands, "keys": hub.keys,
                         "keys_sha": keys.sha(hub.keys), "tokens": [], "acks": {"journal": {}, "readings": None}, "ledger": {}}
                data = json.dumps(found).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def hub():
    found = FakeHub()
    yield found
    found.close()


class World:
    def __init__(self, root, hub, fleet_text=BASE):
        self.machine = Machine(root)
        self.hub, self.logs, self.started = hub, [], []
        self.machine.engine_file.write_text(f'[machine]\nname = "beta"\n[hub]\nurl = "{hub.url}"\npoll_wait = 1\nretry_wait = 1\n'
                                            '[queue]\nparallel = 1\n'
                                            f'[repositories."{REPOSITORY}"]\ncore = "pull"\nengine = "new"\n')
        (root / "fleet.toml").write_text(fleet_text)
        (root / "hub-token").write_text(TOKEN + "\n")
        self.pool = Held()
        self.machine.agent.home = lambda handle: root / "runs" / handle      # the core marks a run's folder; this fake keeps none

    def daemon(self):
        """The runner's core, its front door's fleet the runner: a `tick` is one turn of it. Its hub is not reached for leases."""
        found = CoreDriver(self.machine.machine, state=self.machine.state, connect=self.machine.connect, step=self.machine.step, pool=self.pool,
                           clock=lambda: self.machine.time, now=lambda: self.machine.clock_now, log=self.logs.append, turns=1,
                           checkout=SimpleNamespace(head=lambda: None), remote=no_leases)
        self.started.append(found)
        return found

    def stop(self):
        for found in self.started:
            found.fleet.stop()
            found.close()


def no_leases(what, body):
    raise remote.Unreachable("these cases are about the runner's polls, not its leases")


@pytest.fixture
def world(tmp_path, monkeypatch, hub):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = World(tmp_path, hub)
    yield found
    found.stop()


def until(daemon, check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        daemon.tick()
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("not reached in time")


def add_task(world, daemon, number=1):
    """A task the runner's daemon knows, for what the hub's commands and the poll say about one."""
    world.machine.tracker.add(number)
    reference = f"{REPOSITORY}#{number}"
    daemon.add(refs.parse(daemon.loaded_of(REPOSITORY), reference), "added")
    return reference


class Clock:
    def __init__(self, at=1000.0):
        self.at = at

    def __call__(self):
        return self.at


@pytest.fixture
def ticking(monkeypatch):
    found = Clock()
    monkeypatch.setattr(clock, "elapsed", found)
    return found


def test_runner_discovers_and_notifies_nothing(world):
    daemon = world.daemon()
    fleet = daemon.fleet
    assert isinstance(fleet, runner_.Runner)
    assert not fleet.discovers(REPOSITORY) and not fleet.notifies()
    assert fleet.here(f"{REPOSITORY}#1") and fleet.root_of(f"{REPOSITORY}#1") is None
    assert fleet.place(daemon, f"{REPOSITORY}#1", False, 1) == Hold("a runner takes only the tasks of a pulled repository")


def test_heartbeat_capabilities(world, hub):
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    until(daemon, lambda: hub.polls)
    headers, body = hub.polls[0]
    assert headers["Authorization"] == f"Machine {TOKEN}"
    assert body["machine"] == "beta" and body["sent_at"] and body["wait"] is False
    assert (body["slots_free"], body["slots_total"]) == (1, 1)
    assert not {"leases", "begun", "commits_ahead"} & set(body)
    assert body["capabilities"]["repositories"] == [REPOSITORY] and "claude" in body["capabilities"]["agents"]
    assert {"version", "commit", "api_url", "listen_url", "running", "results"} <= set(body)


def test_cut_off_from_clock_after_sleep(world, ticking):
    daemon = world.daemon()
    fleet = daemon.fleet
    assert fleet.cut_off(daemon.loaded)      # no poll yet: cut off
    fleet.sent = ticking.at
    assert not fleet.cut_off(daemon.loaded)
    ticking.at += daemon.value("lease.ttl")
    assert not fleet.cut_off(daemon.loaded)
    ticking.at += 1                                                             # one sleep, far past the ttl, at once
    assert fleet.cut_off(daemon.loaded)


def test_wall_clock_jump_changes_nothing(world, ticking, monkeypatch):
    daemon = world.daemon()
    daemon.fleet.sent = ticking.at
    monkeypatch.setattr(time, "time", lambda: 10 ** 10)
    world.machine.time += 10 ** 7
    assert not daemon.fleet.cut_off(daemon.loaded)


def test_keys_written_on_new_sha_and_daemon_reloads(world, hub):
    daemon = world.daemon()
    assert daemon.value("queue.mode") == "always"
    hub.keys = {"": BASE + 'queue.mode = "pause"\n'}
    daemon.fleet.start(daemon)
    until(daemon, lambda: daemon.value("queue.mode") == "pause")
    assert (world.machine.root / "fleet.toml").read_text() == hub.keys[""]


def test_repository_key_file_removed_when_not_sent(world, hub):
    daemon = world.daemon()
    fleet = daemon.fleet
    sent = {"": BASE, REPOSITORY: f'repositories."{REPOSITORY}".merge_without_owner = true\n'}
    file = world.machine.root / "fleet" / f"{REPOSITORY}.toml"
    fleet.answers.put(("answer", {"keys": sent, "keys_sha": keys.sha(sent)}))
    daemon.tick()
    assert file.read_text() == sent[REPOSITORY]
    fleet.answers.put(("answer", {"keys": {"": BASE}, "keys_sha": keys.sha({"": BASE})}))
    daemon.tick()
    assert not file.exists()


def command(kind, **args):
    return {"id": f"id-{kind}-{len(args)}-{args.get('reference', '')}", "machine": "beta", "kind": kind, "args": args, "at": ""}


def test_unknown_command_result(world):
    daemon = world.daemon()
    daemon.fleet.answers.put(("answer", {"commands": [command("frobnicate")]}))
    daemon.tick()
    assert daemon.fleet.results == [{"id": "id-frobnicate-0-", "outcome": "unknown command", "detail": {}}]


def test_poll_failure_waits_retry_wait(world, hub, monkeypatch):
    hub.status = 500
    daemon = world.daemon()
    fleet = daemon.fleet
    waits = []

    class Recorder(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            time.sleep(0.01)
            return False
    fleet.stopping = Recorder()
    fleet.start(daemon)
    end = time.monotonic() + 5
    while len(waits) < 2 and time.monotonic() < end:
        time.sleep(0.01)
    fleet.stopping.set()
    assert waits[:2] == [daemon.value("hub.retry_wait")] * 2
    assert any("the hub's answer failed" in text for text in world.logs)


def test_revoked_writes_notice_once(world, hub):
    hub.status = 401
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    notices = Journal(REPOSITORY, 0, world.machine.state)
    until(daemon, lambda: notices.read())
    for _ in range(3):
        daemon.tick()
    asked = [e for e in notices.read() if e.get("asked")]
    assert len(asked) == 1 and asked[0]["asked"] == "this hub refused the machine" and asked[0]["reason"] == hub.url
    assert asked[0]["options"] == {} and asked[0]["head"] is None and asked[0]["source"] == "daemon"
    count = len(hub.polls)
    time.sleep(0.2)
    assert len(hub.polls) == count      # the poll stopped
    assert daemon.fleet.cut_off(daemon.loaded)


def test_handlers_run_in_tick_before_dispatch(world, monkeypatch):
    """A command of the hub is carried out in the turn that takes it, before that turn starts a step."""
    daemon = world.daemon()
    order = []
    monkeypatch.setitem(runner_.HANDLERS, "wake", lambda found, args: order.append("handler") or ("ok", {}))
    real = daemon.core.dispatch
    monkeypatch.setattr(daemon.core, "dispatch", lambda now: order.append("dispatch") or real(now))
    daemon.fleet.answers.put(("answer", {"commands": [command("wake", reference="x#1")]}))
    daemon.tick()
    assert order[:2] == ["handler", "dispatch"]


def test_token_never_logged(world, hub):
    daemon = world.daemon()
    fleet = daemon.fleet
    assert TOKEN not in fleet.clean(RuntimeError(f"refused {TOKEN} at the hub"))
    hub.status = 500
    fleet.start(daemon)
    until(daemon, lambda: any("failed" in text for text in world.logs))
    hub.status = 401
    until(daemon, lambda: fleet.revoked)
    until(daemon, lambda: Journal(REPOSITORY, 0, world.machine.state).read())
    assert not any(TOKEN in text for text in world.logs)
    assert TOKEN not in json.dumps(Journal(REPOSITORY, 0, world.machine.state).read())


def test_poll_answer_does_not_clear_cutoff_before_tick(world, ticking):
    daemon = world.daemon()
    fleet = daemon.fleet
    fleet.publish(daemon)
    answer = fleet.exchange()
    assert fleet.cut_off(daemon.loaded)
    fleet.answers.put(("answer", answer))
    daemon.tick()
    assert not fleet.cut_off(daemon.loaded)


def test_delayed_poll_answer_uses_send_time(world, ticking, monkeypatch):
    daemon = world.daemon()
    fleet = daemon.fleet
    fleet.publish(daemon)
    real = runner_.urllib.request.urlopen

    def delayed(*args, **kwargs):
        response = real(*args, **kwargs)
        ticking.at += daemon.value("lease.ttl") + 1
        return response

    monkeypatch.setattr(runner_.urllib.request, "urlopen", delayed)
    fleet.answers.put(("answer", fleet.exchange()))
    daemon.tick()
    assert fleet.cut_off(daemon.loaded)


def test_long_poll_outlasts_runner_wait_settings(world, hub):
    daemon = world.daemon()
    daemon.fleet.publish(daemon)
    hub.delay = 2.2
    answer, _ = daemon.fleet.exchange()
    assert answer["term"] == [3, "alpha"]


def test_a_long_hub_wait_does_not_cut_the_runner_off(world, hub, ticking, monkeypatch):
    daemon = world.daemon()
    fleet = daemon.fleet
    original = fleet.loaded.value
    monkeypatch.setattr(fleet.loaded, "value", lambda path: {"hub.request_timeout": 1, "lease.ttl": 10}.get(path, original(path)))
    hub.delay = 30  # The hub's independent poll wait exceeds both timeout and lease TTL.
    fleet.start(daemon)
    until(daemon, lambda: fleet.sent is not None, seconds=3)
    assert not fleet.cut_off(daemon.loaded)
    first = fleet.sent
    ticking.at += 6
    until(daemon, lambda: fleet.sent != first, seconds=3)
    assert not fleet.cut_off(daemon.loaded)
    assert hub.times[1] - hub.times[0] >= 0.5


def test_heartbeat_reports_local_checks(world, hub):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from vataga.engine import providers

    with world.machine.engine_file.open("a") as file:
        file.write('\n[providers.p2]\nkind = "local"\nurl = "http://localhost:1234"\n')
    providers.record_check(world.machine.state, "p2", "http://localhost:1234",
                           SimpleNamespace(up=True, reason="ok"), datetime(2026, 1, 1, tzinfo=timezone.utc))
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    until(daemon, lambda: hub.polls)
    assert hub.polls[0][1]["capabilities"]["local"]["p2"] == {"up": True, "at": "2026-01-01T00:00:00+00:00"}


def test_silent_poll_times_out_and_retries(world, hub, monkeypatch):
    daemon = world.daemon()
    fleet = daemon.fleet
    original = fleet.loaded.value
    monkeypatch.setattr(fleet.loaded, "value", lambda path: 1 if path == "hub.request_timeout" else original(path))
    hub.delay = 4
    hub.delay_all = True
    fleet.start(daemon)
    end = time.monotonic() + 3.5
    while len(hub.polls) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert len(hub.polls) >= 2
    assert hub.times[1] - hub.times[0] >= 2
    hub.delay = 0
    until(daemon, lambda: fleet.sent is not None)


def test_exchange_sends_journal_and_persists_ack(world, hub, monkeypatch):
    daemon = world.daemon()
    journal = Journal(REPOSITORY, 0, world.machine.state)
    journal.append({'asked': 'help'})
    fleet = daemon.fleet
    fleet.publish(daemon)
    real = runner_.urllib.request.urlopen

    def reply(*args, **kwargs):
        response = real(*args, **kwargs)
        body = json.loads(response.read())
        body['acks']['journal'] = {f'{REPOSITORY}#0': journal.path.stat().st_size}
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(body).encode()
        return Response()

    monkeypatch.setattr(runner_.urllib.request, 'urlopen', reply)
    fleet.exchange()
    assert hub.polls[-1][1]['journal'][0]['name'] == '0'
    assert json.loads((world.machine.state / 'fleet/offsets.json').read_text()) == {f'{REPOSITORY}#0': journal.path.stat().st_size}
    fleet.exchange()
    assert hub.polls[-1][1]['journal'] == []


def test_poll_reports_complete_offsets_for_local_begun_journals(world, hub):
    daemon = world.daemon()
    open_data = '{"workflow":"task"}\n{"step":"worker","text":"привет"}\n'.encode()
    path = Journal(REPOSITORY, 1, world.machine.state).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(open_data + b'{"partial":"\xd0')
    terminal = Journal(REPOSITORY, 2, world.machine.state)
    for entry in ({"step": "merge", "result": "ok"}, {"ended": "done"}, {"step": "cleanup", "result": "ok"}):
        terminal.append(entry)
    Journal(REPOSITORY, 0, world.machine.state).append({"step": "worker"})
    Journal(REPOSITORY, "invalid", world.machine.state).append({"step": "worker"})
    daemon.fleet.publish(daemon)
    daemon.fleet.exchange()
    assert hub.polls[-1][1]["begun_offsets"] == {f"{REPOSITORY}#1": len(open_data)}


def test_runner_offsets_are_the_local_begun_ones(world):
    daemon = world.daemon()
    journal = Journal(REPOSITORY, 1, world.machine.state)
    journal.append({"step": "worker"})
    expected = {f"{REPOSITORY}#1": journal.path.stat().st_size}
    assert begun.local_begun(daemon, world.machine.state) == daemon.fleet.begun_offsets(daemon) == expected


def test_poll_sequence_persists_across_restart_and_failed_send(world, hub):
    daemon = world.daemon()
    daemon.fleet.publish(daemon)
    hub.status = 500
    with pytest.raises(Exception):
        daemon.fleet.exchange()
    hub.status = 200
    daemon.fleet.exchange()
    restarted = world.daemon()
    restarted.fleet.publish(restarted)
    restarted.fleet.exchange()
    assert [body["poll_seq"] for _, body in hub.polls] == [1, 2, 3]


def test_a_journal_with_a_torn_utf8_tail_is_reported(world, hub):
    daemon = world.daemon()
    reference = add_task(world, daemon)
    path = Journal(REPOSITORY, 1, world.machine.state).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"step":"worker"}\n{"text":"\xd0')
    daemon.fleet.publish(daemon)
    daemon.fleet.exchange()
    assert hub.polls[-1][1]["begun_offsets"] == {reference: 18}


def test_poll_reports_new_round_after_terminal_cleanup(world, hub):
    daemon = world.daemon()
    journal = Journal(REPOSITORY, 1, world.machine.state)
    for entry in ({"step": "merge", "result": "ok"}, {"ended": "done"},
                  {"step": "cleanup", "result": "ok"}, {"started": "worker"}):
        journal.append(entry)
    daemon.fleet.publish(daemon)
    daemon.fleet.exchange()
    assert hub.polls[-1][1]["begun_offsets"] == {f"{REPOSITORY}#1": journal.path.stat().st_size}


def test_poll_syncs_state_directories_before_sending(world, hub, monkeypatch):
    import os
    import stat

    daemon = world.daemon()
    daemon.fleet.publish(daemon)
    synced = set()
    real_fsync = os.fsync
    real_urlopen = runner_.urllib.request.urlopen

    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            synced.add(os.readlink(f"/proc/self/fd/{fd}"))
        return real_fsync(fd)

    def send(*args, **kwargs):
        assert str(world.machine.state) in synced
        assert str(world.machine.state / "fleet") in synced
        return real_urlopen(*args, **kwargs)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(runner_.urllib.request, "urlopen", send)
    daemon.fleet.exchange()
    assert hub.polls[-1][1]["poll_seq"] == 1


def test_poll_does_not_send_when_directory_sync_fails(world, hub, monkeypatch):
    import os
    import stat

    daemon = world.daemon()
    daemon.fleet.publish(daemon)
    real_fsync = os.fsync

    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory sync failed")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    with pytest.raises(OSError, match="directory sync failed"):
        daemon.fleet.exchange()
    assert not hub.polls


def saved_runner(world):
    return json.loads((world.machine.state / "fleet" / "runner.json").read_text())


def test_fresh_state_saves_an_epoch_before_the_first_poll(world, hub):
    daemon = world.daemon()
    assert re.fullmatch(r"[0-9a-f]{32}", daemon.fleet.epoch)
    assert saved_runner(world)["runner_epoch"] == daemon.fleet.epoch
    assert not hub.polls


@pytest.mark.parametrize("corrupt", [None, "", 7, ["a" * 32], "a" * 31, "a" * 33, "A" * 32, "g" * 32, "a" * 32 + "\n"])
def test_corrupt_epoch_is_replaced_and_the_rest_kept(world, corrupt):
    folder = world.machine.state / "fleet"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "runner.json").write_text(json.dumps({"runner_epoch": corrupt, "poll_seq": 5, "term": [3, "alpha"], "keys_sha": "abc"}))
    fleet = world.daemon().fleet
    assert re.fullmatch(r"[0-9a-f]{32}", fleet.epoch) and fleet.epoch != corrupt
    assert saved_runner(world) == {"runner_epoch": fleet.epoch, "poll_seq": 5,
                                   "term": [3, "alpha"], "keys_sha": "abc"}


def test_new_epoch_drops_the_stale_replica_state(world):
    folder = world.machine.state / "fleet"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "runner.json").write_text(json.dumps({"runner_epoch": "g" * 32}))   # invalid: replaced by a new epoch
    (folder / "offsets.json").write_text(json.dumps({f"{REPOSITORY}#1": 16}))
    (folder / "replica-cursor.json").write_text(json.dumps(f"{REPOSITORY}#1"))
    fleet = world.daemon().fleet
    assert re.fullmatch(r"[0-9a-f]{32}", fleet.epoch) and fleet.epoch != "g" * 32
    assert not (folder / "offsets.json").exists() and not (folder / "replica-cursor.json").exists()


def test_kept_epoch_keeps_the_replica_state(world):
    folder = world.machine.state / "fleet"
    folder.mkdir(parents=True, exist_ok=True)
    epoch = "c" * 32
    (folder / "runner.json").write_text(json.dumps({"runner_epoch": epoch}))
    (folder / "offsets.json").write_text(json.dumps({f"{REPOSITORY}#1": 16}))
    (folder / "replica-cursor.json").write_text(json.dumps(f"{REPOSITORY}#1"))
    fleet = world.daemon().fleet
    assert fleet.epoch == epoch
    assert json.loads((folder / "offsets.json").read_text()) == {f"{REPOSITORY}#1": 16}
    assert json.loads((folder / "replica-cursor.json").read_text()) == f"{REPOSITORY}#1"


def test_poll_body_carries_the_epoch(world, hub):
    daemon = world.daemon()
    daemon.fleet.publish(daemon)
    daemon.fleet.exchange()
    assert hub.polls[-1][1]["runner_epoch"] == daemon.fleet.epoch


def results_file(world):
    return json.loads((world.machine.state / "fleet" / "results.json").read_text())


def deliver(daemon, *commands):
    daemon.fleet.answers.put(("answer", {"commands": list(commands)}))
    daemon.tick()


@pytest.fixture
def handled(monkeypatch):
    """The `wake` handler, counting its calls; each call answers with its own number."""
    calls = []
    monkeypatch.setitem(runner_.HANDLERS, "wake", lambda daemon, args: calls.append(args) or ("ok", {"call": len(calls)}))
    return calls


WOKEN = {"id": "id-wake-0-", "outcome": "ok", "detail": {"call": 1}}


def test_a_result_survives_a_restart_before_the_answer(world, hub, handled):
    daemon = world.daemon()
    deliver(daemon, command("wake"))
    assert results_file(world) == [WOKEN]
    again = world.daemon()
    deliver(again, command("wake"))             # the hub has no result yet: it delivers the command again
    assert len(handled) == 1 and again.fleet.results == [WOKEN]
    again.fleet.publish(again)
    again.fleet.exchange()
    assert hub.polls[-1][1]["results"] == [WOKEN]
    assert results_file(world) == [] and again.fleet.results == []


def test_an_acknowledged_id_delivered_again_is_not_run(world, hub, handled):
    daemon = world.daemon()
    deliver(daemon, command("wake"))
    daemon.fleet.publish(daemon)
    daemon.fleet.exchange()
    assert saved_runner(world)["done_ids"] == [WOKEN["id"]]
    again = world.daemon()
    deliver(again, command("wake"))
    assert len(handled) == 1 and again.fleet.results == [WOKEN] and results_file(world) == [WOKEN]
    again.fleet.publish(again)
    again.fleet.exchange()
    assert hub.polls[-1][1]["results"] == [WOKEN]
    assert saved_runner(world)["done_ids"] == [WOKEN["id"]]


def test_a_failed_poll_keeps_the_result(world, hub, handled):
    daemon = world.daemon()
    deliver(daemon, command("wake"))
    daemon.fleet.publish(daemon)
    hub.status = 500
    with pytest.raises(runner_.urllib.error.HTTPError):
        daemon.fleet.exchange()
    assert results_file(world) == [WOKEN] and daemon.fleet.results == [WOKEN]
    assert saved_runner(world).get("done_ids", []) == []


def test_a_result_that_cannot_be_stored_is_not_sent(world, handled, monkeypatch):
    daemon = world.daemon()

    def full(*args):
        raise OSError("no space left")

    monkeypatch.setattr(runner_.store, "write", full)
    with pytest.raises(OSError):
        daemon.fleet.run_command(daemon, "id-wake-0-", "wake", {})
    assert daemon.fleet.results == []


def test_only_the_last_result_keep_ids_are_remembered(world, hub, handled, monkeypatch):
    daemon = world.daemon()
    fleet = daemon.fleet
    original = fleet.loaded.value
    monkeypatch.setattr(fleet.loaded, "value", lambda path: 2 if path == "hub.result_keep" else original(path))
    fleet.publish(daemon)
    for number in (1, 2, 3):
        fleet.run_command(daemon, f"id-{number}", "wake", {})
        fleet.exchange()
    assert saved_runner(world)["done_ids"] == ["id-2", "id-3"]
    assert set(saved_runner(world)["done_results"]) == {"id-2", "id-3"}


# C14: the capabilities of a managed provider

MANAGED_TOML = ('\n[providers.box]\nkind = "local"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "{path}"\nwindow = 4096\nretry_after = 300\n')


def managed_world(world, monkeypatch, tmp_path, present=True, extra=""):
    from vataga.engine import runtimes

    model = tmp_path / "q.gguf"
    if present:
        model.write_text("")

    class Fake:
        name, can, needs, refuses = "system", frozenset({"window", "slots", "port", "idle_unload", "unload", "pause"}), (), ()

        def check(self, loaded, provider, state):
            found = runtimes.read(state, provider)
            if not model.is_file():
                return runtimes.RuntimeState("failed", None, f"model file not found: {model}", "2026-01-01T00:00:00+00:00")
            return runtimes.RuntimeState(found["state"], found["url"], None, "2026-01-01T00:00:00+00:00")

        def unload(self, loaded, provider, state):
            return None

    monkeypatch.setitem(runtimes.RUNTIMES, "system", Fake())
    with world.machine.engine_file.open("a") as file:
        file.write(MANAGED_TOML.format(path=model) + extra)
    return runtimes


def local_reported(world, hub):
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    until(daemon, lambda: hub.polls)
    return hub.polls[0][1]["capabilities"]["local"]


def test_capabilities_local_managed(world, hub, monkeypatch, tmp_path):
    managed_world(world, monkeypatch, tmp_path)
    box = local_reported(world, hub)["box"]
    assert box["runtime"] == "system" and box["state"] == "stopped" and box["open"] is True
    assert box["reason"] is None and box["reopens"] is None and box["paused_until"] is None and box["at"]
    assert set(box) == {"runtime", "state", "open", "reason", "reopens", "paused_until", "at"}


def test_capabilities_local_managed_paused_and_in_retry_after(world, hub, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    runtimes = managed_world(world, monkeypatch, tmp_path, extra='paused_until = "always"\n')
    runtimes.update(world.machine.state, "box", lambda found: {**found, "attempt": {"at": datetime.now(timezone.utc).isoformat(), "result": "failed", "reason": "oom", "seconds": 1.0}})
    box = local_reported(world, hub)["box"]
    assert box["open"] is False and box["paused_until"] == "always" and "paused" in box["reason"]


def test_capabilities_paused_reports_checked_state(world, hub, monkeypatch, tmp_path):
    managed_world(world, monkeypatch, tmp_path, present=False, extra='paused_until = "always"\n')
    box = local_reported(world, hub)["box"]
    assert box["state"] == "failed"
    assert box["open"] is False and "paused" in box["reason"]


def test_capabilities_local_managed_retry_after(world, hub, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    runtimes = managed_world(world, monkeypatch, tmp_path)
    runtimes.update(world.machine.state, "box", lambda found: {**found, "attempt": {"at": datetime.now(timezone.utc).isoformat(), "result": "failed", "reason": "oom", "seconds": 1.0}})
    box = local_reported(world, hub)["box"]
    assert box["open"] is False and box["reason"] == "start failed: oom" and box["reopens"] and box["paused_until"] is None


def test_capabilities_missing_model_file_not_open(world, hub, monkeypatch, tmp_path):
    managed_world(world, monkeypatch, tmp_path, present=False)
    box = local_reported(world, hub)["box"]
    assert box["open"] is False and box["state"] == "failed" and "model file not found" in box["reason"]


def test_capabilities_ignore_the_slot_count(world, hub, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    runtimes = managed_world(world, monkeypatch, tmp_path)
    runtimes.update(world.machine.state, "box", lambda found: {**found, "starting": {"h": {"since": datetime.now(timezone.utc).isoformat()}}})
    assert local_reported(world, hub)["box"]["open"] is True


def test_capabilities_local_external_unchanged(world, hub):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from vataga.engine import providers

    with world.machine.engine_file.open("a") as file:
        file.write('\n[providers.p2]\nkind = "local"\nurl = "http://localhost:1234"\n')
    providers.record_check(world.machine.state, "p2", "http://localhost:1234",
                           SimpleNamespace(up=True, reason="ok"), datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert local_reported(world, hub) == {"p2": {"up": True, "at": "2026-01-01T00:00:00+00:00"}}


# the problems a runner reports with its poll (ADR 0024)

def held_task(world, number=1, ends=()):
    """The journal of a task of this machine that waits for claude, whose login is refused."""
    holds.hold(world.machine.state, world.daemon().loaded, "claude:sonnet", {"kind": "auth", "detail": "401"}, "h1", datetime.now(timezone.utc))
    journal = Journal(REPOSITORY, number, world.machine.state)
    journal.append({"waiting": "work", "waiting_for": "pool", "held_models": ["claude:sonnet"], "reason": "held", "source": "engine"})
    for entry in ends:
        journal.append(entry)


def reported_by(daemon):
    daemon.watch_holds()
    daemon.fleet.publish(daemon)
    return daemon.fleet.snapshot["problems"]


def test_the_poll_reports_the_open_problems_of_the_runner(world, hub):
    daemon = world.daemon()
    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    problems.wait(world.machine.state, "service:github", "service", "github", "502", f"{REPOSITORY}#1", since, 600)
    problems.wait(world.machine.state, "service:gone", "service", "gone", "502", f"{REPOSITORY}#2", since, 600)
    problems.answered(world.machine.state, "service:gone", since)

    daemon.fleet.publish(daemon)

    assert daemon.fleet.snapshot["problems"] == [{"key": "service:github", "kind": "service", "name": "github", "reason": "502",
                                                  "since": since.isoformat(), "waiting": [f"{REPOSITORY}#1"], "repair": None}]


def test_a_pulled_task_that_waits_for_a_held_provider_is_reported(world):
    held_task(world)

    [found] = reported_by(world.daemon())

    assert (found["key"], found["waiting"]) == ("service:claude", [f"{REPOSITORY}#1"])
    assert found["reason"].startswith("the login is refused")


def test_a_pulled_task_that_ended_waits_for_no_provider(world):
    held_task(world, ends=[{"ended": "stopped", "source": "engine"}, {"step": "cleanup", "result": "ok", "source": "engine"}])

    assert reported_by(world.daemon()) == []


def test_a_runner_that_was_a_hub_forgets_what_runners_reported_to_it(world):
    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    problems.cases.reported(problems.File(world.machine.state), {"gamma": [problems.cases.Problem(
        "service:github", "service", "github", "502", since, waiting=(f"{REPOSITORY}#1",))]}, lambda problem: 600, since)
    daemon = world.daemon()

    daemon.show_problems()

    assert problems.open_problems(world.machine.state) == []
