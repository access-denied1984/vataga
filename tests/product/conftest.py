"""The spec's features run under pytest-bdd; the tags `@live` and `@doc` keep an example out of the normal run.

A `@target` example runs too and has to fail: one that passes fails the suite, for it either shows nothing or its task left the tag on.
"""
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_bdd.scenario import get_step_function, scenario_wrapper_template_registry

SKIPPED_TAGS = ("live", "doc")
TARGET = "target"
PRODUCT = Path(__file__).resolve().parents[2] / "product"


def pytest_configure(config):
    for path in sorted((Path(__file__).parent / "steps").glob("*_steps.py")):     # the steps of the features, one module per area
        config.pluginmanager.import_plugin(f"{__package__ or 'tests.product'}.steps.{path.stem}")
    if not config.pluginmanager.hasplugin("pytest-bdd"):      # the loader would bind nothing
        raise pytest.UsageError("the pytest-bdd plugin is not loaded: the features of product/ cannot run")
    for tag in SKIPPED_TAGS:
        config.addinivalue_line("markers", f"{tag}: a feature example the normal run deselects (product/README.md)")
    config.addinivalue_line("markers", f"{TARGET}: a feature example that is not built yet and has to fail (product/README.md)")
    config.addinivalue_line("markers", "feature_example: a test made from a .feature file")
    tasks = {tag for path in PRODUCT.rglob("*.feature") for tag in re.findall(r"@(task-\d+)", path.read_text("utf-8"))}
    for tag in sorted(tasks):
        config.addinivalue_line("markers", f"{tag}: the task that builds a @target example")
    # `feature_example` keeps the tags' meaning to the features: other tests may use the same mark names
    skipped = f"not (feature_example and ({' or '.join(SKIPPED_TAGS)}))"
    given = config.option.markexpr
    config.option.markexpr = f"({given}) and {skipped}" if given else skipped


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    """A `@target` example names the task that builds it (`@task-<n>`); without it the collection fails.

    Read from each collected item, before the deselection: the tags of an `Examples:` block are on its rows only.
    """
    report = yield
    for item in report.result or []:
        marks = {mark.name for mark in item.iter_markers()}
        if {"feature_example", "target"} <= marks and not any(m.startswith("task-") and m[5:].isdigit() for m in marks):
            report.outcome, report.longrepr = "failed", f"{item.nodeid}: a @target example needs a @task-<n> tag"
            report.result = []
            break
    return report


def pytest_collection_modifyitems(items):
    for item in items:
        if item.get_closest_marker("feature_example") and item.get_closest_marker(TARGET):
            item.add_marker(pytest.mark.xfail(reason="@target: not built yet", strict=True))


def pytest_bdd_before_scenario(request, scenario):
    """A `@target` example fails for what is not built, never for a step nobody wrote: each is looked up before the first one runs."""
    if request.node.get_closest_marker(TARGET):
        request.node.unwritten = [step.name for step in scenario.steps if get_step_function(request, step) is None]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if call.when == "call" and (missing := getattr(item, "unwritten", None)):
        report.outcome, report.longrepr = "failed", f"{item.nodeid}: a @target example has a step without code: {', '.join(missing)}"
        vars(report).pop("wasxfail", None)
    return report


@pytest.fixture
def scene(request, tmp_path, nothing_left_running):
    """What the steps of every area share: the folder, the context and what a step noted for a later one. `feature`: the file name of the
    feature the scenario is of (a step that two features share may read it)."""
    template = scenario_wrapper_template_registry.get(getattr(request.node, "obj", None))
    ns = SimpleNamespace(tmp=tmp_path / "scene", ctx=None, items=None, before=None, added=None, starts=None, boundary=None,
                         feature=Path(template.feature.filename).name if template is not None else "")
    nothing_left_running.append(ns)
    yield ns
    world = getattr(ns, "update", None)      # a threaded world must not outlive its scenario
    if world is not None:
        world.stop()
    if drivers := sys.modules.get("tests.product.core_driver"):     # not imported here: a test copies this file into a project without it
        drivers.close_all()
