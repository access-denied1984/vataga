"""The one admission function that grants a lease: `vataga/engine/fleet/admission.py`."""
import multiprocessing
import threading

import pytest

from tests.engine.test_fleet_channel import (A, ONE, TWO, Pause, folder, in_thread, joined, loaded,  # noqa: F401  (fixtures)
                                             replicated, sequenced, server)
from vataga.engine.fleet import admission, claims, replica, store
from vataga.engine.fleet.ports import Hold

TERM = (1, "alpha")


def claim(state, name="beta", reference=ONE, sha="sha-1"):
    if name not in store.machines(state):
        store.save_machine(state, store.Machine(name, sha, "t0", None))
    claims.register(state, name, sha, claims.Report(A, 1, ((reference, 0),)))


def grant_thread(state, machine="alpha", reference=ONE):
    found = []
    thread = threading.Thread(target=lambda: found.append(admission.grant_if_clear(state, reference, machine, TERM)),
                              daemon=True)
    thread.start()
    return thread, found


def test_clear_reference_is_leased(tmp_path):
    lease = admission.grant_if_clear(tmp_path, ONE, "alpha", TERM)
    assert (lease.machine, lease.term, lease.seq) == ("alpha", TERM, 1)
    assert store.leases(tmp_path) == {ONE: lease}
    assert admission.grant_if_clear(tmp_path, ONE, "alpha", TERM) == lease


def test_claim_blocks_grant(tmp_path):
    claim(tmp_path)
    assert admission.grant_if_clear(tmp_path, ONE, "alpha", TERM) == Hold("claimed by beta")
    assert store.leases(tmp_path) == {}


def test_own_claim_does_not_block(tmp_path):
    claim(tmp_path)
    assert admission.grant_if_clear(tmp_path, ONE, "beta", TERM).machine == "beta"


def test_every_other_holder_is_named(tmp_path):
    claim(tmp_path, "beta")
    claim(tmp_path, "gamma")
    store.save_machine(tmp_path, store.Machine("beta", "sha-2", "t1", None))       # joined again: the old record holds
    claims.register(tmp_path, "beta", "sha-2", claims.Legacy(frozenset()))
    assert admission.grant_if_clear(tmp_path, ONE, "beta", TERM) == Hold("claimed by beta (revoked), gamma")


def test_unrelated_ref_grants(tmp_path):
    claim(tmp_path, reference=TWO)
    assert admission.grant_if_clear(tmp_path, ONE, "alpha", TERM).machine == "alpha"


def test_leased_to_another_machine_holds(tmp_path):
    store.grant(tmp_path, ONE, "gamma", TERM)
    assert admission.grant_if_clear(tmp_path, ONE, "alpha", TERM) == Hold("leased to gamma")


def test_earlier_lease_wins(tmp_path):
    lease = admission.grant_if_clear(tmp_path, ONE, "alpha", TERM)
    claim(tmp_path)
    assert isinstance(admission.grant_if_clear(tmp_path, ONE, "beta", TERM), Hold)
    assert store.leases(tmp_path) == {ONE: lease}


def test_unreadable_claims_grant_nothing(tmp_path):
    (tmp_path / "fleet").mkdir()
    (tmp_path / "fleet" / "claims.json").write_text("{")
    with pytest.raises(claims.ClaimStoreError):
        admission.grant_if_clear(tmp_path, ONE, "alpha", TERM)
    assert store.leases(tmp_path) == {}


def test_grant_waits_for_admission(tmp_path):
    with claims.admission(tmp_path):
        thread, found = grant_thread(tmp_path)
        thread.join(0.3)
        assert found == [] and store.leases(tmp_path) == {}
        claim(tmp_path)
    thread.join(10)
    assert found == [Hold("claimed by beta")]


def test_caller_inside_admission_does_not_deadlock(tmp_path):
    found = []

    def nested():
        with claims.admission(tmp_path):
            found.append(admission.grant_if_clear(tmp_path, ONE, "alpha", TERM))

    thread = threading.Thread(target=nested, daemon=True)
    thread.start()
    thread.join(10)
    assert [lease.machine for lease in found] == ["alpha"]


def test_hooks_run_inside_admission_after_a_grant(tmp_path, monkeypatch):
    seen = []

    def hook(state, lease):
        entered = threading.Event()

        def enter():
            with claims.admission(state):
                entered.set()

        threading.Thread(target=enter, daemon=True).start()
        seen.append((state, lease, store.leases(state)[lease.reference] == lease, entered.wait(0.3)))

    monkeypatch.setattr(admission, "on_grant", [hook])
    lease = admission.grant_if_clear(tmp_path, ONE, "alpha", TERM)
    assert seen == [(tmp_path, lease, True, False)]
    claim(tmp_path, reference=TWO)
    admission.grant_if_clear(tmp_path, TWO, "alpha", TERM)
    admission.grant_if_clear(tmp_path, ONE, "gamma", TERM)
    assert len(seen) == 1       # a Hold calls no hook


def test_paused_poll_blocks_grant(server, monkeypatch):
    token = joined(server)
    pause, append = Pause(), replica.append

    def paused(*args):
        pause()
        return append(*args)

    monkeypatch.setattr(replica, "append", paused)
    poll, _ = in_thread(server, token, sequenced(A, 1, {ONE: 120}, "{}\n"))
    assert pause.reached.wait(10)
    thread, found = grant_thread(server.state)
    thread.join(10)
    assert found == [Hold("claimed by beta")] and replicated(server) == b""
    pause.go.set()
    poll.join(10)


def register_side(state, barrier, queue):
    barrier.wait(timeout=30)
    with claims.admission(state):
        claims.register(state, "beta", "sha-1", claims.Report(A, 1, ((ONE, 0),)))
        queue.put(("leased before the claim", ONE in store.leases(state)))


def grant_side(state, barrier, queue):
    barrier.wait(timeout=30)
    queue.put(("granted", isinstance(admission.grant_if_clear(state, ONE, "alpha", TERM), store.Lease)))


def test_two_processes_never_grant_over_a_registered_claim(tmp_path):
    context = multiprocessing.get_context("fork")
    for attempt in range(20):
        state = tmp_path / str(attempt)
        store.save_machine(state, store.Machine("beta", "sha-1", "t0", None))
        barrier, queue = context.Barrier(2), context.Queue()
        workers = [context.Process(target=side, args=(state, barrier, queue)) for side in (register_side, grant_side)]
        for worker in workers:
            worker.start()
        seen = dict(queue.get(timeout=30) for _ in workers)
        for worker in workers:
            worker.join(timeout=30)
        # A lease exists only when it was there before beta's claim; otherwise the grant answered Hold.
        assert seen["granted"] == seen["leased before the claim"]
