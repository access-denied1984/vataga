"""Steps of the `@task-1421` scenarios of `step-failed.feature`: settings that do not load, at a start and at an update. The update uses the fake world of `tests/product/update_world.py`."""
from pytest_bdd import given, then, when

from vataga import shipped
from vataga.engine import api_json, daemon, settings
from vataga.engine.journal import Journal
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
def _starts(scene):
    results = {}
    for repository in ("alpha", "beta"):
        try:
            results[repository] = settings.load(repository, scene.machine, shipped=shipped.DIR, others_stop=True)
        except settings.SettingsError as error:
            results[repository] = None
            daemon.tell_unloaded(repository, scene.state, error, "daemon")
    scene.steppable = daemon.steppable_engines(results)


@then("the tasks of the repository beta are stepped")
def _beta_stepped(scene):
    assert set(scene.steppable) == {"beta"}


@then("the inbox holds a notice of alpha that names the problem")
def _notice_of_alpha(scene):
    found = Journal("alpha", 0, scene.state).read()
    assert len(found) == 1 and found[0]["token"] == daemon.UNLOADED_TOKEN
    assert "nowhere" in found[0]["reason"]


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
