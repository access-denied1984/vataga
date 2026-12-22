"""Steps of the architecture features: a scratch package `app` with the contexts file that lists it, then the boundary check."""
import re

from pytest_bdd import given, parsers, then, when

from tests.product import boundaries

ROOT = "app"


def plan_of(scene):
    if scene.boundary is None:
        scene.boundary = {"modules": [], "legacy": [], "imports": []}
    return scene.boundary


def touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def layer_path(scene, name, layer):
    return scene.tmp / ROOT / name / layer


@given(parsers.re(r'the contexts list the modules? (?P<names>"\w+"(?: and "\w+")*)(?: and the legacy module "(?P<legacy>\w+)")?'))
def _contexts(scene, names, legacy):
    plan = plan_of(scene)
    plan["modules"] += [name.strip('"') for name in names.split(" and ")]
    plan["legacy"] += [legacy] if legacy else []


def import_line(target):
    return f"import {ROOT}.{target}\n"


@given(parsers.parse('"{importer}" imports the domain of "{target}"'))
def _imports_domain(scene, importer, target):
    plan_of(scene)["imports"].append((importer, "application", f"{target}.domain"))


@given(parsers.parse('"{importer}" imports the application layer of "{target}"'))
def _imports_application(scene, importer, target):
    plan_of(scene)["imports"].append((importer, "application", f"{target}.application"))


@given(parsers.re(r'the (?P<layer>domain|application) layer of "(?P<name>\w+)" imports (?P<target>.+)'))
def _layer_imports(scene, layer, name, target):
    found = re.fullmatch(r'the (?P<layer>\w+) of "(?P<module>\w+)"', target) or re.fullmatch(r'the legacy module "(?P<module>\w+)"', target)
    assert found, f"unknown import target: {target}"
    where = f"{found['module']}.{found['layer']}" if "layer" in found.groupdict() else found["module"]
    plan = plan_of(scene)
    if "layer" not in found.groupdict() and found["module"] not in plan["legacy"]:     # naming a legacy module lists it
        plan["legacy"].append(found["module"])
    plan["imports"].append((name, layer, where))


@when("the boundary check runs")
def _runs(scene):
    plan = plan_of(scene)
    missing, planned = plan.get("missing", []), plan.get("planned", [])
    built = {importer for importer, _, _ in plan["imports"]}
    for name in [m for m in plan["modules"] if m not in missing] + [m for m in planned if m in built]:
        for layer in boundaries.LAYERS:
            touch(layer_path(scene, name, layer) / "__init__.py")
        touch(scene.tmp / ROOT / name / "__init__.py")
    for name in plan["legacy"]:
        touch(scene.tmp / ROOT / name / "__init__.py")
    touch(scene.tmp / ROOT / "__init__.py")
    for importer, layer, target in plan["imports"]:
        folder = scene.tmp / ROOT / importer
        touch((folder / layer if importer in plan["modules"] or importer in planned else folder) / "uses.py", import_line(target))
    row = lambda name: f"| {name} | supporting | `{ROOT}/{name}` | |\n"
    table = "| Context | Kind | Module | What |\n|---|---|---|---|\n"
    rows = "".join(row(name) for name in plan["modules"])
    later = f"## Planned\n\n{table}" + "".join(row(name) for name in planned) + "\n" if planned else ""
    legacy = "".join(f"- `{ROOT}/{name}`\n" for name in plan["legacy"])
    contexts = scene.tmp / "contexts.md"
    contexts.write_text(f"{table}{rows}\n{later}## Legacy\n\n{legacy}", "utf-8")
    scene.passed, scene.output = boundaries.check(scene.tmp, contexts, scene.tmp)


@then("it passes")
def _passes(scene):
    assert scene.passed, scene.output


@then(parsers.parse('it fails, naming "{name}" and the domain of "{other}"'))
def _fails_naming_domain(scene, name, other):
    assert not scene.passed
    assert f"{ROOT}.{name}" in scene.output and f"{ROOT}.{other}.domain" in scene.output, scene.output


@then(parsers.parse('it fails, naming the {layer} layer of "{name}"'))
def _fails_naming_layer(scene, layer, name):
    assert not scene.passed
    assert f"{ROOT}.{name}.{layer}" in scene.output, scene.output


@given(parsers.parse('a folder "{name}" of code is not in the contexts'))
def _unlisted_folder(scene, name):
    touch(scene.tmp / ROOT / name / "code.py")


@then(parsers.parse('it fails, naming "{name}"'))
def _fails_naming_folder(scene, name):
    assert not scene.passed
    assert "Unlisted code folders" in scene.output, scene.output
    assert f"{ROOT}/{name}" in scene.output, scene.output


@given(parsers.parse('the folder of "{name}" is not in the tree'))
def _not_in_tree(scene, name):
    plan_of(scene).setdefault("missing", []).append(name)


@given(parsers.parse('the contexts plan the module "{name}"'))
def _planned(scene, name):
    plan_of(scene).setdefault("planned", []).append(name)


@given(parsers.parse('the contexts list the legacy module "{name}" and no module'))
def _only_legacy(scene, name):
    plan_of(scene)["legacy"].append(name)


@then(parsers.parse('it fails, naming the missing module "{name}"'))
def _fails_naming_missing(scene, name):
    assert not scene.passed
    assert f"{ROOT}.{name}" in scene.output and "Unlisted code folders" not in scene.output, scene.output


@then("it fails, saying it built no import rule")
def _fails_no_rule(scene):
    assert not scene.passed and scene.output != "the contexts list no module and no legacy folder", scene.output
