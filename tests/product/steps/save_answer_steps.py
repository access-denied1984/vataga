"""Steps of product/settings/save-answer.feature: `PUT /api/settings` and `PUT /api/machines/{m}/settings` called as functions on a machine
file in the scene's folder (no listener, no daemon); `scene` comes from conftest."""
import json
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import api, machine_file, settings
from vataga.engine.fleet import relay, routes

ROUTE = ("PUT", "/api/machines/{m}/settings")


def _server(scene, text=""):
    folder = scene.tmp
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "engine.toml").write_text(text)
    (folder / "state").mkdir(exist_ok=True)
    (folder / "state" / "providers.jsonl").write_text("")
    machine = folder / "machine.toml"
    scene.ctx = SimpleNamespace(
        daemon=SimpleNamespace(machine_file=machine, state=folder / "state", reload=lambda **k: None),
        loaded=settings.load(None, machine, shipped=shipped.DIR), events=SimpleNamespace(append=lambda *a: None))
    scene.found = None


def _write(scene, body, machine=None):
    if scene.ctx is None:
        _server(scene)
    version = machine_file.read(settings.engine_file(scene.ctx.daemon.machine_file))[1]
    headers = {":listener": api.LOCAL}
    if machine is None:
        scene.found = api.put_settings(scene.ctx, {}, headers, json.dumps({"version": version, **body}).encode())
    else:
        scene.found = routes.put_machine_settings(scene.ctx, {}, {**headers, ":name": machine}, json.dumps({"version": version, **body}).encode())
    assert scene.found[0] == 200, scene.found


def _answer(scene):
    return scene.found[1]


@given(parsers.parse("the machine's settings hold queue.parallel = {value:d}"))
def _holds(scene, value):
    _server(scene, f"[queue]\nparallel = {value}\n")


@given(parsers.parse('a hub machine "{name}"'))
def _hub(scene, name):
    _server(scene, f'[machine]\nname = "{name}"\n')


@given(parsers.parse('a hub machine "{hub}" and a runner "{runner}" whose version answers a write with the whole view'))
def _old_runner(scene, hub, runner, monkeypatch):
    _server(scene, f'[machine]\nname = "{hub}"\n')
    scene.whole = {"version": "v", "repository": None, "listener": "local", "editable": True, "sections": [], "tables": [],
                   "providers": [], "roles": []}
    monkeypatch.setattr(relay, "call", lambda server, name, kind, args: (200, scene.whole) if name == runner else (409, {}))


@when(parsers.parse("the owner saves {key} = {value} on machine \"{machine}\""))
def _save_on(scene, key, value, machine):
    _write(scene, {"set": {key: json.loads(value)}}, machine)


@when(parsers.parse("the owner saves {key} = {value}"))
def _save(scene, key, value):
    _write(scene, {"set": {key: json.loads(value)}})


@when(parsers.parse('the owner saves {key} = {value} and resets {reset}'))
def _save_and_reset(scene, key, value, reset):
    _write(scene, {"set": {key: json.loads(value)}, "reset": [reset]})


@when("the owner saves with no key set or reset")
def _save_nothing(scene):
    _write(scene, {})


def _named(scene):
    return {section["segments"][0] for section in _answer(scene)["sections"]}


@then(parsers.parse('the answer holds the section "{name}" and no other'))
def _only(scene, name):
    assert _named(scene) == {name}


@then(parsers.parse('the answer holds the sections "{first}" and "{second}" and no other'))
def _two(scene, first, second):
    assert _named(scene) == {first, second}


@then(parsers.parse("the answer's read is {read}"))
def _read(scene, read):
    assert _answer(scene)["read"] == json.loads(read)


@then(parsers.parse("the answer shows queue.parallel = {value:d} with the new version"))
def _shows(scene, value):
    found = _answer(scene)
    leaf = next(one for one in found["sections"] if one["path"] == "queue.parallel")
    assert leaf["value"] == value
    assert found["version"] == machine_file.read(settings.engine_file(scene.ctx.daemon.machine_file))[1]


@then("the answer holds no section and the version of the file")
def _none(scene):
    found = _answer(scene)
    assert found["sections"] == [] and found["tables"] == []
    assert found["version"] == machine_file.read(settings.engine_file(scene.ctx.daemon.machine_file))[1]


@then("the answer is less than 50 KB")
def _small(scene):
    assert len(json.dumps(_answer(scene))) < 50_000


@then("the answer holds the providers and the roles")
def _both(scene):
    assert "providers" in _answer(scene) and "roles" in _answer(scene)


@then("the answer holds the providers and not the roles")
def _providers_only(scene):
    assert "providers" in _answer(scene) and "roles" not in _answer(scene)


@then("the answer is the whole view the runner gave")
def _whole(scene):
    assert _answer(scene) == scene.whole
