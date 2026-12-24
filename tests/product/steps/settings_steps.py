"""Steps of the features that load the settings (the scheme check): a repository layer over the shipped settings, loaded as the engine does."""
import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import settings

NAME = "vataga"


def _layer(scene, text):
    folder = scene.tmp
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cfg" / "engine").mkdir(parents=True, exist_ok=True)
    (folder / "machine.toml").write_text(f'config_repo = "{folder / "cfg"}"\n')
    path = folder / "cfg" / "engine" / f"{NAME}.toml"
    path.write_text((path.read_text() if path.exists() else "") + text)


@given(parsers.parse('the settings hold an edge from the worker to the end "{end}" when the result of the worker is failed'))
def _failed_edge(scene, end):
    _layer(scene, f'[workflows.task.edges."worker: failed {end}"]\nfrom = "worker"\nto = "{end}"\nwhen = "result == \'failed\'"\n')


@given(parsers.parse('the repository sets questions.answered_by to "{who}"'))
def _answered_by(scene, who):
    _layer(scene, f'[repository_defaults.questions]\nanswered_by = "{who}"\n')


@given(parsers.parse('the machine\'s settings set hub.{key} = "{value}"'))
def _hub_setting(scene, key, value):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "machine.toml").write_text("")
    (scene.tmp / "engine.toml").write_text(f'[hub]\n{key} = "{value}"\n')


@when("the settings are loaded")
def _load(scene):
    folder = scene.tmp
    if not (folder / "machine.toml").exists():
        _layer(scene, "")
    try:
        scene.loaded = settings.load(NAME, machine_file=folder / "machine.toml", shipped=shipped.DIR)
        scene.refused = None
    except settings.SettingsError as error:
        scene.loaded, scene.refused = None, error


@then("they load without a problem")
def _loaded(scene):
    if scene.refused is not None:
        pytest.fail(str(scene.refused))
