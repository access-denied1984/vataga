"""How the hub's leases come to be."""
from . import admission, begun, claims, conflicts, store
from .ports import Hold


def adopt_local(daemon, state, local_name: str, term) -> list[str]:
    """Lease to `local_name`, the hub's own machine, what its journals show begun: the references leased to it. One
    that another machine has claimed or holds is noted as a conflict instead. No command is enqueued."""
    adopted = []
    for reference in begun.local_begun(daemon, state):
        with claims.admission(state):       # the holders noted are the ones that refused the grant
            if isinstance(admission.grant_if_clear(state, reference, local_name, term), Hold):
                held = store.leases(state).get(reference)
                holders = [*claims.holders(state, reference), *([] if held is None else [held.machine])]
                conflicts.note(state, reference, [local_name, *holders])
            else:
                adopted.append(reference)
    return adopted
