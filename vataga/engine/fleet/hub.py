"""A machine that runners join: it places its own tasks through admission (C3) and keeps the leases of the fleet.

It places nothing on another machine yet: the only candidate is itself. A repository another machine writes to is asked of
that machine by commands (`RelayWriter`).
"""
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace

from .. import providers
from ..journal import state_root
from ..scheme_flow import SchemeFlow
from ..settings import SettingsError, machine_name
from ..writes import context, ledger
from . import admission, claims, lease_lifecycle, placement, remote_writer, replica, store
from .ports import Here, Hold

# What the fleet's files raise when they cannot be read: the daemon goes on, and `place` grants nothing unchecked.
UNREADABLE = (claims.ClaimStoreError, OSError, ValueError)


@dataclass(frozen=True)
class Unanswered(ledger.Held):
    """The writer gave no answer: `/api/hub/write` answers `pending`."""


class RelayWriter:
    """`gate.Writer` over the commands `admit`, `settle` and `fence` (C7) to the writer `machine`, each waited for up to
    `hub.relay_wait`. An `admit` not answered in time is withdrawn: one the machine has not taken yet grants nothing later;
    one it took may be granted, and that late grant is settled `failed` when
    its result arrives (`channel.take`). `settle` and `fence` stay queued until the
    machine takes them."""

    def __init__(self, state, machine, loaded, *, log=print):
        self.state, self.machine, self.loaded, self.log = state, machine, loaded, log

    def admit(self, op, reference):
        silent = f"writer {self.machine} has not answered"
        from . import relay       # relay imports the inbox, which imports this package
        try:
            status, body = self._call("admit", {"op": asdict(op), "reference": reference})
            if status == 202:
                late = store.withdraw(self.state, body["command"], self.loaded.value("hub.result_keep"))
                if late is None:
                    return Unanswered(silent, ())
                status, body = relay.answer_of(self.machine, late)
            if status == 200:
                return remote_writer.parsed(op.id, body)
            return Unanswered(f"{silent}: {body.get('error')}", ())
        except (OSError, ValueError, KeyError, TypeError) as error:
            return Unanswered(f"{silent}: {type(error).__name__}: {error}", ())

    def settle(self, repository, id, outcome, result):
        """Never raises: the call it reports was made already."""
        self._tell("settle", {"repository": repository, "id": id, "outcome": outcome, "result": result})

    def fence(self, repository, reference, generation):
        self._tell("fence", {"repository": repository, "reference": reference, "generation": list(generation)})

    def _tell(self, kind, args):
        try:
            status, body = self._call(kind, args, queue=True)
        except (OSError, ValueError, TypeError) as error:
            status, body = None, {"error": f"{type(error).__name__}: {error}"}
        if status not in (200, 202):
            self.log(f"fleet: {kind} did not reach the writer {self.machine}: {body.get('error')}")

    def _call(self, kind, args, queue=False):
        from . import relay       # relay imports the inbox, which imports this package
        return relay.call(SimpleNamespace(state=self.state, loaded=self.loaded), self.machine, kind, args, queue=queue)


class Hub:
    def __init__(self, loaded, state, machine_file):
        self.loaded = loaded
        self.state = Path(state) if state is not None else state_root()
        self.name = machine_name(loaded)

    # the port

    def discovers(self, repository): return True
    def notifies(self): return True
    def send(self, daemon, reference, placement): raise AssertionError("the hub cannot send tasks yet")
    def stop(self): context.set_generation_source(None)

    def here(self, reference):
        return self.holder(reference) in (None, self.name)

    def root_of(self, reference):
        holder = self.holder(reference)
        return None if holder in (None, self.name) else replica.root_of(self.state, holder)

    def start(self, daemon):
        from . import routes       # routes imports the API, which imports this package
        self.loaded = daemon.loaded
        self.log = daemon.log
        context.set_generation_source(self.generation)
        admission.on_grant.append(self.fence_writer)
        routes.ensure_self(daemon.loaded, self.state)
        term = self.term()
        try:
            lease_lifecycle.adopt_local(daemon, self.state, self.name, term)
        except UNREADABLE as error:
            daemon.log(f"fleet: the begun tasks are not adopted: {error}")

    def tick(self, daemon):
        self.loaded = daemon.loaded
        try:
            lease_lifecycle.reconcile(daemon, self.state, self.name, self.term())
        except UNREADABLE as error:
            daemon.log(f"fleet: the leases are not reconciled: {error}")

    def place(self, daemon, reference, begun, local_slots):
        with claims.admission(self.state):      # the lease read and the grant are one step
            holder = self.holder(reference)
            if holder is not None:
                return Here() if holder == self.name else Hold(f"on {holder}")
            try:
                chosen = self.choose(daemon, reference, local_slots)
                if not isinstance(chosen, Here):
                    return chosen
                granted = admission.grant_if_clear(self.state, reference, self.name, self.term())
            except (claims.ClaimStoreError, SettingsError) as error:
                return Hold(str(error))
            return granted if isinstance(granted, Hold) else Here()

    # what it decides with

    def holder(self, reference):
        lease = store.leases(self.state).get(reference)
        return None if lease is None else lease.machine

    def term(self):
        """The fleet's term; the first one is this machine's."""
        found = store.term(self.state)
        if found is None:
            found = (1, self.name)
            store.set_term(self.state, *found, self.loaded.value("hub.listen_url") or "")
        return found

    def generation(self, reference):
        """F13: the generation of the lease of `reference` this hub holds: `(0, "", 0)` when it holds no lease for it."""
        return store.generation(store.leases(self.state).get(reference))

    def fence_writer(self, state, lease):
        """T2: record the new generation of `lease` at the repository's writer, so the old generation is fenced there.
        A fence that cannot be delivered (the writer unreachable) does not stop the grant: the new generation's first
        write carries it (C11 rule 2), and the hub refuses the old generation's requests (C12)."""
        repository = lease.reference.rpartition("#")[0]
        try:
            from .. import run
            run.writer_for(self.loaded, repository, state).fence(repository, lease.reference, store.generation(lease))
        except Exception as error:
            self.log(f"fleet: the fence of {lease.reference} did not reach the writer: {error}")

    def choose(self, daemon, reference, local_slots):
        ref = daemon.known[reference].ref
        engine = daemon.engine(ref.repository)
        roles = self.roles_models(engine, ref)
        # A workflow that takes no slot runs however many are taken.
        slots = local_slots if daemon.takes_slot(reference) else max(local_slots, 1)
        here = placement.Candidate(self.name, True, frozenset(daemon.served()), slots,
                                   frozenset(model for models in roles.values() for model in models))
        return placement.choose(engine.loaded, self.name, ref, roles, [here])

    def roles_models(self, engine, ref):
        """`{role: its models after the model rules}` of the roles the workflow of `ref` runs. A node whose setting names no
        role (`questions.answered_by = "owner"`) runs no agent."""
        from .. import run
        flow = run.workflow_of(engine, ref)
        if not isinstance(flow, SchemeFlow):
            return {}
        roles = dict.fromkeys(flow.role_of_node(node) for node in flow.scheme.nodes)
        found = {role: providers.plan(role, engine.loaded, engine.now(), self.state).models for role in roles if role in engine.loaded.names("roles")}
        # A list with nothing at or above the floor stays whole: the machine that takes it records the wait for the settings.
        return {role: [model for model in models if providers.meets(engine.loaded, role, model)] or models for role, models in found.items()}
