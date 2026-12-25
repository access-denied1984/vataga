"""The loader of `product/contract/`. The suite needs nothing outside this folder but vataga itself:

    python -m pytest -c tests/contract/pytest.ini --rootdir=. --confcutdir=tests/contract tests/contract

A `@target` example runs too, and has to fail in the assertion of a `Then` step: any other end of it fails the suite.
"""
import importlib
import re
from pathlib import Path

import pytest
from pytest_bdd.scenario import get_step_function

CONTRACT = Path(__file__).resolve().parents[2] / "product" / "contract"
TARGET, TASK = "target", re.compile(r"task-\d+")
SKILLS = ("test-driven-development", "systematic-debugging", "verification-before-completion", "receiving-code-review")


def pytest_configure(config):
    if not config.pluginmanager.hasplugin("tests.contract.steps"):
        config.pluginmanager.import_plugin("tests.contract.steps")
    for mark in ("contract: an example of product/contract/", f"{TARGET}: an example that is not built yet"):
        config.addinivalue_line("markers", mark)
    for text in CONTRACT.rglob("*.feature"):
        for tag in set(re.findall(r"@(task-\d+)", text.read_text("utf-8"))):
            config.addinivalue_line("markers", f"{tag}: the task that builds the example")


def pytest_bdd_before_scenario(request, scenario):
    """Every step is looked up before the first one runs: one that fails would hide a later one nobody wrote."""
    request.node.unmet = None
    if missing := [step.name for step in scenario.steps if get_step_function(request, step) is None]:
        pytest.fail(f"steps without code: {', '.join(missing)}", pytrace=False)


def pytest_bdd_step_error(request, step, exception):
    request.node.unmet = step.type == "then" and isinstance(exception, AssertionError)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if not (item.get_closest_marker("contract") and item.get_closest_marker(TARGET)):
        return report
    if not any(TASK.fullmatch(mark.name) for mark in item.iter_markers()):
        report.outcome, report.longrepr = "failed", "a @target example names no @task-<n>"
    elif call.when == "call" and call.excinfo is None:
        report.outcome, report.longrepr = "failed", "a @target example passes: it shows nothing, or it is built and its task left the tag on"
    elif call.when == "call" and getattr(item, "unmet", None):
        report.outcome, report.wasxfail = "skipped", "not built yet"
    return report


@pytest.fixture(autouse=True)
def nothing_of_this_machine(tmp_path_factory, monkeypatch):
    """The state, the forbidden words, the limits and the clients of the machine the suite runs on are not read."""
    from vataga.engine import adapter_agent, describe, machine_check, processes
    words = tmp_path_factory.mktemp("words") / "deny_terms.txt"
    words.write_text("")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(words))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    monkeypatch.setattr(machine_check, "causes", lambda *args: [])
    monkeypatch.setattr(machine_check, "unmet", lambda *args: [], raising=False)
    monkeypatch.setattr(processes, "LEADERS", {})

    def client(loaded, adapter, *args, **kwargs):
        [program] = [word for word in adapter_agent.program_of(loaded, adapter) if word.startswith("vataga.agents.")]
        return {"protocol": 1, "capabilities": dict(importlib.import_module(program).CAPABILITIES), "skills": [f"superpowers:{name}" for name in SKILLS],
                "plugin": None, "hook_timeout": None, "version": "stand-in"}
    monkeypatch.setattr(describe, "of", client)
