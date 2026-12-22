"""A store that is gone is made again from the journals (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 4)."""
from typing import Iterable

from vataga.dispatch.domain.lease import Ready
from vataga.dispatch.domain.ready import ended


def restore(store, journals: Iterable[tuple[str, list[dict]]], hub: bool, now: float) -> int:
    """Make the store again from the journals of the pulled repositories (decision 4): every reference is known, and each whose round has not
    ended is ready. A hub grants no lease for `lease.ttl` seconds, so a runner that holds one renews it first. Returns how many are ready."""
    count = 0
    with store.transaction() as tx:
        for reference, entries in journals:
            repository = reference.rpartition("#")[0]
            done = ended(entries)
            tx.put_ref(reference, repository, next((e["workflow"] for e in entries[:1] if "workflow" in e), ""), done)
            if not done:
                tx.put_ready(Ready(reference, repository, "settings", now, now))
                count += 1
        tx.db.execute("INSERT INTO meta VALUES ('restored', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (repr(now),))
        if hub:
            tx.db.execute("INSERT INTO meta VALUES ('grants_after', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (repr(now + store.ttl),))
    return count
