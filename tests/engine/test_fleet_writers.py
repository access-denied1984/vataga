"""One writer per repository (T1, C12): `vataga/engine/fleet/writers.py`, `remote_writer.py`, the hub's write routes."""
import hashlib
import json
import multiprocessing
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from tests.engine.conftest import problems
from tests.engine.test_fleet_runner import TOKEN as RUNNER_TOKEN, World as RunnerWorld
from tests.ports import free_port
from vataga import shipped
from vataga.engine import api, run, settings, trackers
from vataga.engine import agents as agents_
from vataga.engine.adapters import git as git_
from vataga.engine.fleet import channel, hub as hub_, remote_writer, routes, runner as runner_, store, writers
from vataga.engine.writes import context, gate, ledger, scopes

APP = "owner/app"
REF = "owner/app#1"
TOKEN = "tok-beta"
LEASE_TERM = (1, "alpha")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(channel, "SEEN", {})
    yield
    context.set_generation_source(None)


def load(folder, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "engine.toml").write_text(text)
    return settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)


def repository(extra="", name=APP):
    return f'[repositories."{name}"]\nengine = "new"\ntracker = "github:owner/app"\n{extra}'


def hub_text(folder, extra="", port=0):
    return (f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{folder / "api.token"}"\n[hub]\nport = {port}\npoll_wait = 1\n'
            + repository(extra))


def runner_text(folder, url):
    return (f'[machine]\nname = "beta"\n[hub]\nurl = "{url}"\ntoken_file = "{folder / "hub-token"}"\nrequest_timeout = 60\n'
            + f'[repositories."{APP}"]\nengine = "new"\n')       # the rest of a repository is the hub's: `fleet.toml`


def load_runner(folder, url):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fleet.toml").write_text(f'repositories."{APP}".tracker = "github:owner/app"\n')
    return load(folder, runner_text(folder, url))


class World:
    """A hub with its real runner listener, and the settings and state of the runner `beta`."""

    def __init__(self, root, extra=f'writer = "alpha"\n'):
        self.hub_folder, self.folder = root / "hub", root / "runner"
        self.state, self.runner_state = root / "hub-state", root / "runner-state"
        self.hub_loaded = load(self.hub_folder, hub_text(self.hub_folder, extra, 1))
        self.server = api.Server(SimpleNamespace(state=self.state), self.hub_loaded, ports=(0, 0))
        class EphemeralPort(int):
            def __bool__(self):
                return True

        value = self.hub_loaded.value
        self.hub_loaded.value = lambda key: EphemeralPort(0) if key == "hub.port" else value(key)
        try:
            self.server.start()
        finally:
            self.hub_loaded.value = value
        store.save_machine(self.state, store.Machine("beta", hashlib.sha256(TOKEN.encode()).hexdigest(), store.now_text(), None))
        self.url = f"http://127.0.0.1:{self.server.hub_port}"
        self.loaded = load_runner(self.folder, self.url)
        (self.folder / "hub-token").write_text(TOKEN + "\n")
        self.logs = []

    def lease(self, reference=REF, machine="beta"):
        lease = store.grant(self.state, reference, machine, LEASE_TERM)
        return store.generation(lease)

    def writer(self, loaded=None):
        link = remote_writer.Link(loaded or self.loaded, self.runner_state, log=self.logs.append)
        return remote_writer.HubWriter(link)


def test_world_starts_even_if_a_previously_selected_port_is_taken(tmp_path, monkeypatch):
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        monkeypatch.setattr(__import__(__name__, fromlist=["free_port"]), "free_port", lambda: occupied.getsockname()[1])
        world = World(tmp_path)
        try:
            assert world.server.hub_port != occupied.getsockname()[1]
            assert world.writer().admit(op(context.NO_GENERATION), None) == ledger.Granted("1" * 32)
        finally:
            world.server.stop()


@pytest.fixture
def world(tmp_path):
    found = World(tmp_path)
    yield found
    found.server.stop()


def op(generation, id="1" * 32, repository=APP, scopes_=("issue:1",), digest="d" * 64):
    return scopes.Op(id, repository, "tracker", "comment", scopes_, tuple(generation), digest, {"number": 1, "marker": "m"})


# who the writer is

@pytest.mark.parametrize("extra, expected", [
    ('writer = "gamma"\nmachines = ["beta"]\n', "gamma"),       # the setting
    ('machines = ["beta"]\n', "beta"),                          # the only allowed machine
    ('machines = ["beta", "gamma"]\n', "alpha"),                # several: the hub
    ('machines = []\n', "alpha"),                               # none
    ("", "alpha"),                                              # unset: the hub machine only
])
def test_the_writer_is_resolved_by_the_rule(tmp_path, extra, expected):
    loaded = load(tmp_path, hub_text(tmp_path, extra))
    assert writers.table(tmp_path) == {}
    assert writers.writer_of(tmp_path, loaded, APP, "alpha") == expected
    assert writers.table(tmp_path) == {APP: expected}
    assert json.loads((tmp_path / "fleet" / "writers.json").read_text()) == {APP: expected}


def test_a_changed_setting_does_not_move_the_writer(tmp_path):
    first = load(tmp_path, hub_text(tmp_path, 'writer = "beta"\n'))
    assert writers.writer_of(tmp_path, first, APP, "alpha") == "beta"
    second = load(tmp_path, hub_text(tmp_path, 'writer = "gamma"\n'))
    assert writers.writer_of(tmp_path, second, APP, "alpha") == "beta"
    assert writers.writer_of(tmp_path, second, APP, "delta") == "beta"


def test_an_unreadable_file_of_writers_is_not_resolved_anew(tmp_path):
    (tmp_path / "fleet").mkdir()
    (tmp_path / "fleet" / "writers.json").write_text("{")
    with pytest.raises(ValueError):
        writers.writer_of(tmp_path, load(tmp_path, hub_text(tmp_path)), APP, "alpha")


@pytest.mark.parametrize("value", ['""', '"Not A Name"', "1"])
def test_the_setting_is_a_machine_name(tmp_path, value):
    with pytest.raises(settings.SettingsError):
        load(tmp_path, hub_text(tmp_path, f"writer = {value}\n"))


def test_the_setting_is_unset_as_shipped(tmp_path):
    assert load(tmp_path, hub_text(tmp_path)).value(f"repositories.{APP}.writer") is None


# the transport

def test_a_runner_op_is_granted_by_the_hubs_ledger(world):
    generation = world.lease()
    writer = world.writer()
    assert writer.admit(op(generation), REF) == ledger.Granted("1" * 32)
    assert [found.op.id for found in ledger.open_ops(world.state, APP)] == ["1" * 32]
    assert ledger.open_ops(world.runner_state, APP) == []
    writer.settle(APP, "1" * 32, "done", {"number": 7})
    assert ledger.open_ops(world.state, APP) == []
    assert writer.admit(op(generation), REF) == ledger.Done("1" * 32, {"number": 7})


def test_held_and_refused_answers_of_the_ledger_reach_the_runner(world):
    generation = world.lease()
    writer = world.writer()
    writer.admit(op(generation), REF)
    held = writer.admit(op(generation, id="2" * 32), REF)
    assert isinstance(held, ledger.Held) and held.blocking == ("1" * 32,)
    refused = writer.admit(op(generation, digest="e" * 64), REF)
    assert refused == ledger.Refused("operation id reused with other content")


def test_a_superseded_generation_is_refused(world):
    old = world.lease()
    store.drop_lease(world.state, REF)
    new = world.lease()
    assert new != old
    writer = world.writer()
    assert writer.admit(op(old), REF) == ledger.Refused("superseded")
    assert ledger.open_ops(world.state, APP) == []
    assert writer.admit(op(new), REF) == ledger.Granted("1" * 32)


@pytest.mark.parametrize("case", ["no lease", "another machine", "another repository", "taskless with a generation"])
def test_an_op_the_caller_has_no_lease_for_is_refused(world, case):
    reference, generation, given = REF, (1, "alpha", 1), {}
    if case == "another machine":
        generation = world.lease(machine="gamma")
    if case == "another repository":
        generation = world.lease()
        given = {"repository": "owner/other"}
        world.server.loaded.names = lambda table: [APP, "owner/other"]      # the hub serves both
    if case == "taskless with a generation":
        reference = None
    assert world.writer().admit(op(generation, **given), reference) == ledger.Refused("superseded")
    assert ledger.open_ops(world.state, given.get("repository", APP)) == []


def test_a_hub_slower_than_a_few_seconds_still_refuses(world, monkeypatch):
    """A hub busy for a few seconds (a loaded machine) still answers the writer: the runner's request timeout of these tests is not
    what they check, and at 2 s it turned a slow answer into `writer unreachable`."""
    real = routes.holds

    def slow(*args, **kw):
        time.sleep(3)
        return real(*args, **kw)

    monkeypatch.setattr(routes, "holds", slow)
    assert world.writer().admit(op((1, "alpha", 1)), REF) == ledger.Refused("superseded")


def test_a_taskless_op_is_admitted(world):
    assert world.writer().admit(op(context.NO_GENERATION), None) == ledger.Granted("1" * 32)


def test_a_repository_the_hub_does_not_know_is_refused(world):
    answer = world.writer().admit(op(context.NO_GENERATION, repository="owner/unknown"), None)
    assert answer == ledger.Refused("unknown repository")
    assert writers.table(world.state) == {}


def test_another_writer_is_pending_and_nothing_is_admitted(tmp_path):
    world = World(tmp_path, extra='writer = "beta"\n')
    try:
        answer = world.writer().admit(op(world.lease()), REF)
        assert isinstance(answer, ledger.Held) and answer.blocking == ()
        assert ledger.open_ops(world.state, APP) == []
    finally:
        world.server.stop()


@pytest.mark.parametrize("body", [
    {}, {"op": None, "reference": None}, {"op": {"id": "x"}, "reference": None},
    {"op": {**vars(op((0, "", 0))), "generation": ["0", "", 0]}, "reference": None},
    {"op": {**vars(op((0, "", 0))), "scopes": "repo"}, "reference": None},
    {"op": vars(op((0, "", 0))), "reference": 5},
])
def test_a_malformed_write_is_a_bad_request(world, body):
    headers = {"authorization": f"Machine {TOKEN}"}
    status, _, _ = api.route("hub", "POST", "/api/hub/write", {}, headers, json.dumps(body).encode())
    assert status == 400
    assert ledger.open_ops(world.state, APP) == []


def test_a_malformed_outcome_is_a_bad_request(world):
    headers = {"authorization": f"Machine {TOKEN}"}
    body = {"repository": APP, "id": "1" * 32, "outcome": "maybe", "result": None}
    status, _, _ = api.route("hub", "POST", "/api/hub/write-outcome", {}, headers, json.dumps(body).encode())
    assert status == 400


@pytest.mark.parametrize("path", ["/api/hub/write", "/api/hub/write-outcome"])
def test_the_write_routes_need_a_machine_token(world, path):
    assert api.route("hub", "POST", path, {}, {}, b"{}")[0] == 401
    assert api.route("local", "POST", path, {}, {}, b"{}")[0] == 404


# the hub does not answer

def assert_unreachable(answer):
    assert isinstance(answer, ledger.Held) and answer.blocking == ()
    assert answer.reason.startswith("writer unreachable: ")
    assert TOKEN not in answer.reason


def test_an_unreachable_hub_holds_with_the_reason(world):
    world.server.stop()
    writer = world.writer()
    answer = writer.admit(op((1, "alpha", 1)), REF)
    assert_unreachable(answer)
    assert "refused" in answer.reason.lower()
    writer.settle(APP, "1" * 32, "done", {"secret": "value"})      # the write was made: nothing is raised
    assert world.logs and "value" not in world.logs[-1]


def test_a_refused_token_holds(world):
    (world.folder / "hub-token").write_text("tok-other\n")
    answer = world.writer().admit(op((1, "alpha", 1)), REF)
    assert_unreachable(answer)
    assert "401" in answer.reason


def test_a_missing_token_holds(world):
    (world.folder / "hub-token").unlink()
    assert_unreachable(world.writer().admit(op((1, "alpha", 1)), REF))


@pytest.mark.parametrize("answered", [
    b"not json", b"[]", b"{}", b'{"result": "maybe"}', b'{"result": "held"}', b'{"result": "done"}',
    b'{"result": "held", "reason": "r", "blocking": "x"}', b'{"result": "refused", "reason": 1}',
])
def test_an_unparsable_answer_holds(world, answered):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", str(len(answered)))
            self.end_headers()
            self.wfile.write(answered)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        loaded = load_runner(world.folder, f"http://127.0.0.1:{server.server_address[1]}")
        assert_unreachable(world.writer(loaded).admit(op((1, "alpha", 1)), REF))
    finally:
        server.shutdown()
        server.server_close()


def test_a_lost_answer_to_a_granted_admit_holds_the_next_call(world, monkeypatch):
    generation = world.lease()
    real = routes.HUB_ROUTES[("POST", "/api/hub/write")]

    def lost(*args):
        real(*args)
        raise OSError("the answer is lost")

    monkeypatch.setitem(routes.HUB_ROUTES, ("POST", "/api/hub/write"), lost)
    writer = world.writer()
    assert_unreachable(writer.admit(op(generation), REF))
    monkeypatch.setitem(routes.HUB_ROUTES, ("POST", "/api/hub/write"), real)
    again = writer.admit(op(generation), REF)
    assert again == ledger.Held(f"outcome of {'1' * 32} unknown", ("1" * 32,))


# what the engine of a repository is given

class Tracker:
    def __init__(self):
        self.said = []

    def comment(self, number, text):
        self.said.append((number, text))

    def last_event(self, number):
        return None


def connected(monkeypatch, loaded, tracker):
    monkeypatch.setattr(trackers, "connect", lambda *args: (tracker, SimpleNamespace()))
    monkeypatch.setattr(git_, "connect", lambda *args: SimpleNamespace(repo="."))
    monkeypatch.setattr(agents_, "connect", lambda loaded, state=None, repository=None: SimpleNamespace())
    return run.connect(loaded, APP)


def writer_used(engine):
    return engine.tracker._gate.writer


@pytest.fixture
def state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    return tmp_path / "xdg" / "vataga"


@pytest.mark.parametrize("port, extra, kind", [
    (0, 'writer = "beta"\n', gate.LocalWriter),         # Solo: the setting is not looked at
    (8765, "", gate.LocalWriter),                       # a hub that is the writer
])
def test_connect_picks_the_local_writer(monkeypatch, tmp_path, state_home, port, extra, kind):
    engine = connected(monkeypatch, load(tmp_path, hub_text(tmp_path, extra, port)), Tracker())
    assert type(writer_used(engine)) is kind
    assert writers.table(state_home) == ({APP: "alpha"} if port else {})


def test_a_hub_that_is_not_the_writer_holds_its_own_writes(monkeypatch, tmp_path, state_home):
    tracker = Tracker()
    engine = connected(monkeypatch, load(tmp_path, hub_text(tmp_path, 'writer = "beta"\n', 8765)), tracker)
    with pytest.raises(gate.WriteHeld, match="beta"):
        engine.tracker.comment(1, "text")
    assert tracker.said == []
    assert ledger.open_ops(state_home, APP) == []


def save_lease(state, row):
    (state / "fleet").mkdir(parents=True, exist_ok=True)
    (state / "fleet" / runner_.STATE_FILE).write_text(json.dumps({"leases": {REF: row}}))


def test_a_runners_engine_writes_through_the_hub_at_its_leases_generation(world, monkeypatch, state_home, capsys):
    lease = store.grant(world.state, REF, "beta", LEASE_TERM)
    save_lease(state_home, {"id": lease.id, "seq": lease.seq, "term": list(lease.term)})
    tracker = Tracker()
    engine = connected(monkeypatch, world.loaded, tracker)
    assert isinstance(writer_used(engine), remote_writer.HubWriter)
    with context.using(REF, context.generation_of(REF), "node::0"):
        engine.tracker.comment(1, "argument-value-never-logged")
    assert [number for number, _ in tracker.said] == [1]
    assert ledger.open_ops(world.state, APP) == []
    lines = next((world.state / "writes").glob("*.jsonl")).read_text()
    assert '"outcome": "done"' in lines and "argument-value-never-logged" not in lines
    out = capsys.readouterr()
    assert "argument-value-never-logged" not in out.out + out.err


def test_a_reference_without_a_lease_row_has_no_generation(world, monkeypatch, state_home):
    connected(monkeypatch, world.loaded, Tracker())
    assert context.generation_of(REF) == context.NO_GENERATION


# the poll carries the writers, the runner keeps them

def test_the_poll_answer_carries_the_writers(world):
    writers.writer_of(world.state, world.hub_loaded, APP, "alpha")
    headers = {"authorization": f"Machine {TOKEN}"}
    status, _, content = api.route("hub", "POST", "/api/hub/poll", {}, headers, json.dumps({"machine": "beta"}).encode())
    assert status == 200 and json.loads(content)["writers"] == {APP: "alpha"}


def test_the_runner_saves_the_writers(tmp_path):
    loaded = load_runner(tmp_path, "http://127.0.0.1:1")

    def made():
        return runner_.Runner(loaded, tmp_path / "state", tmp_path / "machine.toml")

    def saved():
        return json.loads((tmp_path / "state" / "fleet" / "runner.json").read_text())

    found = made()
    found.apply(None, {"writers": {APP: "alpha"}})
    assert saved()["writers"] == {APP: "alpha"}
    assert made().writers == {APP: "alpha"}
    found.apply(None, {})                               # a hub without the key: the saved ones stay
    found.apply(None, {"writers": {APP: 3}})            # a malformed table: not taken
    assert saved()["writers"] == {APP: "alpha"}
    found.apply(None, {"writers": {}})
    assert "writers" not in saved() and made().writers == {}


# another machine is the writer: the hub relays to it

class Away:
    """The hub (`writer = "beta"`) and the real daemon of `beta`, polling and ticking in a thread."""

    def __init__(self, root):
        self.hub = World(root, extra='writer = "beta"\n')
        store.save_machine(self.hub.state, store.Machine("beta", hashlib.sha256(RUNNER_TOKEN.encode()).hexdigest(),
                                                         store.now_text(), None))
        (root / "writer").mkdir()
        self.runner = RunnerWorld(root / "writer", SimpleNamespace(url=self.hub.url))
        self.daemon = self.runner.daemon()
        self.state = self.daemon.fleet.state
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.serve)

    def serve(self):
        while not self.stopped.is_set():
            self.daemon.tick()
            time.sleep(0.02)

    def start(self):
        self.daemon.fleet.start(self.daemon)
        self.thread.start()
        eventually(lambda: "beta" in channel.SEEN)

    def stop(self):
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join()
        self.runner.stop()
        self.hub.server.stop()

    def relay(self):
        return run.writer_for(self.hub.hub_loaded, APP, self.hub.state)


def eventually(check, seconds=10):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "not reached in time"
        time.sleep(0.02)


def sent(value):
    """`value` as the channel brings it: parsed JSON."""
    return json.loads(json.dumps(value))


@pytest.fixture
def away(tmp_path):
    found = Away(tmp_path)
    yield found
    found.stop()


def grants(state):
    return [line for path in (state / "writes").glob("*.jsonl") for line in path.read_text().splitlines() if '"grant"' in line]


def online(state, name="beta"):
    assert channel.heartbeat(state, name, store.machines(state)[name].token_sha256, {}, api.datetime.now().astimezone())


def test_an_op_of_the_hubs_own_task_is_granted_by_the_writers_ledger(away):
    away.start()
    writer = away.relay()
    assert isinstance(writer, hub_.RelayWriter)
    generation = away.hub.lease(machine="alpha")
    assert writer.admit(op(generation), REF) == ledger.Granted("1" * 32)
    assert [found.op.id for found in ledger.open_ops(away.state, APP)] == ["1" * 32]
    assert ledger.open_ops(away.hub.state, APP) == []
    held = writer.admit(op(generation), REF)                    # a new command of the same op: C11 rule 5
    assert held == ledger.Held(f"outcome of {'1' * 32} unknown", ("1" * 32,))
    assert len(grants(away.state)) == 1
    writer.settle(APP, "1" * 32, "done", {"number": 7})
    assert ledger.open_ops(away.state, APP) == []
    assert writer.admit(op(generation), REF) == ledger.Done("1" * 32, {"number": 7})
    assert writer.admit(op(generation, digest="e" * 64), REF) == ledger.Refused("operation id reused with other content")


def test_a_fence_is_recorded_by_the_writer(away):
    away.start()
    writer = away.relay()
    writer.fence(APP, REF, (2, "alpha", 5))
    assert writer.admit(op((1, "alpha", 1)), REF) == ledger.Refused("superseded by (2, 'alpha', 5)")


def test_another_runners_write_goes_through_the_hub_to_the_writer(away):
    away.start()
    store.save_machine(away.hub.state, store.Machine("gamma", hashlib.sha256(b"tok-gamma").hexdigest(), store.now_text(), None))
    generation = away.hub.lease(machine="gamma")

    def post(path, body):
        status, _, content = api.route("hub", "POST", path, {}, {"authorization": "Machine tok-gamma"}, json.dumps(body).encode())
        return status, json.loads(content)

    write = {"op": vars(op(generation)), "reference": REF}
    assert post("/api/hub/write", write) == (200, {"result": "granted"})
    assert [found.op.id for found in ledger.open_ops(away.state, APP)] == ["1" * 32]
    assert ledger.open_ops(away.hub.state, APP) == []
    status, found = post("/api/hub/write", write)
    assert (status, found["result"], found["blocking"]) == (200, "held", ["1" * 32])
    assert post("/api/hub/write-outcome", {"repository": APP, "id": "1" * 32, "outcome": "done", "result": 3}) == (200, {"ok": True})
    assert ledger.open_ops(away.state, APP) == []
    assert post("/api/hub/write", write) == (200, {"result": "done", "value": 3})


def test_an_offline_writer_holds_and_is_sent_no_admit(away):
    answer = away.relay().admit(op((1, "alpha", 1)), REF)
    assert isinstance(answer, ledger.Held) and answer.blocking == ()
    assert answer.reason.startswith("writer beta has not answered")
    assert store.pending(away.hub.state, "beta") == []


def test_an_outcome_and_a_fence_wait_for_an_offline_writer(away):
    writer = away.relay()
    writer.settle(APP, "1" * 32, "failed", None)
    writer.fence(APP, REF, (1, "alpha", 2))
    assert [command.kind for command in store.pending(away.hub.state, "beta")] == ["settle", "fence"]


def test_an_admit_without_a_result_in_time_is_withdrawn(away, monkeypatch):
    online(away.hub.state)                                      # online, but it takes nothing
    real = away.hub.hub_loaded.value
    monkeypatch.setattr(away.hub.hub_loaded, "value", lambda key: 0 if key == "hub.relay_wait" else real(key))
    writer = away.relay()
    assert writer.admit(op((1, "alpha", 1)), REF) == hub_.Unanswered("writer beta has not answered", ())
    assert store.pending(away.hub.state, "beta") == []
    writer.settle(APP, "1" * 32, "failed", None)                # an outcome stays queued
    assert [command.kind for command in store.pending(away.hub.state, "beta")] == ["settle"]


def slow_admit(monkeypatch):
    """The writer admits at once; `taken` is set when it has, and it reports only when `answer_now` is set."""
    answer_now, taken, real = threading.Event(), threading.Event(), runner_.HANDLERS["admit"]

    def admit(daemon, args):
        found = real(daemon, args)
        taken.set()
        answer_now.wait(10)
        return found

    monkeypatch.setitem(runner_.HANDLERS, "admit", admit)
    return answer_now, taken


def hub_waits_until(away, monkeypatch, taken):
    """The hub stops waiting for the writer once the writer has taken the admit, not when a clock runs out."""
    def await_result(state, id, seconds):
        assert taken.wait(30), "the writer never took the admit"

    monkeypatch.setattr(channel, "await_result", await_result)
    return away.relay()


def withdrawn(state):
    return store.read(store.folder(state), "withdrawn.json", [])


def test_a_grant_answered_after_the_hub_gave_up_is_settled_failed(away, monkeypatch):
    answer_now, taken = slow_admit(monkeypatch)
    away.start()
    writer = hub_waits_until(away, monkeypatch, taken)
    assert writer.admit(op((1, "alpha", 1)), REF) == hub_.Unanswered("writer beta has not answered", ())
    assert [found.op.id for found in ledger.open_ops(away.state, APP)] == ["1" * 32]     # taken before the timeout
    answer_now.set()
    eventually(lambda: ledger.open_ops(away.state, APP) == [])
    assert withdrawn(away.hub.state) == []
    assert ledger.admit(away.state, op((1, "alpha", 1)), REF) == ledger.Granted("1" * 32)    # nothing was sent: again


def test_a_late_answer_that_granted_nothing_settles_nothing(away, monkeypatch):
    ledger.admit(away.state, op((1, "alpha", 1)), REF)          # an earlier call: possibly sent, so it stays open
    answer_now, taken = slow_admit(monkeypatch)
    away.start()
    writer = hub_waits_until(away, monkeypatch, taken)
    assert isinstance(writer.admit(op((1, "alpha", 1)), REF), hub_.Unanswered)
    answer_now.set()
    eventually(lambda: withdrawn(away.hub.state) == [])
    assert store.pending(away.hub.state, "beta") == []
    assert [found.op.id for found in ledger.open_ops(away.state, APP)] == ["1" * 32]


def late_grant(state, loaded, port="tracker"):
    """An admit the writer took, withdrawn, then reported `granted`: the commands the hub queues for it."""
    given = {**sent(vars(op((1, "alpha", 1)))), "port": port}
    command = store.enqueue(state, "beta", "admit", {"op": given, "reference": REF})
    assert store.withdraw(state, command.id, 10) is None
    row = store.machines(state)["beta"]
    report = [{"id": command.id, "outcome": "ok", "detail": {"status": 200, "body": {"result": "granted"}}}]
    channel.record(state, loaded, row, report)
    channel.record(state, loaded, row, report)                  # delivered again
    return command, [(found.kind, found.args) for found in store.pending(state, "beta")]


def test_a_late_grant_is_settled_once(world):
    _, queued = late_grant(world.state, world.hub_loaded)
    assert queued == [("settle", {"repository": APP, "id": "1" * 32, "outcome": "failed", "result": None})]


def test_a_late_grant_of_a_legacy_write_stays_open(world):
    assert late_grant(world.state, world.hub_loaded, port="run")[1] == []


def test_the_result_route_takes_a_late_grant(world):
    store.save_machine(world.state, store.Machine("beta", hashlib.sha256(TOKEN.encode()).hexdigest(), store.now_text(), None))
    command = store.enqueue(world.state, "beta", "admit", {"op": sent(vars(op((1, "alpha", 1)))), "reference": REF})
    store.withdraw(world.state, command.id, 10)
    body = {"id": command.id, "outcome": "ok", "detail": {"status": 200, "body": {"result": "granted"}}}
    headers = {"authorization": f"Machine {TOKEN}"}
    assert api.route("hub", "POST", "/api/hub/result", {}, headers, json.dumps(body).encode())[0] == 200
    assert [found.kind for found in store.pending(world.state, "beta")] == ["settle"]


def test_a_result_that_lands_as_the_wait_ends_is_the_answer(away, monkeypatch):
    online(away.hub.state)

    def just_late(state, id, seconds):
        row = store.machines(state)["beta"]
        channel.record(state, away.hub.hub_loaded, row,
                       [{"id": id, "outcome": "ok", "detail": {"status": 200, "body": {"result": "granted"}}}])

    monkeypatch.setattr(channel, "await_result", just_late)
    assert away.relay().admit(op((1, "alpha", 1)), REF) == ledger.Granted("1" * 32)
    assert store.pending(away.hub.state, "beta") == []


def test_an_admit_command_delivered_twice_leaves_one_grant_line(tmp_path):
    loaded = load_runner(tmp_path, "http://127.0.0.1:1")
    found = runner_.Runner(loaded, tmp_path / "state", tmp_path / "machine.toml")
    daemon = SimpleNamespace(fleet=found)

    def command(id):
        return {"commands": [{"id": id, "kind": "admit", "args": {"op": sent(vars(op((1, "alpha", 1)))), "reference": REF}}]}

    def granted():
        return {"status": 200, "body": {"result": "granted"}}

    found.apply(daemon, command("c1"))
    found.apply(daemon, command("c1"))                          # before the hub has the result
    assert [row["detail"] for row in found.results] == [granted()]
    found.done, found.results = {"c1": found.results[0]}, []    # acknowledged by the hub
    found.apply(daemon, command("c1"))
    assert [row["detail"] for row in found.results] == [granted()]
    assert len(grants(tmp_path / "state")) == 1
    found.apply(daemon, command("c2"))                          # a new command of the same op
    body = found.results[-1]["detail"]["body"]
    assert (body["result"], body["reason"]) == ("held", f"outcome of {'1' * 32} unknown")
    assert len(grants(tmp_path / "state")) == 1


@pytest.mark.parametrize("kind, args", [
    ("admit", {"op": {"id": "x"}, "reference": None}),
    ("admit", {"op": sent(vars(op((0, "", 0)))), "reference": 5}),
    ("settle", {"repository": APP, "id": "1" * 32, "outcome": "maybe"}),
    ("fence", {"repository": APP, "reference": REF, "generation": [1, "alpha"]}),
])
def test_a_malformed_writer_command_is_refused(tmp_path, kind, args):
    found = runner_.Runner(load_runner(tmp_path, "http://127.0.0.1:1"), tmp_path / "state", tmp_path / "machine.toml")
    found.apply(SimpleNamespace(fleet=found), {"commands": [{"id": "c1", "kind": kind, "args": args}]})
    assert [row["outcome"] for row in found.results] == ["refused"]
    assert not (tmp_path / "state" / "writes").exists()


# the writer changes: its ledger is handed over

def test_a_ledger_is_handed_over_once_nothing_is_open(tmp_path):
    ledger.admit(tmp_path, op((1, "alpha", 1)), REF)
    assert ledger.hand_over(tmp_path, APP, "beta") == "open ops"
    assert ledger.handed_over(tmp_path, APP) is None
    ledger.settle(tmp_path, APP, "1" * 32, "done")
    assert ledger.hand_over(tmp_path, APP, "beta") == "handed"
    assert ledger.hand_over(tmp_path, APP, "beta") == "already"
    refused = ledger.Refused("writer moved to beta")
    assert ledger.admit(tmp_path, op((1, "alpha", 1), id="2" * 32), REF) == refused
    assert ledger.admit(tmp_path, op((1, "alpha", 1)), REF) == refused      # a done one too


def test_a_ledger_taken_back_admits_again(tmp_path):
    ledger.take_over(tmp_path, APP)                                        # no ledger: nothing to write
    assert not (tmp_path / "writes").exists()
    ledger.hand_over(tmp_path, APP, "beta")
    ledger.take_over(tmp_path, APP)
    assert ledger.handed_over(tmp_path, APP) is None
    assert ledger.admit(tmp_path, op((1, "alpha", 1)), REF) == ledger.Granted("1" * 32)


def _race(state, start, found, what):
    start.wait()
    if what == "grant":
        found.put((what, isinstance(ledger.admit(state, op((1, "alpha", 1)), REF), ledger.Granted)))
    else:
        found.put((what, ledger.hand_over(state, APP, "beta") == "handed"))


def test_a_grant_racing_the_hand_over_in_another_process_never_both_succeed(tmp_path):
    fork = multiprocessing.get_context("fork")
    for attempt in range(20):
        state, start, found = tmp_path / str(attempt), fork.Barrier(2), fork.Queue()
        racers = [fork.Process(target=_race, args=(state, start, found, what)) for what in ("grant", "hand")]
        for racer in racers:
            racer.start()
        answers = dict(found.get(timeout=10) for _ in racers)
        for racer in racers:
            racer.join(10)
        assert answers["grant"] != answers["hand"], answers


class Moving:
    """The hub `alpha` whose `writers.json` names `old` while the setting names `new`; `beta` answers when `answer` says."""

    def __init__(self, root, old, new):
        self.folder, self.state = root, root / "state"
        self.logs, self.cache = [], {APP: "engine"}
        self.setting(new)
        writers.writer_of(self.state, load(root / "first", hub_text(root, f'writer = "{old}"\n')), APP, "alpha")
        for name in ("alpha", "beta", "gamma"):
            store.save_machine(self.state, store.Machine(name, name, store.now_text(), None, hub=name == "alpha"))
        self.seen("beta")
        self.seen("gamma")
        self.hub = hub_.Hub(self.loaded, self.state, root / "machine.toml")

    def setting(self, new):
        self.loaded = load(self.folder / f"set-{new}", hub_text(self.folder, f'writer = "{new}"\n'))

    def seen(self, name):
        online(self.state, name)

    def tick(self):
        self.hub.hand_over_writers(SimpleNamespace(loaded=self.loaded, cache=self.cache, log=self.logs.append))

    def commands(self, name="beta"):
        return [(command.kind, command.args) for command in store.pending(self.state, name)]

    def answer(self, result, name="beta", **body):
        """A handoff answer carries the old writer's name and its holds (none unless `holds` says)."""
        command = store.pending(self.state, name)[0]
        if command.kind == "handoff":
            body = {"writer": name, "holds": [], **body}
        store.record_result(self.state, store.Result(command.id, "ok", {"status": 200, "body": {"result": result, **body}},
                                                     store.now_text()), 100)

    def writer(self):
        return writers.table(self.state)[APP]

    def waiting(self):
        return writers.waiting(self.state).get(APP)


def handoff(to):
    return ("handoff", {"repository": APP, "to": to})


def test_the_hubs_ledger_is_handed_to_another_machine(tmp_path):
    moving = Moving(tmp_path, "alpha", "beta")
    lease = store.grant(moving.state, REF, "gamma", LEASE_TERM)
    store.grant(moving.state, "owner/other#1", "gamma", LEASE_TERM)
    moving.tick()
    assert moving.writer() == "beta" and moving.waiting() is None and moving.cache == {}
    assert ledger.handed_over(moving.state, APP) == "beta"
    assert moving.commands() == [handoff("beta"), ("fence", {"repository": APP, "reference": REF,
                                                             "generation": list(store.generation(lease))})]
    moving.tick()
    assert len(moving.commands()) == 2


def test_an_unchanged_writer_is_left_alone(tmp_path):
    moving = Moving(tmp_path, "beta", "beta")
    moving.tick()
    assert moving.commands() == [] and moving.waiting() is None and moving.cache == {APP: "engine"}
    assert not (moving.state / "writes").exists()


def test_the_handoff_is_repeated_while_the_old_writer_has_open_ops(tmp_path):
    moving = Moving(tmp_path, "beta", "gamma")
    moving.tick()
    moving.tick()                                               # one command at a time
    assert moving.commands() == [handoff("gamma")]
    assert moving.waiting() == "handoff waiting: writer beta has not answered"
    moving.answer("open ops")
    moving.tick()
    assert moving.writer() == "beta" and moving.waiting() == "handoff waiting: writer beta has open operations"
    moving.tick()
    assert moving.commands() == [handoff("gamma")]
    assert moving.waiting() == "handoff waiting: writer beta has open operations"      # asking again keeps the answer
    moving.answer("handed")
    moving.tick()
    assert moving.writer() == "gamma" and moving.waiting() is None
    assert moving.commands("gamma") == [handoff("gamma")]        # it is told the ledger is its own


def test_the_handoff_waits_while_the_old_writer_is_offline(tmp_path, monkeypatch):
    moving = Moving(tmp_path, "beta", "alpha")
    monkeypatch.setattr(channel, "online", lambda machine, loaded: False)
    moving.tick()
    assert moving.commands() == [] and moving.writer() == "beta"
    assert moving.waiting() == "handoff waiting: writer beta is offline"
    monkeypatch.undo()
    moving.seen("beta")
    moving.tick()
    assert moving.commands() == [handoff("alpha")]


@pytest.mark.parametrize("old, new, gone", [("alpha", "delta", "delta"), ("delta", "alpha", "delta")])
def test_nothing_is_handed_over_with_a_machine_that_has_not_joined(tmp_path, old, new, gone):
    moving = Moving(tmp_path, old, new)
    moving.tick()
    assert moving.writer() == old and moving.waiting() == f"handoff waiting: {gone} is not a joined machine"
    assert ledger.handed_over(moving.state, APP) is None


@pytest.mark.parametrize("result", ["handed", "already"])
def test_a_crash_before_the_table_changes_is_completed_at_the_next_tick(tmp_path, monkeypatch, result):
    moving = Moving(tmp_path, "beta", "alpha")
    store.grant(moving.state, REF, "gamma", LEASE_TERM)
    moving.tick()
    moving.answer(result)
    real = writers.move
    monkeypatch.setattr(writers, "move", lambda *args: (_ for _ in ()).throw(OSError("crash")))
    moving.tick()
    assert moving.writer() == "beta" and "crash" in moving.logs[-1]
    monkeypatch.setattr(writers, "move", real)
    moving.tick()
    assert moving.writer() == "alpha" and moving.waiting() is None
    assert ledger.admit(moving.state, op((0, "", 0)), REF) == ledger.Refused("superseded by (1, 'alpha', 1)")


def test_a_setting_changed_back_before_the_hand_over_cancels_it(tmp_path):
    moving = Moving(tmp_path, "beta", "gamma")
    moving.tick()
    moving.answer("open ops")
    moving.tick()
    moving.setting("beta")
    moving.tick()
    assert moving.commands() == [] and moving.waiting() is None and moving.writer() == "beta"


def test_a_handoff_under_way_is_finished_before_the_setting_moves_it_again(tmp_path):
    moving = Moving(tmp_path, "beta", "gamma")
    moving.tick()
    moving.setting("beta")                                      # beta may have handed over already
    moving.tick()
    moving.answer("handed")
    moving.tick()
    assert moving.writer() == "gamma"
    moving.tick()
    assert moving.commands("gamma") == [handoff("gamma"), handoff("beta")]


def test_the_api_shows_why_a_handoff_waits(tmp_path, monkeypatch):
    moving = Moving(tmp_path, "beta", "alpha")
    loaded = load(tmp_path / "served", hub_text(tmp_path, 'writer = "alpha"\n', free_port()))
    server = SimpleNamespace(daemon=SimpleNamespace(loaded=loaded, state=moving.state))

    def shown():
        status, (row,) = api.get_writes(server, {}, {}, b"")
        assert status == 200 and problems("GET /api/writes", status, [row]) == []
        return row["writer"], row["handoff"]

    assert shown() == ("beta", None)
    monkeypatch.setattr(channel, "online", lambda machine, loaded: False)
    moving.tick()
    assert shown() == ("beta", "handoff waiting: writer beta is offline")


def test_an_old_writer_that_does_not_know_the_command_lets_the_setting_move_again(tmp_path):
    moving = Moving(tmp_path, "beta", "gamma")
    moving.tick()
    command = store.pending(moving.state, "beta")[0]
    store.record_result(moving.state, store.Result(command.id, "unknown command", {}, store.now_text()), 100)
    moving.tick()
    assert moving.waiting() == "handoff waiting: writer beta: unknown command"
    moving.setting("beta")
    moving.tick()
    assert moving.writer() == "beta" and moving.waiting() is None


def test_the_hubs_tick_hands_writers_over(tmp_path, monkeypatch):
    moving = Moving(tmp_path, "alpha", "beta")
    monkeypatch.setattr(hub_.lease_lifecycle, "reconcile", lambda *args: None)
    moving.hub.tick(SimpleNamespace(loaded=moving.loaded, cache={}, log=moving.logs.append))
    assert moving.writer() == "beta"


def test_the_writer_machine_hands_over_and_takes_back(away):
    away.start()
    name = away.daemon.fleet.name
    moving = hub_.Hub(away.hub.hub_loaded, away.hub.state, away.hub.folder / "machine.toml")

    def tick(new):
        loaded = load(away.hub.folder / f"set-{new}", hub_text(away.hub.folder, f'writer = "{new}"\n'))
        moving.hand_over_writers(SimpleNamespace(loaded=loaded, cache={}, log=print))
        return writers.table(away.hub.state)[APP]

    store.save_machine(away.hub.state, store.Machine("alpha", "alpha", store.now_text(), None, hub=True))
    writer = away.relay()
    generation = away.hub.lease(machine="alpha")
    assert writer.admit(op(generation), REF) == ledger.Granted("1" * 32)
    eventually(lambda: tick("alpha") == name and writers.waiting(away.hub.state)[APP].endswith("open operations"))
    writer.settle(APP, "1" * 32, "done", None)
    eventually(lambda: tick("alpha") == "alpha")
    assert writer.admit(op(generation, id="2" * 32), REF) == ledger.Refused("writer moved to alpha")
    eventually(lambda: tick(name) == name)
    eventually(lambda: ledger.handed_over(away.state, APP) is None)
    assert away.relay().admit(op(generation, id="3" * 32), REF) == ledger.Granted("3" * 32)


@pytest.mark.parametrize("args", [{}, {"repository": APP}, {"repository": APP, "to": 3}])
def test_a_malformed_handoff_is_refused(tmp_path, args):
    found = runner_.Runner(load_runner(tmp_path, "http://127.0.0.1:1"), tmp_path / "state", tmp_path / "machine.toml")
    found.apply(SimpleNamespace(fleet=found), {"commands": [{"id": "c1", "kind": "handoff", "args": args}]})
    assert [row["outcome"] for row in found.results] == ["refused"]
    assert not (tmp_path / "state" / "writes").exists()


def test_a_step_begun_before_the_lease_writes_at_the_lease_the_runner_holds_now(world):
    writer = world.writer()
    early = writer.admit(op((0, "", 0)), REF)              # begun on the fallback, the hub has not leased it yet
    assert isinstance(early, ledger.Held)
    lease = store.grant(world.state, REF, "beta", LEASE_TERM)
    store.folder(world.runner_state).mkdir(parents=True, exist_ok=True)
    store.write(store.folder(world.runner_state), runner_.STATE_FILE,
                {"leases": {REF: {"id": lease.id, "seq": lease.seq, "term": list(lease.term)}}})
    assert writer.admit(op((0, "", 0)), REF) == ledger.Granted("1" * 32)


def test_the_poll_answer_names_the_leases_of_the_machine(world):
    lease = store.grant(world.state, REF, "beta", LEASE_TERM)
    store.grant(world.state, "owner/app#2", "gamma", LEASE_TERM)
    row = store.machines(world.state)["beta"]
    found = channel.answer(world.state, world.server.loaded, row, {}, routes.moment(SimpleNamespace(clock=time.time)), None)
    assert found["leases"] == {REF: {"id": lease.id, "seq": lease.seq, "term": [1, "alpha"]}}
