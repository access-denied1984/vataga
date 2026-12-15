"""W7: a new lease generation fences the previous one at the writer.

A move takes effect for writes when the writer records the new generation (T2): the hub's move sends the fence first, and
the first request of the new generation fences too. A request of the old generation admitted before that record holds the
overlapping writes of the new generation until a verifier proves its outcome (T7, T10); a relayed request passes the hub,
which refuses an old generation as soon as it moved the lease (C12). A fence that cannot be delivered does not stop the
grant: the new generation's first write carries it.
"""
import hashlib
import json
import multiprocessing
import threading
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine.fleet import admission, runner as runner_mod, store, writers
from tests.engine.test_fleet_writers import APP, Away, online
from vataga.engine.fleet.ports import Hold
from vataga.engine.writes import context, gate, ledger, scopes

REF = f"{REPOSITORY}#1"
HUB = '[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n'
TERM = (1, "alpha")
GEN1 = (1, "alpha", 1)
GEN2 = (1, "alpha", 2)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Machine(tmp_path, HUB)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """The grant hook and the generation source are process-wide; this test must neither leak into the next nor run
    with what an earlier test left behind."""
    saved = list(admission.on_grant)
    from vataga.engine.fleet import channel
    monkeypatch.setattr(channel, "SEEN", {})
    admission.on_grant[:] = []
    context.set_generation_source(None)
    yield
    admission.on_grant[:] = saved
    context.set_generation_source(None)


def op(id, method, tokens, generation):
    """A write operation of `tokens` scopes in this generation. The id doubles as the digest: the tests never reuse an id
    with other content, so C11 rule 3 stays out of the way."""
    return scopes.Op(id, REPOSITORY, "tracker", method, tokens, generation, id, {})


def fenced(machine):
    """The fence records of the repository's ledger, oldest first: `(reference, generation)`."""
    path = machine.state / "writes" / (hashlib.sha1(REPOSITORY.encode()).hexdigest()[:16] + ".jsonl")
    if not path.exists():
        return []
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [(r["reference"], tuple(r["generation"])) for r in records if r.get("t") == "fence"]


def test_a_new_lease_generation_fences_the_previous_one_at_the_writer(machine):
    """The whole acceptance: lease X to beta (seq 1), beta's op granted and left open, lease regranted to gamma (seq 2).
    Beta's new op of the old generation is refused "superseded"; gamma's overlapping op holds until beta's op is settled
    done; gamma's disjoint op is granted."""
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    # beta holds the lease; the grant fenced generation 1 at the writer.
    assert not isinstance(admission.grant_if_clear(machine.state, REF, "beta", TERM), Hold)
    assert isinstance(ledger.admit(machine.state, op("beta-open", "comment", ("issue:1",), GEN1), REF), ledger.Granted)
    # The lease moves to gamma: the new generation fences the old one at the writer.
    store.drop_lease(machine.state, REF, "beta")
    assert not isinstance(admission.grant_if_clear(machine.state, REF, "gamma", TERM), Hold)
    # Beta's op of the old generation is refused (C12).
    refused = ledger.admit(machine.state, op("beta-late", "comment", ("issue:1",), GEN1), REF)
    assert isinstance(refused, ledger.Refused) and "superseded" in refused.reason
    # Gamma's overlapping op holds while beta's op is open (T10); the disjoint one is granted.
    held = ledger.admit(machine.state, op("gamma-overlap", "comment", ("issue:1",), GEN2), REF)
    assert isinstance(held, ledger.Held) and held.blocking == ("beta-open",)
    assert isinstance(ledger.admit(machine.state, op("gamma-disjoint", "comment", ("issue:2",), GEN2), REF), ledger.Granted)
    # A verifier proves beta's op done (T7); now gamma's overlapping op goes through.
    assert ledger.settle(machine.state, REPOSITORY, "beta-open", "done", {"number": 9}, by="verify")
    assert isinstance(ledger.admit(machine.state, op("gamma-overlap", "comment", ("issue:1",), GEN2), REF), ledger.Granted)
    # The writer fenced generation 1 at beta's grant and generation 2 at gamma's grant.
    assert fenced(machine) == [(REF, GEN1), (REF, GEN2)]


def writer_process(state, connection):
    writer = gate.LocalWriter(state)
    while True:
        command = connection.recv()
        if command[0] == "stop":
            return
        connection.send(getattr(writer, command[0])(*command[1:]))


def test_the_fence_survives_a_writer_restart_between_the_steps(machine):
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    processes = []
    def start_writer():
        process_context = multiprocessing.get_context("spawn")
        parent, child = process_context.Pipe()
        process = process_context.Process(target=writer_process, args=(machine.state, child))
        process.start()
        child.close()
        processes.append((process, parent))
        return parent
    def call(connection, *command):
        connection.send(command)
        assert connection.poll(5)
        return connection.recv()
    try:
        admission.grant_if_clear(machine.state, REF, "beta", TERM)
        first = start_writer()
        assert isinstance(call(first, "admit", op("beta-open", "comment", ("issue:1",), GEN1), REF), ledger.Granted)
        first.send(("stop",))
        processes[0][0].join(5)
        assert processes[0][0].exitcode == 0
        writer = start_writer()
        store.drop_lease(machine.state, REF, "beta")
        admission.grant_if_clear(machine.state, REF, "gamma", TERM)
        refused = call(writer, "admit", op("beta-late", "comment", ("issue:1",), GEN1), REF)
        assert isinstance(refused, ledger.Refused) and "superseded" in refused.reason
        held = call(writer, "admit", op("gamma-overlap", "comment", ("issue:1",), GEN2), REF)
        assert isinstance(held, ledger.Held) and held.blocking == ("beta-open",)
        assert isinstance(call(writer, "admit", op("gamma-disjoint", "comment", ("issue:2",), GEN2), REF), ledger.Granted)
        call(writer, "settle", REPOSITORY, "beta-open", "done", None)
        assert isinstance(call(writer, "admit", op("gamma-overlap", "comment", ("issue:1",), GEN2), REF), ledger.Granted)
        assert fenced(machine) == [(REF, GEN1), (REF, GEN2)]
    finally:
        for process, connection in processes:
            if process.is_alive():
                connection.send(("stop",))
                process.join(5)
            if process.is_alive():
                process.terminate()
                process.join()
            connection.close()
        hub.stop()


def test_a_grant_while_the_writer_is_offline_still_grants_and_the_first_write_fences(tmp_path, monkeypatch):
    from dataclasses import replace
    from vataga.engine import api
    from vataga.engine.fleet import hub as hub_module

    away = Away(tmp_path)
    reference = f"{APP}#1"
    hub = hub_module.Hub(away.hub.hub_loaded, away.hub.state, None)
    daemon = SimpleNamespace(loaded=away.hub.hub_loaded, log=lambda text: None, served=lambda: [])
    try:
        hub.start(daemon)
        admission.grant_if_clear(away.hub.state, reference, "beta", TERM)
        remote = gate.LocalWriter(away.state)
        beta = replace(op("beta-open", "comment", ("issue:1",), GEN1), repository=APP)
        assert isinstance(remote.admit(beta, reference), ledger.Granted)
        store.drop_lease(away.hub.state, reference, "beta")
        real_enqueue = store.enqueue
        def unreachable(state, machine, kind, args):
            if kind == "fence":
                raise OSError("writer unreachable")
            return real_enqueue(state, machine, kind, args)
        with monkeypatch.context() as patch:
            patch.setattr(store, "enqueue", unreachable)
            lease = admission.grant_if_clear(away.hub.state, reference, "gamma", TERM)
        assert not isinstance(lease, Hold) and lease.machine == "gamma"
        store.save_machine(away.hub.state, store.Machine("gamma", hashlib.sha256(b"tok-gamma").hexdigest(),
                                                        store.now_text(), None))
        away.start()
        gamma = replace(op("gamma-overlap", "comment", ("issue:1",), GEN2), repository=APP)
        def post():
            body = json.dumps({"op": vars(gamma), "reference": reference}).encode()
            status, _, content = api.route("hub", "POST", "/api/hub/write", {},
                                           {"authorization": "Machine tok-gamma"}, body)
            assert status == 200
            return json.loads(content)
        answer = post()
        assert answer["result"] == "held" and answer["blocking"] == ["beta-open"]
        late = replace(op("beta-late", "comment", ("issue:2",), GEN1), repository=APP)
        assert isinstance(remote.admit(late, reference), ledger.Refused)
        remote.settle(APP, "beta-open", "done", None)
        assert post() == {"result": "granted"}
    finally:
        hub.stop()
        away.stop()


def test_a_hub_step_started_after_its_lease_moves_cannot_use_the_new_holders_generation(machine):
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    admission.grant_if_clear(machine.state, REF, "alpha", TERM)
    store.drop_lease(machine.state, REF, "alpha")
    admission.grant_if_clear(machine.state, REF, "gamma", TERM)
    stale = op("stale-hub", "comment", ("issue:1",), context.generation_of(REF))
    answer = gate.LocalWriter(machine.state).admit(stale, REF)
    assert isinstance(answer, ledger.Refused) and "superseded" in answer.reason
    hub.stop()


def test_offline_writer_receives_the_grant_fence_and_writes_through_the_hub(tmp_path):
    from dataclasses import replace
    from tests.engine.test_fleet_runner import TOKEN as RUNNER_TOKEN
    from vataga.engine import api
    from vataga.engine.fleet import hub as hub_module

    away = Away(tmp_path)
    reference = f"{APP}#1"
    hub = hub_module.Hub(away.hub.hub_loaded, away.hub.state, None)
    daemon = SimpleNamespace(loaded=away.hub.hub_loaded, log=lambda text: None, served=lambda: [])

    def post(token, operation):
        body = json.dumps({"op": vars(operation), "reference": reference}).encode()
        status, _, content = api.route("hub", "POST", "/api/hub/write", {},
                                       {"authorization": f"Machine {token}"}, body)
        assert status == 200
        return json.loads(content)

    try:
        hub.start(daemon)
        admission.grant_if_clear(away.hub.state, reference, "beta", TERM)
        remote = gate.LocalWriter(away.state)
        beta = replace(op("beta-open", "comment", ("issue:1",), GEN1), repository=APP)
        assert isinstance(remote.admit(beta, reference), ledger.Granted)
        store.drop_lease(away.hub.state, reference, "beta")
        store.save_machine(away.hub.state, store.Machine("gamma", hashlib.sha256(b"tok-gamma").hexdigest(),
                                                        store.now_text(), None))
        lease = admission.grant_if_clear(away.hub.state, reference, "gamma", TERM)
        assert not isinstance(lease, Hold) and lease.machine == "gamma"
        assert [c.kind for c in store.pending(away.hub.state, "beta")] == ["fence", "fence"]
        late = replace(op("beta-late", "comment", ("issue:2",), GEN1), repository=APP)
        assert post(RUNNER_TOKEN, late) == {"result": "refused", "reason": "superseded"}
        away.start()
        gamma = replace(op("gamma-overlap", "comment", ("issue:1",), GEN2), repository=APP)
        answer = post("tok-gamma", gamma)
        assert answer["result"] == "held" and answer["blocking"] == ["beta-open"]
        assert isinstance(remote.admit(late, reference), ledger.Refused)
        remote.settle(APP, "beta-open", "done", None)
        assert post("tok-gamma", gamma) == {"result": "granted"}
    finally:
        hub.stop()
        away.stop()


def test_the_hub_takes_a_reference_generation_from_its_lease_row(machine):
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    # The hub holds no lease yet: the generation source answers "no generation".
    assert context.generation_of(REF) == context.NO_GENERATION
    store.grant(machine.state, REF, "alpha", (3, "beta"))
    assert hub.generation(REF) == (3, "beta", 1)
    # The source reads the held lease row, so a write of this machine carries the generation.
    assert context.generation_of(REF) == (3, "beta", 1)
    assert hub.generation(f"{REPOSITORY}#9") == (0, "", 0)


def test_the_runner_takes_a_reference_generation_from_its_lease_row(machine):
    found = machine.daemon()
    runner = runner_mod.Runner(found.loaded, machine.state / "runner", machine.state / "machine.toml")
    runner.leases[REF] = {"id": "lease", "seq": 4, "term": [2, "beta"]}
    assert runner.generation(REF) == (2, "beta", 4)
    assert runner.generation(f"{REPOSITORY}#2") == context.NO_GENERATION


def test_the_runner_sets_its_generation_source_at_start_and_clears_it_at_stop(machine, monkeypatch):
    found = machine.daemon()
    runner = runner_mod.Runner(found.loaded, machine.state / "runner", machine.state / "machine.toml")
    runner.leases[REF] = {"id": "lease", "seq": 4, "term": [2, "beta"]}
    daemon = SimpleNamespace(loaded=found.loaded, log=lambda text: None, add=lambda ref, why: None)
    monkeypatch.setattr(runner_mod.Runner, "publish", lambda self, daemon: None)
    monkeypatch.setattr(runner_mod.Runner, "poll_loop", lambda self, daemon: None)
    monkeypatch.setattr(runner_mod, "parse", lambda daemon, reference: reference)
    runner.start(daemon)
    assert context.generation_of(REF) == (2, "beta", 4)
    runner.stop()
    assert context.generation_of(REF) == context.NO_GENERATION

def test_stopped_hub_does_not_fence_later_grants(machine):
    found = machine.daemon()
    found.fleet.start(found)
    found.fleet.stop()
    admission.grant_if_clear(machine.state, REF, "beta", TERM)
    assert fenced(machine) == []


def test_remote_fence_is_queued_without_waiting_under_admission(tmp_path, monkeypatch):
    from vataga.engine.fleet import channel
    away = Away(tmp_path)
    try:
        online(away.hub.state)
        writer = away.relay()
        def no_wait(*args):
            raise AssertionError("fence waited for a poll while admission is held")
        monkeypatch.setattr(channel, "await_result", no_wait)
        writer.fence(REPOSITORY, REF, GEN2)
        assert [c.kind for c in store.pending(away.hub.state, "beta")] == ["fence"]
    finally:
        away.stop()


def test_grant_resolves_writer_from_repository_layer(machine, monkeypatch):
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    class Layer:
        def __init__(self, original): self.original = original
        def __getattr__(self, name): return getattr(self.original, name)
        def value(self, key):
            return "beta" if key == f"repositories.{REPOSITORY}.writer" else self.original.value(key)
    monkeypatch.setattr(hub, "_layer", lambda repository: Layer(found.loaded))
    admission.grant_if_clear(machine.state, REF, "gamma", TERM)
    assert writers.table(machine.state)[REPOSITORY] == "beta"


def test_engine_creation_keeps_live_runner_generation_during_lease_save(tmp_path, monkeypatch):
    from tests.engine.test_fleet_writers import load_runner, connected, Tracker
    loaded = load_runner(tmp_path, "http://localhost:12345")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    runner = runner_mod.Runner(loaded, tmp_path / "xdg" / "vataga", tmp_path / "machine.toml")
    runner.lease(REF, {"id": "old", "seq": 1, "term": [1, "alpha"]})
    daemon = SimpleNamespace(loaded=loaded, log=lambda text: None, add=lambda ref, why: None)
    monkeypatch.setattr(runner_mod.Runner, "publish", lambda self, daemon: None)
    monkeypatch.setattr(runner_mod.Runner, "poll_loop", lambda self, daemon: None)
    monkeypatch.setattr(runner_mod, "parse", lambda daemon, reference: reference)
    runner.start(daemon)
    entered, release = threading.Event(), threading.Event()
    save = runner.save
    def paused_save():
        entered.set()
        assert release.wait(5)
        save()
    monkeypatch.setattr(runner, "save", paused_save)
    thread = threading.Thread(target=runner.lease, args=(REF, {"id": "new", "seq": 2, "term": [1, "alpha"]}))
    try:
        connected(monkeypatch, loaded, Tracker())
        thread.start()
        assert entered.wait(5)
        assert context.generation_of(REF) == GEN2
    finally:
        release.set()
        if thread.ident is not None:
            thread.join(5)
        runner.stop()
