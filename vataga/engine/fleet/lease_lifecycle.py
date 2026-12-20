"""How the hub's leases come to be and end."""
import json
from datetime import datetime

from .. import refs
from ..journal import Journal
from . import admission, begun, channel, claims, conflicts, loss, replica, store
from .ports import Hold


def adopt(state, reference: str, machine: str, term) -> bool:
    """Lease `reference` to `machine`; when another machine has claimed or holds it, note a conflict instead.
    No command is enqueued."""
    with claims.admission(state):       # the holders noted are the ones that refused the grant
        if loss.blocked(state, machine) is not None:
            return False                # a machine being lost is adopted nothing; that is no conflict
        if isinstance(admission.grant_if_clear(state, reference, machine, term), Hold):
            held = store.leases(state).get(reference)
            holders = [*claims.holders(state, reference), *([] if held is None else [held.machine])]
            conflicts.note(state, reference, [machine, *holders])
            return False
        return True


def adopt_local(daemon, state, local_name: str, term) -> list[str]:
    """Lease to `local_name`, the hub's own machine, what its journals show begun: the references leased to it."""
    return [reference for reference in begun.local_begun(daemon, state) if adopt(state, reference, local_name, term)]


def reconcile(daemon, state, local_name: str, term) -> None:
    """Adopt what the other machines prove they have begun and end the leases of finished tasks."""
    for name in sorted(store.machines(state)):
        if name != local_name:
            reconcile_machine(daemon, state, name, term)
    for reference, lease in store.leases(state).items():
        if lease.machine == local_name:
            with claims.admission(state):
                if ended_since(daemon, state, reference, lease):
                    store.drop_lease(state, reference, holder=local_name)


def reconcile_machine(daemon, state, machine: str, term) -> None:
    with claims.admission(state):       # no report can change the snapshot between its reading and the mutations
        snapshot = channel.claims(daemon, state, machine)
        if snapshot is None:
            return
        moved = claims.released(state, machine)         # the owner moved these away: its claim is not adopted
        for reference in sorted(snapshot.proven - moved):
            held = store.leases(state).get(reference)
            if held is None or held.machine != machine:
                adopt(state, reference, machine, term)
        if not snapshot.seq:            # only a sequenced report says what the machine no longer has
            return
        claimed = {reference for reference, _ in snapshot.begun} | snapshot.legacy
        for reference, lease in store.leases(state).items():
            if (lease.machine == machine and reference not in claimed
                    and ended_since(daemon, state, reference, lease, machine)):
                store.drop_lease(state, reference, holder=machine)


def ended_since(daemon, state, reference: str, lease: store.Lease, machine: str | None = None) -> bool:
    """Whether the journal of `reference` shows that the round of `lease` is over: an entry at or after the grant
    ended it. The journal is the replica of `machine`, where its release counts too; without `machine`, the local
    one, which must show no new round either. A journal that cannot be read shows nothing."""
    from .. import daemon as daemon_module, run
    repository = reference.rpartition("#")[0]
    engine = daemon.engine(repository) if repository in daemon.served() else None
    if engine is None:
        return False
    try:
        ref = refs.parse(engine.loaded, reference)
        root = state if machine is None else replica.root_of(state, machine)
        data = Journal(repository, ref.name(), root).path.read_bytes()
        entries = [json.loads(line) for line in data[:data.rfind(b"\n") + 1].splitlines() if line.strip()]
        since = datetime.fromisoformat(lease.since).replace(microsecond=0)       # an entry's `at` has whole seconds
        recent = [i for i, entry in enumerate(entries) if "at" in entry and datetime.fromisoformat(entry["at"]) >= since]
        if machine is not None and any(entries[i].get("action") == "released" for i in recent):
            return True
        if not recent or machine is None and begun.begun_end(engine, ref, data) is not None:
            return False
        flow = run.workflow_of(engine, ref)
        on_end, tags = flow.on_end(), flow.tags

        def ended(count):
            return daemon_module.journal_class(entries[:count], on_end, tags) == "ended"

        return any(entries[i].get("step") == on_end and ended(i + 1) and not ended(i) for i in recent)
    except (ValueError, OSError, UnicodeError, TypeError, AttributeError):      # AttributeError: a line that is no entry
        return False
