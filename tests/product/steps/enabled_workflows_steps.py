"""Steps of `product/settings/enabled-workflows.feature`: a machine with a settings repository and the list of the workflows a repository runs."""
import hashlib
import json
import re
import time
import urllib.request

import pytest
from pytest_bdd import given, parsers, then, when

from tests.engine.test_daemon import FakeAgent, FakeGit, FakeHost, FakeTracker
from vataga import shipped
from vataga.engine import api, daemon, queue_tree, refs, run, settings, works_on

OLD = "repository_defaults.workflows"
NEW = "repository_defaults.enabled_workflows"
SHIPPED_LIST = ["task", "pr comments", "pr review", "mention", "remainder", "finding"]


class Machine:
    """A temporary machine: its `machine.toml` points at a settings repository, its `engine.toml` is the machine layer.

    Every key is a root-level dotted key, so a step adds one without touching the tables already there.
    """

    def __init__(self, tmp):
        self.tmp, self.state = tmp, tmp / "state"
        self.machine, self.engine = tmp / "machine.toml", tmp / "engine.toml"
        self.machine_keys, self.repositories = [], {}

    def write(self):
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.machine.write_text(f'config_repo = "{self.tmp / "cfg"}"\n')
        self.engine.write_text("".join(f"{key} = {value}\n" for key, value in self.machine_keys))
        folder = self.tmp / "cfg" / "engine"
        folder.mkdir(parents=True, exist_ok=True)
        for name, keys in self.repositories.items():
            target = folder / f"{name}.toml"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("".join(f"{key} = {value}\n" for key, value in keys))

    def set_machine(self, key, value):
        self.machine_keys.append((key, value))
        self.write()

    def repository(self, repository, key, value):
        self.repositories.setdefault(repository, []).append((key, value))
        self.write()


def machine(scene):
    """The machine of the scene, created on first use."""
    if not hasattr(scene, "machine"):
        scene.machine = Machine(scene.tmp)
        scene.machine.write()
    return scene.machine


def load(scene, repository):
    return settings.load(repository, machine(scene).machine, shipped=shipped.DIR)


class Tracker(FakeTracker):
    """The tracker with one mention of me, so a workflow that reads them would show up in the poll."""

    def mentions(self, me, since):
        return [type("Mention", (), {"id": "issue-9", "where": "issue", "number": 9, "author": "someone",
                                    "body": "hi", "url": "https://t/9", "updated": "2026-12-01T00:00:00Z"})()]

    def queue(self):
        from vataga.engine.ports import QueueEntry
        return [QueueEntry("task", task=task) for task in self.queue_candidates()]


class SingleQuoted(parsers.StepParser):
    """A parser for a step with exactly one quoted value.

    A plain parse parser would also match a step that carries two values and swallow the second one, so this
    one refuses any step that holds more than one quoted string.
    """

    def __init__(self, template: str) -> None:
        self.name = template
        parts = re.split(r"(\{\w+\})", template)
        pattern = ""
        for index, part in enumerate(parts):
            if part.startswith("{") and part.endswith("}"):
                before = parts[index - 1] if index > 0 else ""
                after = parts[index + 1] if index + 1 < len(parts) else ""
                if before.endswith('"') and after.startswith('"'):
                    pattern += f"(?P<{part[1:-1]}>[^\"]*)"
                else:
                    pattern += f"(?P<{part[1:-1]}>.*)"
            else:
                pattern += re.escape(part)
        self._regex = re.compile(pattern)

    def is_matching(self, name: str) -> bool:
        return self._regex.fullmatch(name) is not None

    def parse_arguments(self, name: str) -> dict[str, object] | None:
        match = self._regex.fullmatch(name)
        return match.groupdict() if match else None


def _list(first, second=None):
    return f'["{first}"' + (f', "{second}"]' if second else "]")


@given(parsers.cfparse('they list "{first}" and "{second}" in the enabled_workflows of repository "{repository}"'))
def _two_in_repository(scene, first, second, repository):
    machine(scene).repository(repository, f'repositories."{repository}".enabled_workflows', _list(first, second))


@given(SingleQuoted('they list "{first}" in the enabled_workflows of repository "{repository}"'))
def _one_in_repository(scene, first, repository):
    machine(scene).repository(repository, f'repositories."{repository}".enabled_workflows', _list(first))


@given(parsers.cfparse('the machine\'s settings list "{first}" and "{second}" in the enabled_workflows of repository "{repository}"'))
def _two_in_machine_repository(scene, first, second, repository):
    machine(scene).set_machine(f'repositories."{repository}".enabled_workflows', _list(first, second))


@given(parsers.cfparse('the machine\'s settings list "{first}" in the workflows of repository "{repository}"'))
def _list_in_workflows_table(scene, first, repository):
    machine(scene).set_machine(f'repositories."{repository}".workflows', _list(first))


@given(parsers.re(r'the machine\'s settings list "(?P<first>[^"]*)" and "(?P<second>[^"]*)" in (?P<key>[\w.]+)'))
def _two_in_machine(scene, first, second, key):
    machine(scene).set_machine(key, _list(first, second))


@given(parsers.re(r'the machine\'s settings list "(?P<first>[^"]*)" in (?P<key>[\w.]+)'))
def _one_in_machine(scene, first, key):
    machine(scene).set_machine(key, _list(first))


@given(parsers.cfparse('they list "{first}" and "{second}" in repository_defaults.enabled_workflows'))
def _two_in_default(scene, first, second):
    machine(scene).set_machine("repository_defaults.enabled_workflows", _list(first, second))


@given(SingleQuoted('they list "{first}" in repository_defaults.enabled_workflows'))
def _one_in_default(scene, first):
    machine(scene).set_machine("repository_defaults.enabled_workflows", _list(first))


@given(parsers.cfparse('the settings of repository "{repository}" list "{first}" and "{second}" in {path}'))
def _two_in_repository_layer(scene, repository, first, second, path):
    assert path == f"repositories.{repository}.enabled_workflows", path
    machine(scene).repository(repository, f'repositories."{repository}".enabled_workflows', _list(first, second))


@given(SingleQuoted('the settings of repository "{repository}" list "{first}" in {path}'))
def _one_in_repository_layer(scene, repository, first, path):
    assert path == f"repositories.{repository}.enabled_workflows", path
    machine(scene).repository(repository, f'repositories."{repository}".enabled_workflows', _list(first))


@given(parsers.cfparse('the machine\'s settings change the workflow "{workflow}" of repository "{repository}"'))
def _change_workflow(scene, workflow, repository):
    machine(scene).set_machine(f'repositories."{repository}".workflows.{workflow}.checks_from', '"command"')


@given(parsers.cfparse('the machine\'s settings define the workflow "{workflow}" of repository "{repository}"'))
def _define_workflow(scene, workflow, repository):
    machine(scene).set_machine(f'repositories."{repository}".workflows.{workflow}.folder', f'"{workflow}-{{id}}"')


@when(parsers.cfparse('the settings of repository "{repository}" are loaded'))
def _load(scene, repository):
    try:
        scene.loaded = load(scene, repository)
        scene.refused = None
    except settings.SettingsError as error:
        scene.loaded, scene.refused = None, error


@then(parsers.re(r'the load stops naming (?P<first>[\w./]+)$'))
def _load_stops_naming(scene, first):
    assert scene.refused is not None, "the load did not stop"
    text = str(scene.refused)
    assert first in text, text
    key = re.fullmatch(r"repositories\.(.+)\.enabled_workflows", first)
    if key:     # the message of the contract (ADR 0008), whole
        assert text.endswith(f": repositories.{key[1]}.workflows holds the repository's own workflow tables; "
                             f"the workflows it runs are {first}"), text


@then(parsers.parse('the load stops naming {first} and {second}'))
def _load_stops(scene, first, second):
    assert scene.refused is not None, "the load did not stop"
    text = str(scene.refused)
    assert first in text and second in text, text
    if second.startswith('"'):      # a name that is no workflow: the message of the contract (ADR 0008), whole
        assert text.endswith(f": {first} names {second}, which is no workflow"), text
    else:       # the old list and the new one together
        assert text.endswith(f"{first} and {second} are both set; keep enabled_workflows"), text


@when(parsers.cfparse('the daemon polls repository "{repository}"'))
def _poll(scene, repository):
    tracker = Tracker()
    tracker.add(1)      # a task the poll must find: without one, "no mentions" could pass on an empty find
    entries = tracker.queue()
    queue = works_on.QueueRead(queue_tree.build(entries, {}, None, time.time()), entries)
    engine = run.Engine(load(scene, repository), repository, tracker, FakeHost(), FakeGit(), FakeAgent(), state=scene.machine.state)
    scene.found = daemon.find(engine, create=False, queue=queue)


@then(parsers.cfparse('repository "{repository}" runs the workflows "{first}" and "{second}"'))
def _runs_two(scene, repository, first, second):
    assert refs.enabled(load(scene, repository), repository) == [first, second]


@then(SingleQuoted('repository "{repository}" runs the workflows "{first}"'))
def _runs_one(scene, repository, first):
    assert refs.enabled(load(scene, repository), repository) == [first]


@then(parsers.cfparse('repository "{repository}" runs the workflows of the shipped settings'))
def _runs_shipped(scene, repository):
    assert refs.enabled(load(scene, repository), repository) == SHIPPED_LIST


@then(parsers.cfparse('it does not read the mentions of repository "{repository}"'))
def _no_mentions(scene, repository):
    found = [ref.text() for ref, _ in scene.found]
    assert any(ref.workflow == "task" for ref, _ in scene.found), found
    assert all(ref.workflow != "mention" for ref, _ in scene.found), found


@then(parsers.cfparse('the load says once that repository_defaults.workflows is read as repository_defaults.enabled_workflows'))
def _rename_reported(scene):
    assert scene.loaded.renamed == [(machine(scene).engine, OLD)], scene.loaded.renamed


@then('they hold no repository_defaults.workflows')
def _no_old_key(scene):
    assert OLD not in machine(scene).engine.read_text(encoding="utf-8")


@then('the machine\'s settings hold no repository_defaults.workflows')
def _machine_no_old_key(scene):
    assert OLD not in machine(scene).engine.read_text(encoding="utf-8")


@pytest.fixture
def page(scene):
    """The settings page over the machine: a real server, the machine file as the only file it writes."""
    class Daemon:
        def __init__(self, machine_file):
            self.machine_file, self.state = machine_file, machine_file.parent / "state"
            self.loaded = settings.load(None, machine_file, shipped=shipped.DIR)

        def reload(self, force=False):
            self.loaded = settings.load(None, self.machine_file, shipped=shipped.DIR)

    daemon_ = Daemon(machine(scene).engine)
    server = api.Server(daemon_, daemon_.loaded, ports=(0, 0))
    server.start()
    scene.server, scene.token = server, server.token
    yield server
    server.stop()


def put(scene, body):
    version = hashlib.sha256(machine(scene).engine.read_bytes()).hexdigest()
    body = {"version": version, **body}
    request = urllib.request.Request(f"http://127.0.0.1:{scene.server.local_port}/api/settings", data=json.dumps(body).encode(),
                                    method="PUT", headers={"Authorization": f"Bearer {scene.token}",
                                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@when(parsers.cfparse('the owner sets repository_defaults.enabled_workflows to "{first}" and "{second}" on the settings page'))
def _set_on_page(scene, page, first, second):
    status, answer = put(scene, {"set": {NEW: [first, second]}})
    assert status == 200, answer


@when(parsers.cfparse('the owner resets repository_defaults.enabled_workflows on the settings page'))
def _reset_on_page(scene, page):
    status, answer = put(scene, {"reset": [NEW]})
    assert status == 200, answer


@then(parsers.parse('the machine\'s settings list "{first}" and "{second}" in repository_defaults.enabled_workflows'))
def _machine_list_new(scene, first, second):
    assert f'repository_defaults.enabled_workflows = ["{first}", "{second}"]' in machine(scene).engine.read_text(encoding="utf-8")