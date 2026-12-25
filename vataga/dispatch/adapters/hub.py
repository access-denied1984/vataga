"""The hub's side of the leases: its own core and the runners (`/api/hub/take`, `renew`, `done`) take them from one store, by the same use cases.

A grant's generation is the hub's term and a number that rises outside the store, and each grant raises the fence of its task in this machine's write
ledger, and at the repository's writer when that is another machine. The ledger's fence is what a store made again knows of a lease it lost.

A runner's journals reach the hub as replicas: an entry of the owner there makes the task ready at the hub, and the hub, when it takes such a task
itself, continues the replica.
"""
import json
import time
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

from vataga.dispatch.adapters import front
from vataga.dispatch.adapters.store import NO_GENERATION, Store
from vataga.dispatch.application import problems as problem_cases
from vataga.dispatch.application.leases import renew_leases, take_ready
from vataga.dispatch.application.ready import report_done
from vataga.dispatch.domain.lease import Executor, Generation, Lease, kept_for
from vataga.engine import problems, providers, refs, settings
from vataga.engine.fleet import channel, loss, placement, replica, store as fleet_store, writers
from vataga.engine.fleet.ports import Hold
from vataga.engine.journal import NOTICES, Journal, state_root
from vataga.engine.writes import ledger as write_ledger
from vataga.intake.application.cache import task_of
from vataga.intake.start import open_intake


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


def _layer(loaded, repository: str):
    return loaded.derived(f"dispatch.placement.{repository}", lambda: settings.load(
        repository, machine_file=loaded.files[settings.MACHINE], shipped=loaded.shipped, others_stop=True))


def _listed(state, reference: str) -> dict:
    """What the cache holds of the task, for the model rules that read its labels or its size."""
    repository, _, number = reference.rpartition("#")
    if not number.isdigit() or not front.core_file(state).exists():
        return {}
    intake = open_intake(front.core_file(state), time.time, lambda text: None)
    try:
        task = task_of(intake.store, repository, int(number))
    finally:
        intake.store.close()
    return {} if task is None else {reference: task}


def _placement(state, loaded, reference: str, only: str | None = None):
    """Where the task could go if every machine had a free slot (`fleet.placement.choose`: who may run its workflow and roles, who is on for its
    repository and who has a model for each role); `only`: that machine alone, which is asking and so is online and has the repository."""
    from vataga.engine.fleet import hub as fleet_hub       # which imports this module
    repository, hub_name = reference.rpartition("#")[0], settings.machine_name(loaded)
    try:
        layer = _layer(loaded, repository)
        ref = refs.parse(layer, reference)
        engine = SimpleNamespace(loaded=layer, workflow=None, repository=repository, now=providers.now)
        fleet = fleet_hub.Hub(loaded, state, None)
        roles = fleet.roles_models(engine, ref, SimpleNamespace(known={}, listed_tasks=_listed(state, reference)))
        models = frozenset(model for found in roles.values() for model in found if model.partition(":")[0] in layer.names("providers"))
        candidates = [placement.Candidate(hub_name, True, frozenset({repository}), 1, models),
                      *(replace(found, slots_free=1) for found in fleet.runners())]
        if only is not None:
            asking = next((found for found in candidates if found.name == only), placement.Candidate(only, True, frozenset(), 1, frozenset()))
            candidates = [replace(asking, online=True, repositories=frozenset({repository}))]
        return placement.choose(layer, hub_name, ref, roles, candidates)
    except (settings.SettingsError, ValueError, OSError) as error:
        return Hold(str(error))


def begun_here(state, loaded, reference: str) -> bool:
    """Whether this machine's own journal of the task has entries."""
    repository = reference.rpartition("#")[0]
    try:
        name = refs.parse(_layer(loaded, repository), reference).name()
        return bool(Journal(repository, name, state).read())
    except (settings.SettingsError, ValueError, OSError):
        return False


def can_run(state, loaded, machine: str, reference: str) -> bool:
    return not isinstance(_placement(state, loaded, reference, machine), Hold)


def note_waits(state, loaded, store: Store, repositories, now: float) -> None:
    """Keeps, for each ready task that no machine could run even with a free slot, why (`rows` shows it as the task's hold)."""
    for item in store.ready(now):
        if item.repository not in repositories:
            continue
        found = None if begun_here(state, loaded, item.reference) else _placement(state, loaded, item.reference)
        why = found.reason if isinstance(found, Hold) else ""
        if (store.meta(f"wait:{item.reference}") or "") != why:
            store.set_meta(f"wait:{item.reference}", why)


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
    """Whether the task may be leased to `machine`: it may run it (`can_run`), and no machine ahead of it in `prefer` that may is free.
    A task begun on the hub stays the hub's to go on with, whatever was switched since."""
    repository = reference.rpartition("#")[0]
    kept = machine == settings.machine_name(loaded) and begun_here(state, loaded, reference)
    if not kept and (not permitted(loaded, machine, repository) or not can_run(state, loaded, machine, reference)):
        return False
    prefer = list(loaded.value(f"repositories.{repository}.prefer") or [])
    return kept_for(prefer, machine,
                    lambda name: has_free_slot(state, loaded, store, name, repository) and can_run(state, loaded, name, reference)) is None


def raise_fences(state, loaded, leases: list[Lease], log=print) -> None:
    """The older holder's writes are refused from now on. A fence that does not reach another writer does not undo the grant: the new
    holder's first write carries it, and the hub refuses the old generation's requests."""
    state = state if state is not None else state_root()
    hub_name = settings.machine_name(loaded)
    for lease in leases:
        repository = lease.reference.rpartition("#")[0]
        write_ledger.fence(state, repository, lease.reference, lease.generation)
        try:
            writer = writers.writer_of(state, _layer(loaded, repository), repository, hub_name)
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
        lost = loss.blocked(state, executor.machine)         # a machine being lost is given nothing new
        free = {} if lost else {repository: count for repository, count in slots.items()
                if repository in repositories and repository in loaded.names("repositories") and settings.handed_over(loaded, repository)}
        found = problems.open_problems(state)

        def may(reference, taken):
            return (problem_cases.may_ask(found, reference, taken)
                    and may_take(state, loaded, store, executor.machine, reference))

        taken = take_ready(store, executor, free, now, may=may)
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
        taken = report_done(store, executor, reference, generation, outcome["decision"], outcome.get("result"), outcome.get("more", False),
                            outcome.get("retry_at"), outcome.get("retry", True), outcome.get("note", ""), now, outcome.get("running", 0))
    finally:
        store.close()
    if taken and outcome.get("own_failure", False):
        problems.leave(state, reference, datetime.fromtimestamp(now, timezone.utc))
    elif taken and outcome["decision"] != "wait":
        problems.passed(state, reference, datetime.fromtimestamp(now, timezone.utc))
    return taken


def held_at(state, loaded, machine: str, reference: str, generation: Generation) -> bool:
    """Whether `machine` holds the lease of the task with this generation."""
    store = _opened(state, loaded)
    try:
        lease = store.lease(reference)
        return lease is not None and lease.executor.machine == machine and lease.generation == generation
    finally:
        store.close()


def _leases(state, loaded) -> list[Lease]:
    """Every lease of the core's store; none when the core has never run."""
    if not front.core_file(state).exists():
        return []
    store = _opened(state if state is not None else state_root(), loaded)
    try:
        return store.leases()
    finally:
        store.close()


def holders(state, loaded) -> dict[str, str]:
    """`{reference: the machine that holds its lease}`."""
    return {lease.reference: lease.executor.machine for lease in _leases(state, loaded)}


def generations_held(state, loaded) -> dict[str, Generation]:
    return {lease.reference: lease.generation for lease in _leases(state, loaded)}


def holder(state, loaded, reference: str) -> str | None:
    """The machine that holds the lease of a task of a pulled repository; None when none does."""
    return holders(state, loaded).get(reference)


def _of_owner(line: str) -> bool:
    try:
        found = json.loads(line)
    except ValueError:
        return False
    return isinstance(found, dict) and found.get("source") == "owner"


def heard(state, loaded, batch, acks: dict) -> None:
    """The journal lines a runner's poll brought: a task of a pulled repository that the owner said something on is ready (`answered`), so that an
    executor takes it. Lines the replica did not take (`acks` is its size after the append) say nothing yet."""
    for item in batch if isinstance(batch, list) else []:
        if not isinstance(item, dict) or item.get("name") == NOTICES:
            continue
        reference = f"{item.get('repository')}#{item.get('name')}"
        lines = item.get("lines")
        if reference not in acks or acks[reference] != item["offset"] + sum(len(line.encode("utf-8")) for line in lines):
            continue
        if any(_of_owner(line) for line in lines):
            front.tell(state, loaded, "answered", reference)


def adopt_journal(state, repository: str, name: str) -> None:
    """Before the hub's own executor steps a task: the longest replica that continues this machine's journal of it (or all of it, when there is
    none) is appended here, so the answers the owner gave on the other machine are not asked again."""
    state = state if state is not None else state_root()
    path = Journal(repository, name, state).path
    own = path.read_bytes() if path.is_file() else b""
    found = own
    for machine, root in replica.roots(state):
        other = Journal(repository, name, root).path
        if not machine or not other.is_file():
            continue
        content = other.read_bytes()
        content = content[:content.rfind(b"\n") + 1]        # a line cut short is not an entry
        if content.startswith(own) and len(content) > len(found):
            found = content
    if len(found) > len(own):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as file:
            file.write(found[len(own):])
