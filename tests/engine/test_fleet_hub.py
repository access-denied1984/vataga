"""The hub machine places its own tasks through admission: one local candidate, a lease before the step."""
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine import api_json, fleet
from vataga.engine.fleet import claims, replica, store
from vataga.engine.fleet.hub import Hub
from vataga.engine.fleet.ports import Elsewhere, Here, Hold

REF = f"{REPOSITORY}#1"
HUB = '[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n'


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Machine(tmp_path, HUB)


def known(machine):
    """A daemon that has read the queued task 1 and not stepped it."""
    machine.tracker.add(1)
    found = machine.daemon()
    found.poll()
    return found


def claim(state, reference, name="beta"):
    store.save_machine(state, store.Machine(name, "synthetic", store.now_text(), None))
    claims.register(state, name, "synthetic", claims.Legacy(frozenset({reference})))


def holder(machine):
    lease = store.leases(machine.state).get(REF)
    return None if lease is None else lease.machine


@pytest.mark.parametrize("url, port, kind", [("", 0, "solo"), ("", 5, "hub"), ("https://hub.example", 0, "runner"),
                                             ("https://hub.example", 5, "runner")])
def test_kind_of_a_machine(url, port, kind):
    loaded = SimpleNamespace(value={"hub.url": url, "hub.port": port}.get)
    assert fleet.kind(loaded) == kind


def test_a_queued_task_is_leased_to_the_hub_and_stepped(machine):
    machine.tracker.add(1)
    found = machine.daemon()
    assert isinstance(found.fleet, Hub)
    found.tick()
    assert machine.calls == [1] and holder(machine) == "alpha"
    assert store.leases(machine.state)[REF].term == (1, "alpha")


def test_a_task_claimed_by_a_runner_is_held(machine):
    claim(machine.state, REF)
    found = known(machine)
    assert found.fleet.place(found, REF, False, 1) == Hold("claimed by beta")
    found.tick()
    assert machine.calls == [] and holder(machine) is None


def test_no_free_slot_holds_and_grants_nothing(machine):
    found = known(machine)
    placed = found.fleet.place(found, REF, False, 0)
    assert isinstance(placed, Hold) and "alpha no free slot" in placed.reason
    assert holder(machine) is None


def test_a_workflow_that_takes_no_slot_is_placed_with_none_free(machine, monkeypatch):
    found = known(machine)
    monkeypatch.setattr(found, "takes_slot", lambda reference: False)
    assert found.fleet.place(found, REF, False, 0) == Here()


def test_a_repository_the_hub_may_not_run_is_held(machine):
    machine.set('machines = ["beta"]\n' + HUB)        # still inside the repository's table
    found = known(machine)
    assert found.fleet.place(found, REF, False, 1) == Hold(f"no machine on for {REPOSITORY}: beta offline")


def test_a_role_without_a_model_is_held(machine, monkeypatch):
    from vataga.engine import providers
    found = known(machine)
    monkeypatch.setattr(providers, "plan", lambda *a, **kw: type("Edited", (), {"models": []})())
    placed = found.fleet.place(found, REF, False, 1)
    assert isinstance(placed, Hold) and "alpha no model for role" in placed.reason


def test_a_lease_decides_before_the_slots(machine):
    found = known(machine)
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 0) == Here()
    store.drop_lease(machine.state, REF)
    store.grant(machine.state, REF, "beta", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 1) == Hold("on beta")


def test_here_and_root_follow_the_lease(machine):
    hub = machine.daemon().fleet
    assert hub.here(REF) and hub.root_of(REF) is None
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert hub.here(REF) and hub.root_of(REF) is None
    store.drop_lease(machine.state, REF)
    store.grant(machine.state, REF, "beta", (1, "alpha"))
    assert not hub.here(REF) and hub.root_of(REF) == replica.root_of(machine.state, "beta")


def test_the_hub_discovers_and_notifies(machine):
    found = machine.daemon()
    assert found.fleet.discovers(REPOSITORY) and found.fleet.notifies()


def test_start_makes_its_row_and_term_and_adopts_the_begun_journals(machine):
    machine.journal(1).append({"started": "worker", "handle": "a", "source": "engine"})
    found = machine.daemon()
    found.fleet.start(found)
    assert store.machines(machine.state)["alpha"].hub
    assert store.term(machine.state) == (1, "alpha")
    assert holder(machine) == "alpha"


def test_start_keeps_the_term_it_finds(machine):
    store.set_term(machine.state, 4, "gamma", "https://gamma.example")
    found = machine.daemon()
    found.fleet.start(found)
    assert store.term(machine.state) == (4, "gamma")


def test_tick_reconciles(machine, monkeypatch):
    from vataga.engine.fleet import lease_lifecycle
    seen = []
    monkeypatch.setattr(lease_lifecycle, "reconcile", lambda *a: seen.append(a[1:]))
    found = machine.daemon()
    found.fleet.tick(found)
    assert seen == [(machine.state, "alpha", (1, "alpha"))]


def test_unreadable_claims_grant_nothing_and_stop_nothing_else(machine):
    """A leased task goes on; a new one is held; neither the start nor the tick fails."""
    machine.journal(2).append({"started": "worker", "handle": "a", "source": "engine"})
    store.folder(machine.state).mkdir(parents=True)
    (store.folder(machine.state) / claims.NAME).write_text("{")
    found = known(machine)
    found.log = (logs := []).append
    found.fleet.start(found)
    found.fleet.tick(found)
    placed = found.fleet.place(found, REF, False, 1)
    assert isinstance(placed, Hold) and "claims.json cannot be read" in placed.reason
    assert any("claims.json cannot be read" in line for line in logs)
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 1) == Here()


# placement on a runner: the poll protocol of a fake runner

CAPS = {"repositories": [REPOSITORY], "providers": {"claude": {"kind": "subscription", "models": ["sonnet"], "account": "a"}, "codex": {"kind": "subscription", "models": ["terra"], "account": "b"}}, "local": {}, "agents": []}


class FakeRunner:
    """A runner that speaks the poll: it heartbeats through `channel.heartbeat`, takes the pending commands and answers them."""

    def __init__(self, machine, name="beta", caps=None, slots=1):
        self.state, self.name, self.loaded = machine.state, name, machine.daemon().loaded
        self.caps, self.slots, self.leases = CAPS if caps is None else caps, slots, []
        store.save_machine(self.state, store.Machine(name, "synthetic", store.now_text(), None))

    def poll(self, answer=True):
        from datetime import datetime, timezone
        from vataga.engine.fleet import channel
        now = datetime.now(timezone.utc)
        channel.heartbeat(self.state, self.name, "synthetic", {"slots_free": self.slots, "slots_total": 1, "capabilities": self.caps,
                                                              "leases": self.leases}, now)
        commands = store.pending(self.state, self.name)
        if answer:
            for command in commands:
                channel.record(self.state, self.loaded, store.machines(self.state)[self.name], [{"id": command.id, "outcome": "ok", "detail": {}}])
        return commands


def runner_machine(tmp_path, monkeypatch, extra='machines = ["alpha", "beta"]\non = ["alpha", "beta"]\n'):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path, extra + HUB)
    return found


def kinds(machine, name="beta"):
    return [(command.kind, command.args) for command in store.pending(machine.state, name)]


def starts(machine):
    return [one for one in kinds(machine) if one[0] == "start"]


def test_a_shared_repository_is_started_on_the_runner_with_its_lease(machine):
    machine.set('machines = ["alpha", "beta"]\non = ["beta"]\n' + HUB)
    runner = FakeRunner(machine)
    runner.poll()
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    lease = store.leases(machine.state)[REF]
    assert lease.machine == "beta" and machine.calls == []
    assert kinds(machine) == [("start", {"reference": REF, "term": [1, "alpha"], "lease": {"id": lease.id, "seq": lease.seq}})]
    found.tick()
    assert len(kinds(machine)) == 1 and REF not in found.woken       # one start for a lease


def test_an_exclusive_repository_stays_local(machine):
    machine.set('machines = ["alpha"]\non = ["alpha"]\n' + HUB)
    FakeRunner(machine).poll()
    machine.tracker.add(1)
    machine.daemon().tick()
    assert holder(machine) == "alpha" and machine.calls == [1] and kinds(machine) == []


def test_no_model_for_a_role_on_the_runner_is_a_hold_reason(machine):
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB)
    FakeRunner(machine, caps={**CAPS, "providers": {}}).poll()
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    assert "beta no model for role" in found.fleet_waits[REF] and holder(machine) is None and kinds(machine) == []


def test_a_runner_with_no_free_slot_or_clone_is_not_chosen(machine):
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB)
    runner = FakeRunner(machine, slots=0)
    runner.poll()
    found = known(machine)
    assert "beta no free slot" in found.fleet.place(found, REF, False, 1).reason
    runner.caps, runner.slots = {**CAPS, "repositories": []}, 1
    runner.poll()
    assert "beta no clone" in found.fleet.place(found, REF, False, 1).reason


def test_a_task_begun_here_is_not_started_on_a_runner(machine):
    machine.set('machines = ["alpha", "beta"]\non = ["alpha", "beta"]\n' + HUB)
    FakeRunner(machine).poll()
    found = known(machine)
    placed = found.fleet.place(found, REF, True, 1)
    assert isinstance(placed, Here) and holder(machine) == "alpha"
    assert kinds(machine) == []


def test_later_wakes_are_wakes_one_pending_each(machine):
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB)
    runner = FakeRunner(machine)
    runner.poll()
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    runner.leases = [REF]
    assert [c.kind for c in runner.poll()] == ["start"]
    found.wake(REF, "webhook push")
    found.tick()
    found.wake(REF, "again")
    found.tick()
    assert kinds(machine) == [("wake", {"reference": REF, "why": "webhook push"})]
    assert REF not in found.woken


def test_an_adopted_lease_gets_no_start(machine, monkeypatch):
    runner = FakeRunner(machine)
    runner.poll()
    store.grant(machine.state, REF, "beta", (1, "alpha"))       # what the hub adopts from a begun task: no start was sent
    found = known(machine)
    for _ in range(2):
        found.wake(REF, "x")
        found.tick()
    assert [kind for kind, _ in kinds(machine)] == ["wake"]
    from datetime import timedelta
    from vataga.engine.fleet import channel
    later = channel.moment() + timedelta(seconds=10 ** 6)
    monkeypatch.setattr(channel, "moment", lambda: later)
    found.tick()
    assert "start" not in [kind for kind, _ in kinds(machine)]


def test_a_restarted_hub_starts_again_once_per_ttl_while_the_runner_lists_no_lease(machine, monkeypatch):
    from datetime import timedelta
    from vataga.engine.fleet import channel
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB)
    runner = FakeRunner(machine)
    runner.poll()
    machine.tracker.add(1)
    machine.daemon().tick()
    assert [c.kind for c in runner.poll()] == ["start"]          # answered, yet never listed
    now = channel.moment()
    monkeypatch.setattr(channel, "moment", lambda: now)
    restarted = machine.daemon()
    restarted.tick()
    runner.poll(answer=False)
    restarted.tick()
    assert starts(machine) == []                                  # inside the TTL
    ttl = restarted.loaded.value("hub.lease_ttl")
    monkeypatch.setattr(channel, "moment", lambda: now + timedelta(seconds=ttl))
    restarted.tick()
    restarted.tick()
    assert len(starts(machine)) == 1     # one resend, and none while it waits
    runner.poll()
    runner.leases = [REF]
    runner.poll()
    monkeypatch.setattr(channel, "moment", lambda: now + timedelta(seconds=3 * ttl))
    restarted.tick()
    assert starts(machine) == []                                  # listed: nothing to repeat


def test_the_task_and_queue_rows_show_the_last_hold_reason(machine):
    from vataga.engine import api
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB)
    FakeRunner(machine, caps={**CAPS, "providers": {}}).poll()
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    server = SimpleNamespace(daemon=found, loaded=found.loaded)
    row = next(one for one in api.listed_rows(server) if one.reference == REF)
    assert "beta no model for role" in api_json.task(row)["hold"]
    queued = api.get_queue(server, {}, {}, b"")[1]["tasks"]
    assert "beta no model for role" in next(one for one in queued if one["ref"] == REF)["hold"]
    found.fleet_waits.clear()
    assert api.get_queue(server, {}, {}, b"")[1]["tasks"][0]["hold"] == ""


# a runner's managed provider: the hub offers its model by the runner's own verdict (C14)

BOX = '[providers.box]\nkind = "local"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/m/q.gguf"\nwindow = 4096\n[roles.worker]\nmodels = ["box:q"]\n'


def managed_caps(**fields):
    entry = {"runtime": "system", "state": "stopped", "open": True, "reason": None, "reopens": None, "paused_until": None,
             "at": "2026-01-01T00:00:00+00:00", **fields}
    return {**CAPS, "providers": {**CAPS["providers"], "box": {"kind": "local", "models": ["q"], "account": None}}, "local": {"box": entry}}


def placed_on_runner(machine, **fields):
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB + BOX)
    FakeRunner(machine, caps=managed_caps(**fields)).poll()
    found = known(machine)
    return found.fleet.place(found, REF, False, 1)


@pytest.mark.parametrize("state", ["stopped", "ready"])
def test_place_offers_open_runner_model(machine, state):
    assert placed_on_runner(machine, state=state) == Elsewhere("beta")


@pytest.mark.parametrize("fields", [
    {"open": False, "reason": "paused by the owner always", "paused_until": "always"},
    {"open": False, "reason": "the server does not answer /health", "state": "failed"},
    {"open": False, "reason": "start failed: out of memory", "reopens": "2026-01-01T00:05:00+00:00"},
])
def test_place_skips_a_closed_runner_model(machine, fields):
    placed = placed_on_runner(machine, **fields)
    assert isinstance(placed, Hold) and "beta no model for role worker" in placed.reason


def test_place_skips_paused_runner_model(machine):
    placed = placed_on_runner(machine, open=False, state="ready", reason="paused by the owner always", paused_until="always")
    assert isinstance(placed, Hold) and "no model for role" in placed.reason


def test_place_skips_failed_runner_model(machine):
    placed = placed_on_runner(machine, open=False, state="failed", reason="model file not found: /m/q.gguf")
    assert isinstance(placed, Hold) and "no model for role" in placed.reason


def test_place_skips_runner_model_in_retry_after(machine):
    placed = placed_on_runner(machine, open=False, reason="start failed: x", reopens="2099-01-01T00:00:00+00:00")
    assert isinstance(placed, Hold) and "no model for role" in placed.reason


def test_here_offers_only_local_providers(machine, monkeypatch):
    """A model of a provider the hub does not declare is the runner's alone: the hub is no candidate for it."""
    from vataga.engine.fleet import placement
    machine.set('machines = ["alpha", "beta"]\non = ["alpha", "beta"]\n' + HUB)
    found = known(machine)
    monkeypatch.setattr(found.fleet, "roles_models", lambda engine, ref, daemon=None: {"worker": ["claude:sonnet", "box:q"]})
    given = []
    monkeypatch.setattr(placement, "choose", lambda loaded, hub, ref, roles, candidates: given.extend(candidates) or Hold("x"))
    found.fleet.place(found, REF, False, 1)
    [here] = [c for c in given if c.name == "alpha"]
    assert here.models == frozenset({"claude:sonnet"})


def test_hub_place_not_held_by_runner_provider(machine):
    """A role naming a provider only a runner declares is no `SettingsError` on the hub: the place is the runner's."""
    from vataga.engine.fleet import known as providers_known
    providers_known.write(machine.machine.parent, {"box": {"kind": "local", "models": ["q"], "machines": ["beta"]}})
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB + '[roles.worker]\nmodels = ["box:q"]\n')
    FakeRunner(machine, caps=managed_caps()).poll()
    found = known(machine)
    assert found.fleet.place(found, REF, False, 1) == Elsewhere("beta")


RULES = BOX.partition("[roles.worker]")[0] + """[roles.worker]
models = ["claude:sonnet", "box:q"]
[model_rules.small]
when = "'small' in labels"
action = "replace"
models = ["box:q"]
roles = ["worker"]
[model_rules.retry]
when = "failures('box') > 0"
action = "replace"
models = ["claude:sonnet"]
roles = ["worker"]
"""


def ruled(machine):
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB + RULES)
    FakeRunner(machine, caps=managed_caps()).poll()
    found = known(machine)
    return found, found.engine(REPOSITORY), found.known[REF].ref


def test_roles_models_sees_labels_from_facts_store(machine):
    from dataclasses import replace
    found, engine, ref = ruled(machine)
    assert found.fleet.roles_models(engine, ref, found)["worker"] == ["claude:sonnet", "box:q"]
    task = replace(found.known[REF].facts.task, labels=("small",))
    found.known[REF].facts = replace(found.known[REF].facts, task=task)
    assert found.fleet.roles_models(engine, ref, found)["worker"] == ["box:q"]


def test_roles_models_failures_from_replica_journal(machine):
    from vataga.engine.journal import Journal
    found, engine, ref = ruled(machine)
    assert found.fleet.journal_entries(ref, REF) == []
    store.grant(machine.state, REF, "beta", found.fleet.term())
    assert found.fleet.journal_entries(ref, REF) == []
    entries = [{"started": "worker", "handle": "h1", "runs": "agent", "model": "box:q", "head": "h0", "role": "worker"},
               {"step": "worker", "result": "done", "head": "h0"}, {"step": "reviewer", "result": "no_go", "head": "h0"}]
    for entry in entries:
        Journal(REPOSITORY, ref.name(), replica.root_of(machine.state, "beta")).append(entry)
    assert found.fleet.roles_models(engine, ref, found)["worker"] == ["claude:sonnet"]


def test_journal_entries_without_lease_from_latest_journal(machine):
    from vataga.engine.journal import Journal
    found, engine, ref = ruled(machine)
    assert found.fleet.journal_entries(ref, REF) == []
    store.grant(machine.state, REF, "beta", found.fleet.term())
    Journal(REPOSITORY, ref.name(), replica.root_of(machine.state, "beta")).append({"step": "worker", "result": "done", "head": "h0"})
    store.drop_lease(machine.state, REF)
    assert store.leases(machine.state).get(REF) is None
    entries = found.fleet.journal_entries(ref, REF)
    assert [entry["step"] for entry in entries] == ["worker"]


def test_journal_entries_without_lease_picks_latest_and_settles_ties(machine):
    import json
    from vataga.engine.journal import Journal
    found, engine, ref = ruled(machine)
    own, beta = machine.state, replica.root_of(machine.state, "beta")

    def write(root, *steps):
        path = Journal(REPOSITORY, ref.name(), root).path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps({"step": step, "at": at}) + "\n" for step, at in steps))

    def steps():
        return [entry["step"] for entry in found.fleet.journal_entries(ref, REF)]

    write(own, ("own", "2026-01-01T10:00:00+00:00"))
    write(beta, ("beta", "2026-01-01T10:00:05+00:00"))
    assert steps() == ["beta"]
    write(own, ("own", "2026-01-01T10:00:00+00:00"), ("own2", "2026-01-01T10:00:09+00:00"))
    assert steps() == ["own", "own2"]
    same = "2026-01-01T10:00:09+00:00"
    write(beta, ("beta", same), ("beta2", same), ("beta3", same))   # equal seconds: the longer journal wins
    assert steps() == ["beta", "beta2", "beta3"]
    write(own, ("a", same), ("b", same), ("c", same))               # equal length too: the machine name decides, every call
    assert steps() == ["beta", "beta2", "beta3"] == steps()


def test_move_respects_label_rule(machine, monkeypatch):
    from dataclasses import replace
    from vataga.engine.fleet import placement
    found, engine, ref = ruled(machine)
    task = replace(found.known[REF].facts.task, labels=("small",))
    found.known[REF].facts = replace(found.known[REF].facts, task=task)
    seen = []
    monkeypatch.setattr(placement, "permitted_for", lambda loaded, hub, ref, roles, candidates=None: seen.append(roles) or [])
    status, body = found.fleet.move(found, engine, ref, "alpha", 0)
    assert status == 409 and seen[0]["worker"] == ["box:q"]


def move_setup(machine, monkeypatch, caps):
    from vataga.engine import refs
    machine.set('machines = ["alpha", "beta"]\non = ["alpha", "beta"]\n' + HUB)
    FakeRunner(machine, caps=caps).poll()
    found = known(machine)
    found.fleet.start(found)
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    engine = found.engine(REPOSITORY)
    monkeypatch.setattr(found.fleet, "roles_models", lambda engine, ref, daemon=None: {"reviewer": ["box:q"]})
    return found, engine, refs.parse(found.loaded, REF)


def test_move_refused_without_model_for_role(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, {**CAPS, "providers": {}})
    assert found.fleet.move(found, engine, ref, "beta", 0) == (409, {"error": "no model for role reviewer on beta"})
    assert holder(machine) == "alpha"


def test_move_refused_to_closed_model(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, managed_caps(open=False))
    assert found.fleet.move(found, engine, ref, "beta", 0) == (409, {"error": "no model for role reviewer on beta"})


def test_move_allowed_with_models(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, managed_caps())
    assert found.fleet.move(found, engine, ref, "beta", 0)[0] == 200
    assert holder(machine) == "beta"


def test_lost_options_skip_machine_without_model(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, {**CAPS, "providers": {}})
    lease = store.leases(machine.state)[REF]
    assert "move:beta" not in found.fleet.lost_options(found, lease, store.machines(machine.state))


def test_move_refused_to_joined_hub_without_candidate(machine, monkeypatch):
    from dataclasses import replace
    found, engine, ref = move_setup(machine, monkeypatch, managed_caps())
    beta = store.machines(machine.state)["beta"]
    store.save_machine(machine.state, replace(beta, hub=True))
    assert found.fleet.move(found, engine, ref, "beta", 0) == (409, {"error": "no model for role reviewer on beta"})
    assert holder(machine) == "alpha"


def test_move_to_unjoined_machine_reports_join_first(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, managed_caps())
    monkeypatch.setattr(found.fleet, "model_candidates", lambda engine, roles: [])
    machines = store.machines(machine.state)
    monkeypatch.setattr(store, "machines", lambda state: {name: value for name, value in machines.items() if name != "beta"})
    assert found.fleet.move(found, engine, ref, "beta", 0) == (409, {"error": "beta has not joined"})


def test_lost_options_offer_machine_with_open_model(machine, monkeypatch):
    found, engine, ref = move_setup(machine, monkeypatch, managed_caps())
    lease = store.leases(machine.state)[REF]
    assert "move:beta" in found.fleet.lost_options(found, lease, store.machines(machine.state))


def test_roles_models_sees_the_size_of_the_next_step(machine):
    from dataclasses import replace
    sized = '[model_rules.big]\nwhen = "size != \'s\'"\naction = "remove"\nmodels = ["box:q"]\n'
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB + RULES + sized)
    FakeRunner(machine, caps=managed_caps()).poll()
    found = known(machine)
    engine, ref = found.engine(REPOSITORY), found.known[REF].ref
    body = "A card.\n\n## Steps\n1. One\n   Green: t.py::test_1\n   Size: s\n2. Two\n   Green: t.py::test_2\n"
    task = replace(found.known[REF].facts.task, body=body, labels=("size/l",))
    found.known[REF].facts = replace(found.known[REF].facts, task=task)
    assert found.fleet.roles_models(engine, ref, found)["worker"] == ["claude:sonnet", "box:q"]


BY_SIZE = BOX.partition("[roles.worker]")[0] + """[roles.worker]
models = ["claude:sonnet"]
[model_rules.small]
when = "size == 's'"
action = "replace"
models = ["box:q"]
roles = ["worker"]
"""


def sized(machine, steps, passed=(), caps=None, labels=("size/l",)):
    """A hub placing a planned task on beta: `steps` are the sizes of the plan's steps ("" for none), `passed` the steps its journal records."""
    from dataclasses import replace
    from vataga.engine.journal import Journal
    from vataga.plan.domain import plan_of
    machine.set('machines = ["beta"]\non = ["beta"]\n' + HUB + BY_SIZE)
    FakeRunner(machine, caps=managed_caps() if caps is None else caps).poll()
    found = known(machine)
    body = "A card.\n\n## Steps\n" + "".join(f"{number}. Step\n   Green: t.py::test_{number}\n" + (f"   Size: {size}\n" if size else "")
                                            for number, size in enumerate(steps, 1))
    found.known[REF].facts = replace(found.known[REF].facts, task=replace(found.known[REF].facts.task, body=body, labels=labels))
    ref = found.known[REF].ref
    for number in passed:
        Journal(REPOSITORY, ref.name(), machine.state).append({"result": "passed", "data": {"plan": plan_of(body)[0].key, "plan_step": number, "commit": "c"}})
    return found, found.engine(REPOSITORY), ref


NO_SONNET = {**managed_caps(), "providers": {**managed_caps()["providers"], "claude": {"kind": "subscription", "models": ["opus", "haiku"], "account": "a"}}}


@pytest.mark.parametrize("caps", [CAPS, NO_SONNET])
def test_a_machine_needs_a_model_for_every_step_when_the_current_one_is_unknown(machine, caps):
    """A recorded passed step may be gone from the runner's branch (a restart), so either step may be next."""
    found, engine, ref = sized(machine, ["s", "m"], passed=[1], caps=caps)
    placed = found.fleet.place(found, REF, False, 1)
    assert isinstance(placed, Hold) and "beta no model for role worker" in placed.reason


def test_a_machine_with_a_model_for_every_step_is_chosen(machine):
    found, engine, ref = sized(machine, ["s", "m"], passed=[1])
    assert found.fleet.place(found, REF, False, 1) == Elsewhere("beta")


@pytest.mark.parametrize("caps", [CAPS, NO_SONNET])
def test_after_every_step_passed_the_whole_task_counts_too(machine, caps):
    """The whole task (size/l) is given once every step is done; a restart may bring the small step back."""
    found, engine, ref = sized(machine, ["s"], passed=[1], caps=caps)
    assert isinstance(found.fleet.place(found, REF, False, 1), Hold)


def test_with_no_passed_step_whole_task_counts_for_answers_and_excursions(machine):
    found, engine, ref = sized(machine, ["s", "m"], caps=NO_SONNET)
    assert isinstance(found.fleet.place(found, REF, False, 1), Hold)
