"""Steps of the `@task-1421` scenarios of `step-failed.feature`: settings that do not load, at a start and at an update. The update uses the fake world of `tests/product/update_world.py`."""
import time

from pytest_bdd import given, then, when

from vataga.dispatch.application.ready import record_event
from vataga.engine import api_json
from tests.engine.test_daemon import Held, Machine
from tests.product.core_driver import CoreDriver, pull
from tests.product.steps.update_steps import world_of
from tests.product.update_world import git

#: an edge to a node the shipped workflow `task` does not have
BROKEN = '[repositories.alpha.workflows.task.edges."broken"]\nfrom = "worker"\nto = "nowhere"\n'
REFUSAL = "queue.parallel is not what this code takes"
REFUSING_CODE = {
    "vataga/shipped/__init__.py": "DIR = None\n",
    "vataga/engine/__init__.py": "",
    "vataga/engine/settings.py": f"def load(*args, **kwargs):\n    raise ValueError('{REFUSAL}')\n",
}


def notices(world, daemon):
    return [one for one in api_json.items(world.state, daemon.engines().get, daemon.facts().get, daemon.loaded) if one["qid"].split("@")[0].endswith("#0")]


@given("the workflow of the repository alpha does not load")
def _alpha_broken(scene, tmp_path):
    scene.machine = tmp_path / "machine.toml"
    scene.machine.write_text("")
    (tmp_path / "engine.toml").write_text(
        '[repositories.alpha]\nengine = "new"\ntracker = "fake:alpha"\n'
        '[repositories.beta]\nengine = "new"\ntracker = "fake:beta"\n' + BROKEN)
    scene.state = tmp_path / "state"


@when("the engine starts")
def _starts(scene, tmp_path):
    folder = tmp_path / "world"
    folder.mkdir()
    world, scene.pool = Machine(folder), Held()
    scene.pool.shutdown = lambda wait=True: None
    pull(tmp_path, "alpha", "beta")
    scene.started = CoreDriver(scene.machine, state=scene.state, connect=world.connect, step=world.step, pool=scene.pool)
    core = scene.started.core
    for number, repository in enumerate(("alpha", "beta"), 1):
        record_event(core.store, "retry", repository, f"{repository}#{number}", {}, time.time())
    core.dispatch(time.time())


@then("the tasks of the repository beta are stepped")
def _beta_stepped(scene):
    assert [args[1].text() for _, _, args in scene.pool.waiting] == ["beta#2"]


@then("the inbox holds a notice of alpha that names the problem")
def _notice_of_alpha(scene):
    found = scene.started
    items = api_json.items(scene.state, found.engines().get, found.facts().get, found.loaded)
    assert any(one["ref"] == "alpha#0" and one["kind"] == "notice" and "nowhere" in str(one) for one in items), items


@given("the next commit of the engine refuses the settings of the machine")
def _refusing_commit(scene):
    world = world_of(scene, ("alpha",))
    for name, text in REFUSING_CODE.items():
        path = world.remote.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git("add", "vataga", cwd=world.remote.work)


@when("the engine is to be updated")
def _to_be_updated(scene):
    world = scene.update
    world.move_code()


@then("the engine goes on with the commit it runs")
def _goes_on(scene):
    world = scene.update
    assert world.running.exit_code is None and world.daemon.moved_to is None
    assert world.remote.head() == world.remote.first


@then("the inbox holds a notice that names the problem")
def _notice_of_update(scene):
    found = notices(scene.update, scene.update.daemon)
    assert any(REFUSAL in str(one) for one in found), found
