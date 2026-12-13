"""The one function that grants a lease (C3, C4): no other machine has begun the reference and none holds it."""
from collections.abc import Callable
from pathlib import Path

from . import claims, store
from .ports import Hold

# Called with `(state, lease)` inside admission after each grant, a repeated grant to the holder included.
# `store.grant` wrote the row before the hooks run: a hook that raises reaches the caller with the lease still granted.
on_grant: list[Callable[[Path, store.Lease], None]] = []


def grant_if_clear(state, reference, machine, term) -> store.Lease | Hold:
    """Lease `reference` to `machine`, or `Hold` with who has it. Takes admission itself (re-entrant), so a claim
    cannot be registered between the check and the grant. `ClaimStoreError` passes: unread claims grant nothing."""
    with claims.admission(state):
        others = sorted(key for key in claims.holders(state, reference) if key != machine)
        if others:
            return Hold(f"claimed by {', '.join(others)}")
        try:
            lease = store.grant(state, reference, machine, term)
        except store.LeaseTaken as error:
            return Hold(f"leased to {error.holder}")
        for hook in on_grant:
            hook(state, lease)
        return lease
