"""A machine that runners join: it places its own tasks through admission (C3) and keeps the leases of the fleet.

It places nothing on another machine yet: the only candidate is itself.
"""
from pathlib import Path

from .. import providers
from ..journal import state_root
from ..scheme_flow import SchemeFlow
from ..settings import SettingsError, machine_name
from . import admission, claims, lease_lifecycle, placement, replica, store
from .ports import Here, Hold

# What the fleet's files raise when they cannot be read: the daemon goes on, and `place` grants nothing unchecked.
UNREADABLE = (claims.ClaimStoreError, OSError, ValueError)


class Hub:
    def __init__(self, loaded, state, machine_file):
        self.loaded = loaded
        self.state = Path(state) if state is not None else state_root()
        self.name = machine_name(loaded)

    # the port

    def discovers(self, repository): return True
    def notifies(self): return True
    def send(self, daemon, reference, placement): raise AssertionError("the hub cannot send tasks yet")
    def stop(self): pass

    def here(self, reference):
        return self.holder(reference) in (None, self.name)

    def root_of(self, reference):
        holder = self.holder(reference)
        return None if holder in (None, self.name) else replica.root_of(self.state, holder)

    def start(self, daemon):
        from . import routes       # routes imports the API, which imports this package
        self.loaded = daemon.loaded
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
