"""The hub's take, renew and done, and the hub's own executor, over one store (#1297)."""
from dataclasses import asdict
from datetime import datetime, timezone

import pytest

from tests.dispatch.hub_world import HubWorld
from vataga.dispatch.adapters import front, hub as leasing
from vataga.dispatch.domain.lease import kept_for
from vataga.engine import ports, problems
from vataga.engine.fleet import loss, store as fleet_store
from vataga.engine.journal import Journal
from vataga.engine.writes import context, ledger as write_ledger, scopes
from vataga.intake.adapters.cached import read_into
from vataga.intake.domain.cache import Key
from vataga.intake.start import open_intake


def push(generation):
    return scopes.Op(id="id", repository="app", port="git", method="push", scopes=("branch:x",), generation=generation,
                     digest="digest", detail={})


@pytest.fixture
def world(tmp_path):
    found = HubWorld(tmp_path)
    yield found
    found.close()


def test_a_grant_carries_the_hubs_generation_and_raises_the_writers_fence(world):
    world.next_seq(5)
    world.ready(1)
    status, body = world.take()
    assert status == 200
    assert body == {"leases": [{"reference": "app#1", "generation": [1, "alpha", 5], "until": world.now + world.ttl,
                              "ttl": world.ttl}]}
    old = push((1, "alpha", 4))
    assert isinstance(write_ledger.admit(world.state, old, "app#1"), write_ledger.Refused)


def test_a_machine_being_lost_is_given_nothing(world):
    world.ready(1)
    fleet_store.folder(world.state).mkdir(parents=True, exist_ok=True)
    fleet_store.write(fleet_store.folder(world.state), loss.NAME, {"i1": {"machine": "beta", "state": "open"}})
    assert world.take() == (200, {"leases": []})
    fleet_store.write(fleet_store.folder(world.state), loss.NAME, {"i1": {"machine": "beta", "state": "done"}})
    assert len(world.take()[1]["leases"]) == 1


def test_a_runner_takes_no_more_than_its_free_slots(world):
    world.ready(1)
    world.ready(2)
    assert len(world.take(slots=1)[1]["leases"]) == 1
    assert world.take(slots=0)[1] == {"leases": []}


@pytest.mark.parametrize("on, repositories", [('["alpha"]', ("app",)), ('["alpha", "beta"]', ())],
                         ids=["not on", "no clone"])
def test_a_runner_that_may_not_run_the_repository_is_given_nothing(tmp_path, on, repositories):
    world = HubWorld(tmp_path, on=on)
    world.ready(1)
    assert world.take(repositories=repositories) == (200, {"leases": []})


def test_a_machine_takes_under_its_own_name_only(world):
    status, _ = world.post("take", "beta", executor={"machine": "gamma", "epoch": 1}, slots={}, capabilities={})
    assert status == 403


@pytest.mark.parametrize("body", [{}, {"executor": {"machine": "beta", "epoch": "1"}, "slots": {}},
                                  {"executor": {"machine": "beta", "epoch": 1}, "slots": {"app": "1"}}])
def test_a_malformed_take_is_refused(world, body):
    assert world.post("take", **body)[0] == 400


def test_a_later_epoch_takes_back_its_leases_at_once(world):
    world.ready(1)
    first = world.take(epoch=1)[1]["leases"]
    status, body = world.take(epoch=2, slots=0)
    assert status == 200 and [row["reference"] for row in body["leases"]] == [first[0]["reference"]]
    assert world.leases()["app#1"].executor.epoch == 2


def test_a_renewal_keeps_the_lease_and_a_wrong_generation_is_lost(world):
    world.ready(1)
    held = world.take()[1]["leases"][0]
    world.now += 10
    row = {"reference": "app#1", "generation": held["generation"]}
    assert world.renew([row]) == (200, {"renewed": [{"reference": "app#1", "until": world.now + world.ttl, "ttl": world.ttl}],
                                        "lost": []})
    assert world.renew([{**row, "generation": [1, "alpha", 999]}]) == (200, {"renewed": [], "lost": ["app#1"]})


def test_done_of_the_holder_releases_the_lease(world):
    world.ready(1)
    held = world.take()[1]["leases"][0]
    status, body = world.post("done", executor={"machine": "beta", "epoch": 1}, reference="app#1", generation=held["generation"],
                              outcome={"decision": "end"})
    assert (status, body) == (200, {"ok": True}) and world.leases() == {}


def test_done_of_another_generation_changes_nothing(world):
    world.ready(1)
    world.take()
    status, _ = world.post("done", executor={"machine": "beta", "epoch": 1}, reference="app#1", generation=[1, "alpha", 999],
                           outcome={"decision": "end"})
    assert status == 409 and list(world.leases()) == ["app#1"]


def test_a_runners_write_is_held_to_its_lease_of_a_pulled_task(world):
    from vataga.engine.fleet import routes
    world.ready(1)
    generation = tuple(world.take()[1]["leases"][0]["generation"])
    op = push(generation)
    assert routes.holds(world.server, "beta", op, "app#1")
    assert not routes.holds(world.server, "gamma", op, "app#1")


def test_the_hubs_core_writes_under_its_leases_generation(world):
    core = world.start_core()
    world.now += world.ttl + 1      # a store made just now grants nothing for a ttl
    world.ready(1)
    core.dispatch(world.now)
    assert context.generation_of("app#1") == world.leases()["app#1"].generation != context.NO_GENERATION
    assert context.generation_of("app#2") == context.NO_GENERATION


def test_the_hubs_core_takes_nothing_of_a_repository_it_is_not_on_for(tmp_path):
    world = HubWorld(tmp_path, on='["beta"]')
    core = world.start_core()
    world.now += world.ttl + 1
    world.ready(1)
    core.dispatch(world.now)
    assert world.leases() == {}
    world.close()


def test_a_runners_lease_that_expired_returns_its_task_to_the_hubs_executor(world):
    core = world.start_core()
    world.now += world.ttl + 1
    world.ready(1)
    old = tuple(world.take()[1]["leases"][0]["generation"])
    world.now += world.ttl + 1
    core.expire(world.now)
    core.dispatch(world.now)
    held = world.leases()["app#1"]
    assert held.executor.machine == "alpha" and held.generation > old
    assert isinstance(write_ledger.admit(world.state, push(old), "app#1"), write_ledger.Refused)


def test_a_runners_live_lease_is_not_returned(world):
    core = world.start_core()
    world.now += world.ttl + 1
    world.ready(1)
    world.take()
    world.now += world.ttl - 1
    core.expire(world.now)
    core.dispatch(world.now)
    assert world.leases()["app#1"].executor.machine == "beta"


@pytest.mark.parametrize("prefer, asker, free, kept", [
    (["beta"], "alpha", {"beta"}, "beta"),
    (["beta"], "beta", {"beta"}, None),
    (["beta"], "alpha", set(), None),
    (["beta", "gamma"], "gamma", {"beta"}, "beta"),
    (["beta", "gamma"], "beta", {"gamma"}, None),        # a machine further down holds nothing from one above it
    ([], "alpha", {"beta"}, None),
])
def test_a_task_is_kept_for_a_free_preferred_machine(prefer, asker, free, kept):
    assert kept_for(prefer, asker, free.__contains__) == kept


def test_a_runner_is_given_nothing_while_the_preferred_hub_has_a_free_slot(tmp_path):
    hub = HubWorld(tmp_path, extra='prefer = ["alpha"]\n')
    try:
        core = hub.start_core()
        hub.now += hub.ttl + 1
        hub.ready(1)
        assert hub.take()[1]["leases"] == []
        core.dispatch(hub.now)
        assert hub.leases()["app#1"].executor.machine == "alpha"
        hub.ready(2)                                    # the hub's one slot is taken: it holds nothing back
        assert [row["reference"] for row in hub.take()[1]["leases"]] == ["app#2"]
    finally:
        hub.close()


@pytest.mark.parametrize("extra, providers, why", [
    ("", {}, "beta no model for role "),
    ('[repositories.app.workflows.task]\nmachines = ["alpha"]\n', None, "alpha off"),        # beta is not permitted: only alpha is named
    ('[roles.worker]\nmachines = ["alpha"]\n', None, "alpha off"),
], ids=["no model", "workflow machines", "role machines"])
def test_a_runner_that_cannot_run_the_task_is_given_nothing_and_named(tmp_path, extra, providers, why):
    hub = HubWorld(tmp_path, on='["beta"]', extra=extra)
    try:
        hub.polled(**({} if providers is None else {"providers": providers}))
        core = hub.start_core()
        hub.now += hub.ttl + 1
        hub.ready(1)
        assert hub.take()[1]["leases"] == []
        core.dispatch(hub.now)
        hold = front.holds(hub.state, hub.loaded, ["app"], hub.now, "alpha")["app#1"].hold
        assert hold.startswith("no machine on for app: ") and why in hold
    finally:
        hub.close()


def test_the_reason_a_task_waits_goes_when_a_machine_can_run_it(tmp_path):
    hub = HubWorld(tmp_path, on='["beta"]')
    try:
        hub.polled(providers={})
        core = hub.start_core()
        hub.now += hub.ttl + 1
        hub.ready(1)
        core.dispatch(hub.now)
        hub.polled(slots_free=0)
        core.dispatch(hub.now)
        assert front.holds(hub.state, hub.loaded, ["app"], hub.now, "alpha")["app#1"].hold.endswith(": no free slot")
    finally:
        hub.close()


def test_a_preferred_machine_with_no_model_does_not_hold_the_task(tmp_path):
    hub = HubWorld(tmp_path, extra='prefer = ["beta"]\n')
    try:
        hub.polled(providers={})
        core = hub.start_core()
        hub.now += hub.ttl + 1
        hub.ready(1)
        core.dispatch(hub.now)
        assert hub.leases()["app#1"].executor.machine == "alpha"
    finally:
        hub.close()


def test_the_model_rules_of_a_runners_take_read_the_tasks_labels_from_the_cache(tmp_path):
    hub = HubWorld(tmp_path)
    try:
        hub.ready(1)
        intake = open_intake(front.core_file(hub.state), lambda: hub.now, lambda text: None)
        read_into(intake.store, "fake", None, Key("tracker", "task", (1,), "app"), ports.Task(1, "t", "open", None, labels=("big",)), hub.now)
        intake.store.close()
        assert list(leasing._listed(hub.state, "app#1")) == ["app#1"]
        assert leasing._listed(hub.state, "app#2") == {}
    finally:
        hub.close()


def test_a_grant_to_a_remote_writer_that_has_not_taken_the_fence_admits_no_older_write(tmp_path):
    """The fence of a remote writer is queued for its next poll; until then the hub refuses the older holder's requests itself."""
    world = HubWorld(tmp_path, extra='writer = "gamma"\n')
    try:
        world.ready(1)
        old = tuple(world.take()[1]["leases"][0]["generation"])
        world.now += world.ttl + 1
        core = world.start_core()
        world.now += world.ttl + 1
        core.expire(world.now)
        core.dispatch(world.now)
        assert world.leases()["app#1"].generation > old
        assert write_ledger.fence_of(world.state, "app", "app#1") > old
        status, body = world.post("write", op={**asdict(push(old)), "scopes": ["branch:x"], "generation": list(old)}, reference="app#1")
        assert (status, body) == (200, {"result": "refused", "reason": "superseded"})
    finally:
        world.close()


def waits_for_github(world, *numbers):
    """The hub's problem of a down service that the tasks of `numbers` wait for."""
    for number in numbers:
        problems.wait(world.state, "service:github", "service", "github", "502", f"app#{number}",
                      datetime.fromtimestamp(world.now, timezone.utc), 600)


def test_a_runner_is_given_one_of_the_tasks_that_wait_for_a_down_service(world):
    for number in (1, 2, 3):
        world.ready(number)
    waits_for_github(world, 1, 2)
    taken = [row["reference"] for row in world.take(slots=3)[1]["leases"]]
    assert sorted(taken) == ["app#1", "app#3"]
    assert [row["reference"] for row in world.take(slots=3)[1]["leases"]] == ["app#2"]


@pytest.mark.parametrize("decision, open_after", [("end", []), ("wait", ["service:github"])])
def test_a_runners_step_that_got_through_answers_the_service_of_the_hub(world, decision, open_after):
    world.ready(1)
    waits_for_github(world, 1)
    held = world.take()[1]["leases"][0]
    world.post("done", executor={"machine": "beta", "epoch": 1}, reference="app#1", generation=held["generation"],
               outcome={"decision": decision})
    assert [found.key for found in problems.open_problems(world.state)] == open_after


def test_a_runners_own_failure_leaves_without_answering_the_service(world):
    world.ready(1)
    waits_for_github(world, 1, 2)
    held = world.take()[1]["leases"][0]
    world.post("done", executor={"machine": "beta", "epoch": 1}, reference="app#1", generation=held["generation"],
               outcome={"decision": "ask", "own_failure": True})
    found = problems.open_problems(world.state)[0]
    assert found.waiting == ("app#2",)
    assert found.answered_at is None


@pytest.mark.parametrize("begun", [True, False], ids=["begun", "not begun"])
def test_the_hub_goes_on_with_a_task_begun_here_though_it_was_switched_off(tmp_path, begun):
    world = HubWorld(tmp_path, on='["beta"]')
    if begun:
        Journal("app", 1, world.state).append({"step": "worker", "result": "done", "head": "h0", "source": "role"})
    core = world.start_core()
    world.now += world.ttl + 1              # a store made anew grants nothing until the leases of an earlier one are over
    world.ready(1)
    with world.opened() as store:
        assert leasing.may_take(world.state, core.loaded, store, "alpha", "app#1") is begun
        assert not leasing.may_take(world.state, core.loaded, store, "gamma", "app#1")
    world.close()
