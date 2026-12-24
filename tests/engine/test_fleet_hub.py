"""The hub machine places the tasks of the repositories only it runs on itself: no lease, no runner."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine import api_json, fleet
from tests.engine import held_leases
from vataga.engine.fleet import placement, replica, store
from vataga.engine.fleet.hub import Hub
from vataga.engine.fleet.ports import Here, Hold
from vataga.engine.journal import Journal
from vataga.engine.writes import context, ledger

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


@pytest.mark.parametrize("url, port, kind", [("", 0, "solo"), ("", 5, "hub"), ("https://hub.example", 0, "runner"),
                                             ("https://hub.example", 5, "runner")])
def test_kind_of_a_machine(url, port, kind):
    loaded = SimpleNamespace(value={"hub.url": url, "hub.port": port}.get)
    assert fleet.kind(loaded) == kind


def test_a_queued_task_is_stepped_on_the_hub_and_leased_to_nobody(machine):
    machine.tracker.add(1)
    found = machine.daemon()
    assert isinstance(found.fleet, Hub)
    found.tick()
    assert machine.calls == [1] and found.fleet.holder(REF) is None


def test_no_free_slot_holds_and_grants_nothing(machine):
    found = known(machine)
    placed = found.fleet.place(found, REF, False, 0)
    assert isinstance(placed, Hold) and "alpha no free slot" in placed.reason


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


def test_the_hub_discovers_and_notifies(machine):
    found = machine.daemon()
    assert found.fleet.discovers(REPOSITORY) and found.fleet.notifies()


def test_start_makes_its_row_and_term(machine):
    found = machine.daemon()
    found.fleet.start(found)
    assert store.machines(machine.state)["alpha"].hub
    assert store.term(machine.state) == (1, "alpha")


def test_start_keeps_the_term_it_finds(machine):
    store.set_term(machine.state, 4, "gamma", "https://gamma.example")
    found = machine.daemon()
    found.fleet.start(found)
    assert store.term(machine.state) == (4, "gamma")


def test_the_holder_of_a_pulled_task_is_the_machine_of_its_lease(machine):
    machine.set('core = "pull"\n' + HUB)
    hub = machine.daemon().fleet
    assert hub.holder(REF) is None and hub.here(REF) and hub.root_of(REF) is None
    held_leases.hold(machine.state, REF, "beta")
    assert hub.holder(REF) == "beta" and not hub.here(REF) and hub.root_of(REF) == replica.root_of(machine.state, "beta")
    held_leases.hold(machine.state, REF, "alpha")
    assert hub.here(REF) and hub.root_of(REF) is None


def test_the_hubs_daemon_writes_above_every_grant_and_at_a_fence_recorded_for_the_task(machine):
    hub = machine.daemon().fleet
    earlier = (*hub.term(), store.next_seq(machine.state))
    found = hub.generation(REF)
    assert found > earlier and hub.generation(f"{REPOSITORY}#2") == found
    assert found != context.NO_GENERATION
    fence = (found[0], found[1], found[2] + 5)          # what a lease of an earlier release, or of the core, left
    ledger.fence(machine.state, REPOSITORY, REF, fence)
    assert hub.generation(REF) == fence and hub.generation(f"{REPOSITORY}#2") == found


def test_the_hubs_daemon_writes_a_pulled_task_only_at_the_generation_of_its_own_lease(machine):
    machine.set('core = "pull"\n' + HUB)
    hub = machine.daemon().fleet
    assert hub.generation(REF) == context.NO_GENERATION
    theirs = held_leases.hold(machine.state, REF, "beta")
    ledger.fence(machine.state, REPOSITORY, REF, theirs)
    assert hub.generation(REF) == context.NO_GENERATION           # not beta's: the writer refuses it
    mine = held_leases.hold(machine.state, REF, "alpha", seq=2)
    assert hub.generation(REF) == mine


# the runners as the hub knows them from their polls, for the take of a pulled repository

CAPS = {"repositories": [REPOSITORY], "providers": {"claude": {"kind": "subscription", "models": ["sonnet"], "account": "a"}, "codex": {"kind": "subscription", "models": ["terra"], "account": "b"}}, "local": {}, "agents": []}


class FakeRunner:
    """A runner that speaks the poll: it heartbeats through `channel.heartbeat`."""

    def __init__(self, machine, name="beta", caps=None, slots=1):
        self.state, self.name, self.loaded = machine.state, name, machine.daemon().loaded
        self.caps, self.slots = CAPS if caps is None else caps, slots
        store.save_machine(self.state, store.Machine(name, "synthetic", store.now_text(), None))

    def poll(self, problems=()):
        from vataga.engine.fleet import channel
        channel.heartbeat(self.state, self.name, "synthetic", {"slots_free": self.slots, "slots_total": 1, "capabilities": self.caps,
                                                               "problems": list(problems)},
                          datetime.now(timezone.utc))


def runner_machine(tmp_path, monkeypatch, extra='machines = ["alpha", "beta"]\non = ["alpha", "beta"]\n'):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path, extra + HUB)
    return found


def test_an_exclusive_repository_stays_local(machine):
    machine.set('machines = ["alpha"]\non = ["alpha"]\n' + HUB)
    FakeRunner(machine).poll()
    machine.tracker.add(1)
    machine.daemon().tick()
    assert machine.calls == [1] and store.pending(machine.state, "beta") == []


def test_the_task_and_queue_rows_show_the_last_hold_reason(machine):
    from vataga.engine import api
    machine.set('machines = ["beta"]\n' + HUB)
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    server = SimpleNamespace(daemon=found, loaded=found.loaded)
    row = next(one for one in api.listed_rows(server) if one.reference == REF)
    assert "beta offline" in api_json.task(row)["hold"]
    queued = api.get_queue(server, {}, {}, b"")[1]["tasks"]
    assert "beta offline" in next(one for one in queued if one["ref"] == REF)["hold"]
    found.fleet_waits.clear()
    assert api.get_queue(server, {}, {}, b"")[1]["tasks"][0]["hold"] == ""


# a runner's managed provider: the hub offers its model by the runner's own verdict (C14)

BOX = '[providers.box]\nagent = "hermes"\nkind = "local"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/m/q.gguf"\nwindow = 4096\n[roles.worker]\nmodels = ["box:q"]\n'


def managed_caps(**fields):
    entry = {"runtime": "system", "state": "stopped", "open": True, "reason": None, "reopens": None, "paused_until": None,
             "at": "2026-01-01T00:00:00+00:00", **fields}
    return {**CAPS, "providers": {**CAPS["providers"], "box": {"kind": "local", "models": ["q"], "account": None}}, "local": {"box": entry}}


def lacking(found, reference=REF):
    """The first role of the task the runner beta has no model for, None when it has one for each."""
    engine, ref = found.engine(REPOSITORY), found.known[reference].ref
    [beta] = found.fleet.runners()
    return placement.missing_role(found.fleet.roles_models(engine, ref, found), beta.models)


def lacking_on_runner(machine, **fields):
    machine.set('machines = ["alpha", "beta"]\n' + HUB + BOX)
    FakeRunner(machine, caps=managed_caps(**fields)).poll()
    return lacking(known(machine))


@pytest.mark.parametrize("state", ["stopped", "ready"])
def test_place_offers_open_runner_model(machine, state):
    assert lacking_on_runner(machine, state=state) is None


@pytest.mark.parametrize("fields", [
    {"open": False, "reason": "paused by the owner always", "paused_until": "always"},
    {"open": False, "reason": "the server does not answer /health", "state": "failed"},
    {"open": False, "reason": "start failed: out of memory", "reopens": "2026-01-01T00:05:00+00:00"},
])
def test_place_skips_a_closed_runner_model(machine, fields):
    assert lacking_on_runner(machine, **fields) == "worker"


def test_place_skips_paused_runner_model(machine):
    assert lacking_on_runner(machine, open=False, state="ready", reason="paused by the owner always", paused_until="always") == "worker"


def test_place_skips_failed_runner_model(machine):
    assert lacking_on_runner(machine, open=False, state="failed", reason="model file not found: /m/q.gguf") == "worker"


def test_place_skips_runner_model_in_retry_after(machine):
    assert lacking_on_runner(machine, open=False, reason="start failed: x", reopens="2099-01-01T00:00:00+00:00") == "worker"


def test_here_offers_only_local_providers(machine, monkeypatch):
    """A model of a provider the hub does not declare is the runner's alone: the hub is no candidate for it."""
    machine.set('machines = ["alpha"]\n' + HUB)
    found = known(machine)
    monkeypatch.setattr(found.fleet, "roles_models", lambda engine, ref, daemon=None: {"worker": ["claude:sonnet", "box:q"]})
    given = []
    monkeypatch.setattr(placement, "choose", lambda loaded, hub, ref, roles, candidates: given.extend(candidates) or Hold("x"))
    found.fleet.place(found, REF, False, 1)
    [here] = [c for c in given if c.name == "alpha"]
    assert here.models == frozenset({"claude:sonnet"})


def test_hub_place_not_held_by_runner_provider(machine):
    """A role naming a provider only a runner declares is no `SettingsError` on the hub: the runner has the model."""
    from vataga.engine.fleet import known as providers_known
    providers_known.write(machine.machine.parent, {"box": {"kind": "local", "models": ["q"], "machines": ["beta"]}})
    machine.set('machines = ["alpha", "beta"]\n' + HUB + '[roles.worker]\nmodels = ["box:q"]\n')
    FakeRunner(machine, caps=managed_caps()).poll()
    assert lacking(known(machine)) is None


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
    machine.set('machines = ["alpha", "beta"]\n' + HUB + RULES)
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


def test_roles_models_failures_from_replica_journal(machine, monkeypatch):
    from vataga.engine.journal import Journal
    found, engine, ref = ruled(machine)
    assert found.fleet.journal_entries(ref, REF) == []
    monkeypatch.setattr(found.fleet, "holder", lambda reference: "beta")
    held_leases.hold(machine.state, REF, "beta")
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
    held_leases.hold(machine.state, REF, "beta")
    Journal(REPOSITORY, ref.name(), replica.root_of(machine.state, "beta")).append({"step": "worker", "result": "done", "head": "h0"})
    held_leases.drop(machine.state, REF)
    assert found.fleet.holder(REF) is None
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


def test_roles_models_sees_the_size_of_the_next_step(machine):
    from dataclasses import replace
    sized = '[model_rules.big]\nwhen = "size != \'s\'"\naction = "remove"\nmodels = ["box:q"]\n'
    machine.set('machines = ["alpha", "beta"]\n' + HUB + RULES + sized)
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
    machine.set('machines = ["alpha", "beta"]\n' + HUB + BY_SIZE)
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
    assert lacking(found) == "worker"


def test_a_machine_with_a_model_for_every_step_is_chosen(machine):
    found, engine, ref = sized(machine, ["s", "m"], passed=[1])
    assert lacking(found) is None


@pytest.mark.parametrize("caps", [CAPS, NO_SONNET])
def test_after_every_step_passed_the_whole_task_counts_too(machine, caps):
    """The whole task (size/l) is given once every step is done; a restart may bring the small step back."""
    found, engine, ref = sized(machine, ["s"], passed=[1], caps=caps)
    assert lacking(found) == "worker"


def test_with_no_passed_step_whole_task_counts_for_answers_and_excursions(machine):
    found, engine, ref = sized(machine, ["s", "m"], caps=NO_SONNET)
    assert lacking(found) == "worker"


# the problems the runners report with their polls (ADR 0024)

def problem_row(machine, **fields):
    since = datetime.fromtimestamp(machine.time, timezone.utc).isoformat()
    return {"key": "service:claude", "kind": "service", "name": "claude", "reason": "the login is refused: 401",
            "since": since, "waiting": [REF], "repair": None, **fields}


def answered_problems(found):
    from vataga.engine import api
    status, rows = api.ROUTES[("GET", "/api/problems")](SimpleNamespace(daemon=found), {}, {}, b"")
    assert status == 200
    return rows


def turned(found):
    """The part of a hub's turn that takes the reports of its runners and shows the problems."""
    found.show_problems()
    return answered_problems(found)


def test_a_problem_of_a_runner_is_answered_by_the_hub(machine):
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine)])

    assert turned(found) == [problem_row(machine)]


def test_a_service_account_is_one_row_for_all_machines_and_the_other_kinds_name_their_machine(machine):
    found = machine.daemon()
    other = f"{REPOSITORY}#2"
    disk = problem_row(machine, key="disk", kind="machine", name="disk", reason="full", waiting=[])
    FakeRunner(machine).poll([problem_row(machine), disk | {"waiting": [REF]}])
    FakeRunner(machine, "gamma").poll([problem_row(machine, waiting=[other])])

    rows = turned(found)

    assert [(row["name"], row["waiting"]) for row in rows] == [("disk on beta", [REF]), ("claude", [REF, other])]


def test_the_hub_applies_its_show_to_a_problem_of_a_runner(machine):
    machine.set(HUB + '[sources.default]\nshow_login = { queue = 60 }\n')
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine)])
    assert turned(found) == []

    machine.time += 60

    assert [row["name"] for row in turned(found)] == ["claude"]


def test_a_runner_that_went_offline_reports_no_problem(machine):
    from vataga.engine.fleet import channel
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine)])
    assert turned(found)

    channel.SEEN["beta"] -= 100000

    assert turned(found) == []


def test_a_task_another_machine_holds_waits_for_no_runner_any_more(machine):
    machine.set('core = "pull"\n' + HUB)
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine)])
    assert turned(found)

    held_leases.hold(machine.state, REF, "gamma")

    assert turned(found) == []


def test_a_task_another_machine_ran_later_waits_for_no_runner_any_more(machine):
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine)])
    journal = Journal(REPOSITORY, 1, replica.root_of(machine.state, "beta"))
    journal.path.parent.mkdir(parents=True)
    journal.path.write_text('{"waiting": "work", "at": "2026-01-01T00:00:00+00:00"}\n')
    assert turned(found)

    machine.journal(1).path.parent.mkdir(parents=True, exist_ok=True)
    machine.journal(1).path.write_text('{"step": "work", "at": "2026-01-02T00:00:00+00:00"}\n')

    assert turned(found) == []


@pytest.mark.parametrize("row", [None, "x", {}, {"key": 1}, {"since": "no time"}, {"since": "2026-01-01T00:00:00"},
                                 {"waiting": "x"}, {"waiting": [1]}, {"repair": 1}])
def test_a_report_that_is_no_problem_is_left_out(machine, row):
    found = machine.daemon()
    FakeRunner(machine).poll([problem_row(machine, **row) if isinstance(row, dict) and row else row, problem_row(machine, key="service:other")])

    assert [one["key"] for one in turned(found)] == ["service:other"]


def test_settings_that_do_not_load_on_a_runner_are_a_row_of_the_inbox_and_anew_after_they_load(machine):
    from vataga.engine import inbox
    found = machine.daemon()
    broken = problem_row(machine, key=f"settings:{REPOSITORY}", kind="settings", name=REPOSITORY, reason="no such key", waiting=[])
    beta = FakeRunner(machine)
    beta.poll([broken])
    assert [row["name"] for row in turned(found)] == [f"{REPOSITORY} on beta"]
    [item] = inbox.problem_items(machine.state, "inbox")
    assert item.reference == f"{REPOSITORY}#0"
    beta.poll([])
    assert turned(found) == []

    machine.time += 1
    beta.poll([broken | {"since": datetime.fromtimestamp(machine.time, timezone.utc).isoformat()}])

    [row] = turned(found)
    assert row["since"] == datetime.fromtimestamp(machine.time, timezone.utc).isoformat()
