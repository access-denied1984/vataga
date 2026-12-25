"""Steps of the `@task-1297` scenarios of `product/dispatch/lease.feature` that need the runner: beta's core over the hub's routes (`RunnerWorld`)."""
import subprocess
from types import SimpleNamespace

import pytest
from pytest_bdd import given, then, when

from tests.dispatch.runner_world import Held, RunnerWorld
from vataga.engine import inbox
from vataga.engine.adapters.git import GitAdapter
from vataga.engine.journal import Journal
from vataga.engine.writes import context, gate, ledger

BRANCH = "task/1"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Branch:
    """The remote branch of task 1 and each machine's clone of it."""

    def __init__(self, root):
        self.origin = root / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        self.folders = {name: root / f"clone-{name}" for name in ("alpha", "beta")}
        for folder in self.folders.values():
            subprocess.run(["git", "clone", "-q", str(self.origin), str(folder)], check=True, capture_output=True)
        git(self.folders["beta"], "switch", "-q", "-c", BRANCH)

    def head(self):
        return git(self.origin, "rev-parse", f"refs/heads/{BRANCH}")

    def commit(self, name):
        git(self.folders[name], "commit", "-q", "--allow-empty", "-m", f"work of {name}")

    def continue_on(self, name):
        git(self.folders[name], "fetch", "-q")
        git(self.folders[name], "switch", "-q", BRANCH)

    def push(self, hub, name, generation, expected):
        """A push of `name`'s clone under `generation`, through the gate of the hub's write ledger."""
        adapter = GitAdapter(self.folders[name], "main", self.folders[name].parent, "origin", "t{number}")
        engine = gate.protect(SimpleNamespace(repository="app", git=adapter, tracker=None, host=None), gate.LocalWriter(hub.state))
        with context.using("app#1", generation, f"push of {name}"):
            engine.git.push(str(self.folders[name]), expected)


@pytest.fixture
def beta(pulled_hub, scene):
    """beta's core, built by the step that needs it; its pool holds each step until the test finishes it."""
    made = []

    def build(pool=None):
        if not made:
            pulled_hub.polled()
            made.append(RunnerWorld(pulled_hub, scene.tmp, pool=pool))
        return made[0]
    yield build
    for found in made:
        found.close()


def beta_steps_task(pulled_hub, beta, running=True, pool=None):
    """Task 1 is ready, beta takes and steps it, its worker goes on."""
    runner = beta(pool)
    pulled_hub.ready(1)
    runner.starts_run = running
    runner.turn()
    if pool is None:
        runner.turn(1)
    assert runner.steps == ([] if pool else ["app#1"])
    return runner


@given("beta holds the lease of task 1 and pushed its branch")
def _pushed(pulled_hub, beta, scene):
    runner = beta_steps_task(pulled_hub, beta)
    scene.branch = Branch(scene.tmp)
    scene.branch.commit("beta")
    scene.branch.push(pulled_hub, "beta", runner.holds()["app#1"].generation, None)
    scene.pushed = scene.branch.head()


def hub_core(pulled_hub):
    """The hub's core, started when a step first needs it."""
    if not pulled_hub.cores:
        pulled_hub.core = pulled_hub.start_core()
    return pulled_hub.core


@when("beta goes away for longer than the lease's ttl")
def _gone(pulled_hub):
    core = hub_core(pulled_hub)
    pulled_hub.now += pulled_hub.ttl + 1
    core.expire(pulled_hub.now)


@then("task 1 is ready again")
def _ready_again(pulled_hub):
    with pulled_hub.opened() as store:
        assert [(item.reference, item.reason) for item in store.ready(pulled_hub.now)] == [("app#1", "lease lost")]


@then("alpha takes task 1 and continues it from its pushed branch")
def _alpha_continues(pulled_hub, scene):
    pulled_hub.core.dispatch(pulled_hub.now)
    assert pulled_hub.leases()["app#1"].executor.machine == "alpha" and "app#1" in pulled_hub.core.flights
    scene.branch.continue_on("alpha")
    assert git(scene.branch.folders["alpha"], "rev-parse", "HEAD") == scene.pushed


@then("the inbox holds no question of task 1")
def _no_question(pulled_hub):
    for number in (0, 1):
        assert inbox.open_asks(Journal("app", number, pulled_hub.state).read()) == []


@given("beta held the lease of task 1 and its worker runs on beta")
def _worker_runs(pulled_hub, beta, scene):
    runner = beta_steps_task(pulled_hub, beta)
    scene.journal = runner.journal().read()
    assert runner.agent.running == {"run-1"}


@given("alpha took task 1 after the lease expired")
def _alpha_took(pulled_hub):
    _gone(pulled_hub)
    pulled_hub.core.dispatch(pulled_hub.now)
    assert pulled_hub.leases()["app#1"].executor.machine == "alpha"


@when("beta can reach the hub again and renews its leases")
def _renews(pulled_hub, beta, scene):
    runner, post = beta(), beta().core.remote
    scene.renewals = []

    def recorded(what, body):
        answer = post(what, body)
        if what == "renew":
            scene.renewals.append(answer)
        return answer
    runner.core.remote = recorded
    runner.turn()
    runner.turn(1)


@then("beta is told it lost task 1")
def _lost(request, scene):
    if request.node.get_closest_marker("task-1297"):
        assert [answer["lost"] for _, answer in scene.renewals] == [["app#1"]]
        return
    from tests.product.steps import lease_steps      # the same words over the use case (@task-1290)
    lease_steps._told_lost(request.getfixturevalue("lease_world"))


@then("the worker of task 1 on beta is stopped")
def _stopped(beta):
    assert beta().agent.stopped == ["run-1"] and beta().holds() == {}


@then("beta writes nothing in the journal of task 1")
def _no_writes(beta, scene):
    assert beta().journal().read() == scene.journal


@given("alpha took task 1 after the lease of beta expired")
def _alpha_after_beta(pulled_hub, scene):
    pulled_hub.polled()
    hub_core(pulled_hub)
    pulled_hub.now += pulled_hub.ttl + 1
    pulled_hub.ready(1)
    scene.old = tuple(pulled_hub.take()[1]["leases"][0]["generation"])
    scene.branch = Branch(scene.tmp)
    scene.branch.commit("beta")
    scene.branch.push(pulled_hub, "beta", scene.old, None)
    scene.pushed = scene.branch.head()
    _alpha_took(pulled_hub)
    scene.branch.continue_on("alpha")
    scene.branch.commit("alpha")
    scene.branch.push(pulled_hub, "alpha", pulled_hub.leases()["app#1"].generation, scene.pushed)
    scene.left = scene.branch.head()


@when("beta's step of task 1 pushes its branch")
def _late_push(pulled_hub, scene):
    scene.branch.commit("beta")
    with pytest.raises(gate.WriteRefused) as refused:
        scene.branch.push(pulled_hub, "beta", scene.old, scene.pushed)
    scene.refused = str(refused.value)


@then("the writer refuses the push as superseded")
def _superseded(scene):
    assert scene.refused.startswith("superseded by")


@then("the remote branch of task 1 is as alpha left it")
def _as_left(scene):
    assert scene.branch.head() == scene.left


@given("the hub alpha and the runner beta are on for the repository app")
def _on_app(pulled_hub):
    pulled_hub.core = pulled_hub.start_core()
    pulled_hub.now += pulled_hub.ttl + 1


@given('the settings of app say core = "pull"')
def _pulled(pulled_hub, beta):
    for loaded in (pulled_hub.loaded, beta().core.loaded):
        assert loaded.value("repositories.app.core") == "pull"


@given("the hub and the runner beta are on for the repository app, whose settings do not say core")
def _app_says_nothing(pulled_hub, scene):
    assert "core =" not in pulled_hub.machine.parent.joinpath("engine.toml").read_text()
    scene.tmp = pulled_hub.machine.parent      # the settings the hub loads
    _on_app(pulled_hub)


@then("a write of beta for task 1 is admitted")
def _admitted(pulled_hub, beta, scene):
    scene.branch = Branch(scene.tmp)
    scene.branch.commit("beta")
    scene.branch.push(pulled_hub, "beta", beta().holds()["app#1"].generation, None)
    assert scene.branch.head() and tuple(ledger.fence_of(pulled_hub.state, "app", "app#1")) == pulled_hub.leases()["app#1"].generation


@when("task 1 of app is ready and only beta has a free slot")
def _only_beta(pulled_hub, beta):
    pulled_hub.ready(1)
    beta().starts_run = True
    beta().turn()       # the hub's core does not ask: it has no slot to give
    beta().turn(1)


@then("beta holds the lease of task 1 and steps it")
def _beta_steps(pulled_hub, beta):
    assert beta().steps == ["app#1"] and pulled_hub.take()[1]["leases"] == []


@then("the writer of app has raised its fence to the lease's generation")
def _fenced(pulled_hub, beta):
    generation = ledger.fence_of(pulled_hub.state, "app", "app#1")
    assert tuple(generation) == pulled_hub.leases()["app#1"].generation


@given("beta holds the lease of task 1 and a step of task 1 is in flight")
def _in_flight(pulled_hub, beta):
    pool = Held()
    runner = beta_steps_task(pulled_hub, beta, pool=pool)
    runner.pool = pool
    assert list(runner.core.flights) == ["app#1"]


@when("the hub cannot be reached")
def _cannot(beta):
    beta().reachable = False


@then("the step of task 1 ends")
def _ends(beta):
    beta().pool.finish()
    beta().turn(1)
    assert beta().steps == ["app#1"] and beta().core.flights == {}


@then("beta starts no step of task 1 after the lease's until")
def _no_step(pulled_hub, beta):
    runner = beta()
    runner.agent.running.add("run-1")
    runner.core.dropped.clear()
    runner.turn(pulled_hub.ttl + 1)
    runner.core.run_is_over("app#1", pulled_hub.now)       # something to step, past the lease
    runner.turn(1)
    runner.pool.finish()
    assert runner.steps == ["app#1"] and runner.core.flights == {}


@then("the worker of task 1 on beta still runs")
def _still_runs(beta):
    assert beta().agent.running == {"run-1"} and beta().agent.stopped == []


@given("beta could not reach the hub for longer than the lease's ttl")
def _was_cut(pulled_hub, beta):
    runner = beta_steps_task(pulled_hub, beta)
    runner.reachable = False
    runner.turn(pulled_hub.ttl + 1)
    runner.agent.running.clear()       # its run ends meanwhile: a step is due
    runner.turn(2)
    assert runner.steps == ["app#1"]


@given("nobody took task 1 meanwhile")
def _nobody(pulled_hub):
    assert pulled_hub.leases()["app#1"].executor.machine == "beta"


@when("the hub answers again")
def _again(pulled_hub, beta):
    beta().reachable, beta().starts_run = True, False
    beta().turn(pulled_hub.ttl / 3 + 1)


@then("beta renews the lease of task 1 and steps it")
def _renewed(beta):
    assert beta().steps == ["app#1", "app#1"]
