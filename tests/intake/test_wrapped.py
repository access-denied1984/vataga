"""`Intake.read_wanted`: a failed read of one wanted key does not stop the others, and is not tried again before the poll interval."""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.intake.adapters.store import FactStore
from vataga.intake.adapters.wrapped import Intake
from vataga.intake.domain.cache import Key

REPOSITORY = "o/r"


class Loaded:
    def source_value(self, source, key):
        return {"max_age": 900, "poll_interval": 60}.get(key)

    def value(self, path, default=None):
        return default

    def repository_value(self, repository, key):
        return None


class Host:
    def __init__(self):
        self.asked = []

    def pr(self, number):
        self.asked.append(number)
        if number == 1:
            raise RuntimeError("down")
        return {"number": number}


class Quiet(Intake):
    def sources(self, engine):
        return {"tracker": "github", "host": "github", "git": "git"}


@pytest.fixture
def scene(tmp_path):
    clock, store, host = [1000.0], FactStore(tmp_path / "core.db"), Host()
    for number in (1, 2):
        store.add_wanted(Key("host", "pr", (number,)), f"{REPOSITORY}#{number}", 1000.0)
    engine = SimpleNamespace(repository=REPOSITORY, loaded=Loaded(), tracker=SimpleNamespace(), host=host)
    yield SimpleNamespace(intake=Quiet(store, lambda: clock[0]), engine=engine, clock=clock, host=host, store=store)
    store.close()


def test_a_failed_read_does_not_stop_the_other_wanted_keys(scene):
    scene.intake.read_wanted(scene.engine)
    assert sorted(scene.host.asked) == [1, 2]
    assert scene.store.entry(Key("host", "pr", (2,))) is not None


def test_a_failed_read_is_given_to_the_task_that_waits_for_it(scene):
    scene.intake.read_wanted(scene.engine)
    assert [(reference, key, str(error)) for reference, key, error in scene.intake.unread] == [(f"{REPOSITORY}#1", Key("host", "pr", (1,)), "down")]


def test_a_failed_read_is_given_to_no_task_of_another_repository(scene):
    scene.store.add_wanted(Key("host", "pr", (1,)), "o/other#1", 1000.0)
    scene.intake.read_wanted(scene.engine)
    assert [reference for reference, _key, _error in scene.intake.unread] == [f"{REPOSITORY}#1"]


def test_a_transient_failure_of_the_source_is_given_to_no_task(scene, monkeypatch):
    class Unanswered(RuntimeError):
        reason, write = "transient", False

    def down(number):
        raise Unanswered("502")
    monkeypatch.setattr(scene.host, "pr", down)
    scene.intake.read_wanted(scene.engine)
    assert not scene.intake.unread


def test_a_failed_key_is_not_read_again_before_the_poll_interval(scene):
    scene.intake.read_wanted(scene.engine)
    scene.clock[0] += 30
    scene.intake.read_wanted(scene.engine)
    assert scene.host.asked.count(1) == 1
    scene.clock[0] += 31
    scene.intake.read_wanted(scene.engine)
    assert scene.host.asked.count(1) == 2


def test_the_pass_interval_is_the_sources_poll_interval_and_its_webhook_one_when_the_webhook_is_on(monkeypatch):
    from vataga.dispatch.adapters import serve
    monkeypatch.setattr(serve.webhooks, "provider_of", lambda loaded, repository: "github")
    values = {"sources.github.poll_interval": 20, "sources.github.webhook_poll_interval": 700, "daemon.poll_interval": 1, "daemon.webhook_poll_interval": 2}

    class Settings:
        def __init__(self, on):
            self.on = on

        def repository_value(self, repository, key):
            return self.on if key.startswith("webhooks.") else "github"

        def source_value(self, adapter, key):
            return values[f"sources.{adapter}.{key}"]

    for on, seconds in ((False, 20), (True, 700)):
        core = SimpleNamespace(loaded_of=lambda repository, on=on: Settings(on))
        assert serve.Core.pass_interval(core, REPOSITORY) == seconds


class Git:
    def __init__(self, broken):
        self.broken, self.calls = broken, []

    def fetch(self, *refs):
        self.calls.append(refs)
        if not refs and self.broken:
            raise RuntimeError("remote down")


def test_a_failed_git_fetch_does_not_lose_the_pass_and_is_logged(scene):
    scene.store.add_wanted(Key("git", "fetch", ("refs/heads/a",)), f"{REPOSITORY}#1", 1000.0)
    scene.engine.git = Git(broken=True)
    logged = []
    scene.intake.log = logged.append
    scene.intake.git_pass(scene.engine)
    assert scene.engine.git.calls == [(), ("+refs/heads/a:refs/vataga/fetched/refs/heads/a",)]
    assert scene.store.entry(Key("git", "fetch", ())) is None
    assert scene.store.entry(Key("git", "fetch", ("refs/heads/a",))) is not None
    assert any("git" in line and "remote down" in line for line in logged)


def test_a_failed_git_fetch_is_not_tried_again_before_the_poll_interval(scene):
    scene.engine.git = Git(broken=True)
    scene.intake.log = lambda line: None
    scene.intake.git_pass(scene.engine)
    scene.intake.git_pass(scene.engine)
    assert scene.engine.git.calls == [()]


def test_a_module_of_the_engine_imported_first_meets_no_import_cycle_through_the_intake():
    # a fresh interpreter: in this one the modules are already imported, so a cycle would not show
    done = subprocess.run([sys.executable, "-c", "import vataga.engine.choice_facts"], cwd=Path(__file__).resolve().parents[2],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
