"""The core of a runner takes, renews and reports its leases with the hub (ADR 0015 decisions 8 and 10)."""
from dataclasses import replace

import pytest

from tests.dispatch.hub_world import HubWorld
from tests.dispatch.runner_world import RunnerWorld
from vataga.dispatch.domain.lease import Executor


def give_to_alpha(hub):
    """The task's lease went to another executor, under a newer generation."""
    with hub.opened() as store:
        with store.transaction() as tx:
            tx.put_lease(replace(tx.lease("app#1"), executor=Executor("alpha", 1), generation=(1, "alpha", 999)))


@pytest.fixture
def hub(tmp_path):
    found = HubWorld(tmp_path / "hub", on='["beta"]')
    found.polled()
    yield found
    found.close()


@pytest.fixture
def beta(hub, tmp_path):
    found = RunnerWorld(hub, tmp_path)
    yield found
    found.close()


def test_a_runner_takes_a_ready_task_from_the_hub_and_steps_it(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    assert beta.steps == ["app#1"]
    assert beta.holds()["app#1"].generation == hub.leases()["app#1"].generation


def test_a_step_that_releases_the_task_is_reported_to_the_hub(hub, beta):
    hub.ready(1)
    beta.turn()
    beta.turn(1)
    assert beta.steps == ["app#1"] and beta.holds() == {} and hub.leases() == {}


def test_a_report_the_hub_did_not_get_is_sent_again(hub, beta):
    hub.ready(1)
    beta.core.dispatch(hub.now)
    beta.reachable = False
    beta.turn(1)
    assert "app#1" in beta.holds() and "app#1" in hub.leases()
    beta.reachable = True
    beta.turn(1)
    assert beta.holds() == {} and hub.leases() == {} and beta.steps == ["app#1"]


def test_a_run_that_ends_is_stepped_under_the_same_lease(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    beta.turn(1)
    beta.agent.running.clear()
    beta.starts_run = False
    beta.turn(2)
    beta.turn(1)
    assert beta.steps == ["app#1", "app#1"] and hub.leases() == {}


def test_a_runner_without_the_hub_starts_no_step_after_its_lease(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    beta.turn(1)
    beta.reachable = False
    beta.turn(hub.ttl + 1)
    beta.agent.running.clear()
    beta.turn(2)
    assert beta.steps == ["app#1"]


def test_a_runner_whose_hub_answers_again_renews_and_steps(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    beta.turn(1)
    beta.reachable = False
    beta.turn(hub.ttl + 1)
    beta.agent.running.clear()
    beta.turn(2)
    assert beta.steps == ["app#1"]
    beta.reachable, beta.starts_run = True, False
    beta.turn(hub.ttl / 3 + 1)
    assert beta.steps == ["app#1", "app#1"]


def test_a_lost_lease_stops_the_runs_and_writes_nothing(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    before = beta.journal().read()
    give_to_alpha(hub)
    beta.turn(hub.ttl / 3 + 1)
    assert beta.agent.stopped == ["run-1"] and beta.holds() == {}
    assert beta.journal().read() == before


def test_a_runner_reads_no_source_by_itself(hub, beta):
    beta.turn()
    assert beta.core.passing == {} and beta.core.next_pass == {}
    assert ("close newer", "app") not in beta.core.job_due


@pytest.fixture
def short_hub(tmp_path):
    """A hub whose `lease.ttl` is shorter than its runner's own."""
    found = HubWorld(tmp_path / "hub", on='["beta"]', extra="[lease]\nttl = 30\n")
    found.polled()
    yield found
    found.close()


@pytest.fixture
def short_beta(short_hub, tmp_path):
    found = RunnerWorld(short_hub, tmp_path)
    assert found.core.store.ttl > short_hub.ttl
    yield found
    found.close()


def test_a_runners_lease_lasts_as_long_as_the_hubs(short_hub, short_beta):
    short_hub.ready(1)
    short_beta.starts_run = True
    short_beta.turn()
    assert short_beta.holds()["app#1"].until == short_hub.leases()["app#1"].until


def test_a_renewed_lease_lasts_as_long_as_the_hubs(short_hub, short_beta):
    short_hub.ready(1)
    short_beta.starts_run = True
    short_beta.turn()
    taken = short_hub.leases()["app#1"].until
    short_beta.turn(short_hub.ttl / 3)          # renewed by the hub's ttl, not the runner's own
    assert short_hub.leases()["app#1"].until > taken
    assert short_beta.holds()["app#1"].until == short_hub.leases()["app#1"].until


def test_a_runner_without_the_hub_starts_no_step_after_the_hubs_expiry(short_hub, short_beta):
    short_hub.ready(1)
    short_beta.starts_run = True
    short_beta.turn()
    short_beta.turn(1)
    short_beta.reachable = False
    short_beta.turn(short_hub.ttl)
    short_beta.agent.running.clear()
    short_beta.turn(2)
    assert short_beta.steps == ["app#1"]


@pytest.mark.parametrize("later", [1, 200])     # before and after the lease's end
def test_a_restarted_runner_does_not_extend_its_lease_by_itself(hub, beta, later):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    until = beta.holds()["app#1"].until
    beta.close()
    hub.now += later
    beta.reachable = False
    beta.start()
    lease = beta.holds()["app#1"]
    assert lease.until == until and lease.executor == beta.core.executor


def test_a_restarted_runner_without_the_hub_starts_no_step_after_its_lease(hub, beta):
    hub.ready(1)
    beta.starts_run = True
    beta.turn()
    beta.close()
    hub.now += hub.ttl + 1
    beta.reachable = False
    beta.agent.running.clear()
    beta.start()
    beta.turn(2)
    beta.turn(2)
    assert beta.steps == ["app#1"]
