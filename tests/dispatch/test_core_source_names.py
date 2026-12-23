"""An event of a plugin's repository marks stale what is cached under the plugin's name, the one the intake stores it by, and the pass interval
is that source's (ADR 0016 decisions 1 and 5)."""
from types import SimpleNamespace

import pytest

from tests.product.update_world import UpdateWorld
from vataga.engine import bridge, trackers
from vataga.intake.domain.cache import Key

TASK = Key("tracker", "task", (1,))


def plugin_settings(tracker="process:tracko", code_host="process:hosto"):
    values = {"tracker": tracker, "code_host": code_host}
    return SimpleNamespace(repository_value=lambda repository, key, default=None: values.get(key, default),
                           source_value=lambda source, key: {("tracko", "poll_interval"): 7}.get((source, key), 900))


@pytest.mark.parametrize("tracker, code_host, named", [
    ("process:tracko", "process:hosto", ("tracko", "hosto")),
    ("tracko", "forgejo", ("tracko", "forgejo")),
    (None, None, ("github", "github")),
])
def test_a_port_is_named_by_the_adapter_that_serves_it(tracker, code_host, named):
    loaded = plugin_settings(tracker, code_host)
    assert (trackers.source_name(loaded, "alpha", "tracker"), trackers.source_name(loaded, "alpha", "host")) == named


@pytest.fixture
def world(tmp_path):
    found = UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), tap=True, code=False)
    found.core.run_passes(found.clock())
    yield found
    found.stop()


def test_a_changed_event_of_a_plugin_repository_marks_its_cached_task_stale(world, monkeypatch):
    core = world.core
    core.intake.store.put(TASK, "tracko", "as read", None, world.clock())
    monkeypatch.setattr(core, "loaded_of", lambda repository: plugin_settings())
    process = SimpleNamespace(repository="alpha", name="tracko")
    monkeypatch.setattr(bridge, "take_changes", lambda: [(process, {"refs": ["alpha#1"]})])
    core.read_changes(world.clock())
    assert core.intake.store.entry(TASK).stale


def test_the_pass_interval_of_a_plugin_repository_is_the_plugins(world, monkeypatch):
    monkeypatch.setattr(world.core, "loaded_of", lambda repository: plugin_settings())
    monkeypatch.setattr("vataga.dispatch.adapters.serve.webhooks.provider_of", lambda loaded, repository: None)
    assert world.core.pass_interval("alpha") == 7
