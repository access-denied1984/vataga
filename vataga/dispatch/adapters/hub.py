"""The hub's side of the leases: its own core and the runners (`/api/hub/take`, `renew`, `done`) take them from one store, by the same use cases.

A grant's generation is the hub's term and a number that rises outside the store, and each grant raises the fence of its task in this machine's write
ledger, and at the repository's writer when that is another machine. The ledger's fence is what a store made again knows of a lease it lost.
"""
from vataga.dispatch.adapters.store import NO_GENERATION, Store
from vataga.dispatch.application.leases import renew_leases, take_ready
from vataga.dispatch.application.ready import report_done
from vataga.dispatch.domain.lease import Executor, Generation, Lease, kept_for
from vataga.engine import settings
from vataga.engine.fleet import channel, placement, store as fleet_store, writers
from vataga.engine.journal import state_root
from vataga.engine.writes import ledger as write_ledger


def is_hub(loaded) -> bool:
    return bool(loaded.value("hub.port")) and not loaded.value("hub.url")


def term_of(state, loaded) -> tuple[int, str]:
    """The fleet's term; the first one is this machine's."""
    found = fleet_store.term(state)
    if found is None:
        found = (1, settings.machine_name(loaded))
        fleet_store.set_term(state, *found, loaded.value("hub.listen_url") or "")
    return found


def generations(state, loaded):
    """The generation a grant carries: the `generation` of the core's store on a hub."""
    return lambda reference: (*term_of(state, loaded), fleet_store.next_seq(state))


def permitted(loaded, machine: str, repository: str) -> bool:
    """Whether `machine` is permitted to run the repository and is on for it (`loaded`: the hub's settings)."""
    hub_name = settings.machine_name(loaded)
    return machine in placement.switched_on(loaded, hub_name, repository, placement.may(loaded, hub_name, repository))


def has_free_slot(state, loaded, store: Store, machine: str, repository: str) -> bool:
    """Whether `machine` could take a task of the repository now. The hub's free slots are those its leases leave; a runner's are what its
    latest poll reported, while it is online and has the repository."""
    if not permitted(loaded, machine, repository):
        return False
    if machine == settings.machine_name(loaded):
        return sum(lease.executor.machine == machine for lease in store.leases()) < loaded.value("queue.parallel")
    row = fleet_store.machines(state).get(machine)
    return (row is not None and channel.online(row, loaded) and row.slots_free > 0
            and repository in (row.capabilities.get("repositories") or []))


def may_take(state, loaded, store: Store, machine: str, reference: str) -> bool:
    """Whether the task may be leased to `machine`: it is permitted and on for the repository, and no machine ahead of it in `prefer` is free."""
    repository = reference.rpartition("#")[0]
    if not permitted(loaded, machine, repository):
        return False
    prefer = list(loaded.value(f"repositories.{repository}.prefer") or [])
    return kept_for(prefer, machine, lambda name: has_free_slot(state, loaded, store, name, repository)) is None


def raise_fences(state, loaded, leases: list[Lease], log=print) -> None:
    """The older holder's writes are refused from now on. A fence that does not reach another writer does not undo the grant: the new
    holder's first write carries it, and the hub refuses the old generation's requests."""
    state = state if state is not None else state_root()
    hub_name = settings.machine_name(loaded)
    for lease in leases:
        repository = lease.reference.rpartition("#")[0]
        write_ledger.fence(state, repository, lease.reference, lease.generation)
        try:
            writer = writers.writer_of(state, loaded, repository, hub_name)
            if writer != hub_name:
                fleet_store.enqueue(state, writer, "fence",
                                    {"repository": repository, "reference": lease.reference, "generation": list(lease.generation)})
        except (OSError, ValueError) as error:
            log(f"hub: the fence of {lease.reference} did not reach the writer: {error}")


def _opened(state, loaded) -> Store:
    return Store(state / "core" / "core.db", ttl=loaded.value("lease.ttl"), generation=generations(state, loaded), keep=loaded.value("core.events_keep"))


def take(state, loaded, executor: Executor, slots: dict[str, int], repositories: set[str], now: float) -> list[Lease]:
    """The leases granted to a runner: those of its machine's earlier epochs at once, then the ready tasks of the pulled repositories it
    has a clone of and may run, into its free slots."""
    store = _opened(state, loaded)
    try:
        earlier = [(lease.reference, lease.generation) for lease in store.leases()
                   if lease.executor.machine == executor.machine and lease.executor.epoch < executor.epoch]
        renew_leases(store, executor, earlier, lambda reference: NO_GENERATION, now)
        back = [lease for reference, _ in earlier if (lease := store.lease(reference)) is not None and lease.executor == executor]
        free = {repository: count for repository, count in slots.items()
                if repository in repositories and repository in loaded.names("repositories") and settings.pulled(loaded, repository)}
        taken = take_ready(store, executor, free, now, may=lambda reference: may_take(state, loaded, store, executor.machine, reference))
        raise_fences(state, loaded, taken)
        return back + taken
    finally:
        store.close()


def renew(state, loaded, executor: Executor, held: list[tuple[str, Generation]], now: float) -> tuple[list[Lease], list[str]]:
    """`(renewed, lost references)`. A lease the store does not hold is put back when its generation is the newest the ledger knows."""
    def newest(reference):
        return write_ledger.fence_of(state, reference.rpartition("#")[0], reference) or NO_GENERATION

    store = _opened(state, loaded)
    try:
        lost = [item.reference for item in renew_leases(store, executor, held, newest, now)]
        return [store.lease(reference) for reference, _ in held if reference not in lost], lost
    finally:
        store.close()


def done(state, loaded, executor: Executor, reference: str, generation: Generation, outcome: dict, now: float) -> bool:
    store = _opened(state, loaded)
    try:
        return report_done(store, executor, reference, generation, outcome["decision"], outcome.get("result"), outcome.get("more", False),
                           outcome.get("retry_at"), outcome.get("retry", True), outcome.get("note", ""), now, outcome.get("running", 0))
    finally:
        store.close()


def held_at(state, loaded, machine: str, reference: str, generation: Generation) -> bool:
    """Whether `machine` holds the lease of the task with this generation."""
    store = _opened(state, loaded)
    try:
        lease = store.lease(reference)
        return lease is not None and lease.executor.machine == machine and lease.generation == generation
    finally:
        store.close()
