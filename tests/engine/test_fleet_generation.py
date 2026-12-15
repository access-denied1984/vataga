"""W7: a new lease generation fences the previous one at the writer.

A move takes effect for writes when the writer records the new generation (T2): the hub's move sends the fence first, and
the first request of the new generation fences too. A request of the old generation admitted before that record holds the
overlapping writes of the new generation until a verifier proves its outcome (T7, T10); a relayed request passes the hub,
which refuses an old generation as soon as it moved the lease (C12). A fence that cannot be delivered does not stop the
grant: the new generation's first write carries it.
"""
import hashlib
import json
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine import run
from vataga.engine.fleet import admission, runner as runner_mod, store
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
def _isolate():
    """The grant hook and the generation source are process-wide; this test must neither leak into the next nor run
    with what an earlier test left behind."""
    saved = list(admission.on_grant)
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


def test_the_fence_survives_a_writer_restart_between_the_steps(machine):
    """The same move with the writer restarted between the steps: the ledger lives on disk, so the outcome is kept."""
    found = machine.daemon()
    hub = found.fleet
    hub.start(found)
    admission.grant_if_clear(machine.state, REF, "beta", TERM)
    assert isinstance(ledger.admit(machine.state, op("beta-open", "comment", ("issue:1",), GEN1), REF), ledger.Granted)
    # The writer restarts: a fresh LocalWriter reads the same ledger from disk.
    writer = gate.LocalWriter(machine.state)
    store.drop_lease(machine.state, REF, "beta")
    admission.grant_if_clear(machine.state, REF, "gamma", TERM)
    assert isinstance(writer.admit(op("beta-late", "comment", ("issue:1",), GEN1), REF), ledger.Refused)
    assert fenced(machine) == [(REF, GEN1), (REF, GEN2)]


def test_a_grant_while_the_writer_is_offline_still_grants_and_the_first_write_fences(machine, monkeypatch):
    """A fence that cannot be delivered (the writer unreachable) does not stop the grant; the new generation's first
    write carries it (C11 rule 2)."""
    found = machine.daemon()
    hub = found.fleet
    tried = []

    class Unreachable:
        def fence(self, repository, reference, generation):
            tried.append((repository, reference, generation))
            raise OSError("the writer is unreachable")

    monkeypatch.setattr(run, "writer_for", lambda loaded, repository, state: Unreachable())
    hub.start(found)
    lease = admission.grant_if_clear(machine.state, REF, "beta", TERM)
    # The grant went through although the fence could not be delivered.
    assert not isinstance(lease, Hold) and store.leases(machine.state)[REF].machine == "beta"
    assert tried == [(REPOSITORY, REF, GEN1)]
    # Nothing was fenced at the ledger yet; beta's first write of the new generation carries the fence.
    assert fenced(machine) == []
    assert isinstance(ledger.admit(machine.state, op("beta-open", "comment", ("issue:1",), GEN1), REF), ledger.Granted)
    assert fenced(machine) == [(REF, GEN1)]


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