"""A workflow that does not load stops its repository, not the engine (ADR 0021 decision 7)."""
import ast
import json
import subprocess
import tarfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga import cli, shipped
from vataga.dispatch.adapters.serve import Core
from vataga.engine import api, daemon, settings, settings_view
from vataga.engine.fleet import routes
from vataga.engine.journal import Journal
from vataga.engine.writes import scopes
from tests.product.update_world import UpdateWorld

REPOSITORIES = ('[repositories.alpha]\nengine = "new"\ntracker = "fake:alpha"\n'
                '[repositories.beta]\nengine = "new"\ntracker = "fake:beta"\n')
BROKEN = '[repositories.alpha.workflows.task.edges."broken"]\nfrom = "worker"\nto = "nowhere"\n'
UNPARSED = '[repositories.alpha.workflows.task.nodes."worker"]\nbogus = 1\n'


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)

    class Machine:
        file, state = tmp_path / "machine.toml", tmp_path / "state"
        logs = []

        def set(self, extra=""):
            (tmp_path / "engine.toml").write_text(REPOSITORIES + extra)

        def load(self, repository=None, **kw):
            return settings.load(repository, self.file, shipped=shipped.DIR, **kw)

        def daemon(self):
            return daemon.Daemon(self.file, state=self.state, connect=lambda loaded, repository: (repository, loaded), log=self.logs.append)

        def asks(self, repository="alpha"):
            return [e for e in Journal(repository, 0, self.state).read() if "asked" in e]

    found = Machine()
    found.file.write_text("")
    found.set()
    return found


@pytest.mark.parametrize("broken", [BROKEN, UNPARSED])
def test_only_the_load_of_the_broken_repository_refuses(machine, broken):
    machine.set(broken)
    assert list(machine.load(others_stop=True).broken) == ["alpha"]
    machine.load("beta", others_stop=True)
    with pytest.raises(settings.SettingsError):
        machine.load()                                  # a check of the settings refuses them
    with pytest.raises(settings.SettingsError):
        machine.load("alpha", others_stop=True)
    with pytest.raises(settings.SettingsError) as refused:
        settings.validate(machine.file, (machine.file.parent / "engine.toml").read_text())
    assert "alpha" in str(refused.value)


def test_a_broken_workflow_of_the_machine_refuses_every_load(machine):
    machine.set('[workflows.task.edges."broken"]\nfrom = "worker"\nto = "nowhere"\n')
    for repository in (None, "beta"):
        with pytest.raises(settings.SettingsError):
            machine.load(repository, others_stop=True)


def test_the_notice_is_written_once_and_closed_when_the_settings_load(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    assert found.engine("alpha") is None and found.engine("alpha") is None
    assert [ask["token"] for ask in machine.asks()] == [daemon.UNLOADED_TOKEN]
    assert "nowhere" in machine.asks()[0]["reason"]
    assert machine.asks("beta") == []
    machine.set()
    found.reload(force=True)
    assert found.engine("alpha") is not None
    assert Journal("alpha", 0, machine.state).read()[-1]["result"] == "loaded"


def test_a_notice_the_owner_saw_is_not_written_again(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    found.engine("alpha")
    assert found.answer_tap("alpha#0@0", "seen", "owner") == "ok"
    found.engine("alpha")
    assert len(machine.asks()) == 1


def test_a_repository_that_does_not_load_does_not_hold_the_changes_of_another(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    assert found.engine("alpha") is None
    machine.set(BROKEN + "[queue]\nparallel = 7\n")
    found.reload(force=True)
    assert found.value("queue.parallel") == 7


def test_the_core_tells_of_a_repository_that_does_not_load(machine):
    machine.set(BROKEN)
    core = Core(machine.file, state=machine.state, connect=lambda loaded, repository: (repository, loaded), log=machine.logs.append)
    assert core.engine("alpha") is None and core.engine("beta") is not None
    assert [ask["token"] for ask in machine.asks()] == [daemon.UNLOADED_TOKEN]
    core.shutdown()


def git(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def code(tmp_path):
    """A checkout of the code, and `commit(loader)`: a next commit on `release` whose settings loader is that text."""
    work, runtime = tmp_path / "work", tmp_path / "runtime"
    git("init", "-b", "release", str(work), cwd=tmp_path)
    for name, text in (("vataga/__init__.py", ""), ("vataga/shipped/__init__.py", "DIR = None\n"), ("vataga/engine/__init__.py", "")):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text)
    git("add", "vataga", cwd=work)
    git("commit", "-m", "one", cwd=work)
    git("clone", str(work), str(runtime), cwd=tmp_path)

    def commit(loader):
        (work / "vataga/engine/settings.py").write_text(loader)
        git("add", "vataga", cwd=work)
        git("commit", "-m", "next", cwd=work)
        return git("rev-parse", "HEAD", cwd=work)

    checkout = daemon.Checkout(runtime / "vataga")
    checkout.machine_file = tmp_path / "machine.toml"
    return checkout, commit


@pytest.mark.parametrize("loader", ["def load(*args, **kwargs):\n    raise ValueError('no such key')\n", "def load(:\n"])
@pytest.mark.parametrize("by", ["update", "update_to"])
def test_code_that_cannot_load_the_settings_is_not_checked_out(code, loader, by):
    checkout, commit = code
    before, found = checkout.head(), commit(loader)
    with pytest.raises(daemon.CannotUpdate, match="cannot load the settings of the machine"):
        checkout.update("origin", "release") if by == "update" else checkout.update_to("origin", found)
    assert checkout.head() == before


def test_code_that_loads_the_settings_is_checked_out(code):
    checkout, commit = code
    found = commit("def load(*args, **kwargs):\n    return None\n")
    checkout.update("origin", "release")
    assert checkout.head() == found


# ---- the loads that serve work

#: the calls that are checks of settings and so refuse a repository that does not load: (file, function) -> how many
CHECKS = {("cli.py", "run_machine_join"): 1,       # the machine's settings as the join would write them
          ("cli.py", "run_engine_command"): 1}     # `engine scheme check|show`


def test_every_load_that_is_no_check_lets_the_other_repositories_stop_alone():
    """The load is strict unless a call says otherwise: a call that serves work and does not say so stops healthy repositories."""
    package = Path(settings.__file__).resolve().parents[1]
    strict = Counter()
    for path in package.rglob("*.py"):
        for function in ast.parse(path.read_text()).body:
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "load" \
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "settings" \
                        and not any(word.arg == "others_stop" for word in node.keywords):
                    strict[path.name, getattr(function, "name", "")] += 1
    assert dict(strict) == CHECKS


@pytest.mark.parametrize("command", [cli.run_engine_endpoint, cli.run_engine_open])
def test_the_commands_the_dashboard_needs_work_with_a_broken_repository(machine, monkeypatch, command):
    machine.set(BROKEN)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kw: None)        # `open` starts no browser
    monkeypatch.setattr(api, "token", lambda loaded: "secret")
    assert command(SimpleNamespace(config=machine.file)) == 0


def test_a_runner_writes_for_a_healthy_repository(machine):
    machine.set(BROKEN)
    op = scopes.Op("1", "beta", "tracker", "comment", (), (0, "", 0), "d", {})
    server = SimpleNamespace(loaded=machine.load(others_stop=True), state=machine.state)
    body = json.dumps({"op": asdict(op), "reference": "beta#1"}).encode()
    assert routes.write(server, {}, {":machine": "far"}, body) == (200, {"result": "refused", "reason": "superseded"})


def test_the_instruction_of_a_role_is_read_with_a_broken_repository(machine):
    machine.set(BROKEN)
    server = SimpleNamespace(daemon=SimpleNamespace(machine_file=machine.file))
    assert api.read_instruction(server, "worker", "beta")["role"] == "worker"


def test_the_secrets_of_the_healthy_repositories_stay_hidden_with_a_broken_one(machine):
    machine.set(BROKEN)
    server = SimpleNamespace(daemon=SimpleNamespace(machine_file=machine.file), loaded=machine.load(others_stop=True))
    assert api.hidden_of(server, ()) == settings_view.secrets(
        [server.loaded, machine.load("beta", others_stop=True)])


# ---- a workflow that breaks while the engine runs

def of_the_machine(machine):
    machine.set(BROKEN + "[queue]\nparallel = 7\n")


def of_the_repository(machine):
    repo = machine.file.parent / "repo"
    (repo / "engine").mkdir(parents=True)
    (repo / "engine" / "alpha.toml").write_text('[workflows.task.edges."broken"]\nfrom = "worker"\nto = "nowhere"\n')
    machine.file.write_text(f'config_repo = "{repo}"\n')
    machine.set("[queue]\nparallel = 7\n")


def running(machine, kind):
    """A daemon or a core over settings that load."""
    if kind == "daemon":
        return machine.daemon()
    return Core(machine.file, state=machine.state, connect=lambda loaded, repository: SimpleNamespace(loaded=loaded),
                log=machine.logs.append, clock=lambda: 0.0)


def read_again(found):
    if isinstance(found, Core):
        found.next_look, found.seen = 0, None
        found.look_at_settings(0)
    else:
        found.reload(force=True)


@pytest.mark.parametrize("break_", [of_the_machine, of_the_repository])
@pytest.mark.parametrize("kind", ["daemon", "core"])
def test_a_workflow_that_breaks_at_work_stops_its_repository_and_is_told(machine, kind, break_):
    found = running(machine, kind)
    assert found.engine("alpha") is not None
    break_(machine)
    read_again(found)
    assert found.value("queue.parallel") == 7           # the change is taken: nothing of the others is held
    assert found.engine("alpha") is None and found.engine("beta") is not None
    assert [ask["token"] for ask in machine.asks()] == [daemon.UNLOADED_TOKEN]
    if kind == "core":
        found.shutdown()


def test_a_step_in_flight_when_its_workflow_breaks_is_still_recorded(tmp_path):
    world = UpdateWorld(tmp_path, repositories=("alpha", "beta"), code=False)
    try:
        world.block("alpha", 1)
        world.running.tick()
        world.wait_until(lambda: any(repository == "alpha" for _, repository, _ in world.steps), what="the step of alpha")
        world.engine_extra = BROKEN
        world.write_settings()
        world.daemon.reload(force=True)
        world.running.tick()
        world.release("alpha", 1)
        world.wait_until(world.daemon.busy["alpha#1"].done, what="the step to end")
        world.running.tick()                    # the harvest of the step: it must not raise
        assert "alpha#1" not in world.daemon.busy
    finally:
        world.stop()


@pytest.mark.parametrize("ref", ['code_ref = "release"\n', ""])
def test_the_code_is_followed_when_its_repository_does_not_load(tmp_path, ref):
    world = UpdateWorld(tmp_path, repositories=("alpha",))
    try:
        world.engine_extra = BROKEN
        world.write_settings()
        if not ref:
            file = world.tmp / "engine.toml"
            file.write_text(file.read_text().replace('code_ref = "release"\n', "").replace('base = "main"\n', ""))
        world.daemon.reload(force=True)
        world.move_code()
        assert world.running.exit_code == (daemon.RESTART_CODE if ref else None)    # with no ref and no base the host would be asked
    finally:
        world.stop()


@pytest.mark.parametrize("failure, raised", [(tarfile.ReadError("broken"), daemon.CannotUpdate), (OSError("no space"), daemon.FetchFailed)])
def test_an_export_that_fails_is_a_refused_update(code, monkeypatch, failure, raised):
    checkout, commit = code
    before = checkout.head()
    commit("def load(*args, **kwargs):\n    return None\n")

    def fails(*args, **kwargs):
        raise failure
    monkeypatch.setattr(tarfile, "open", fails)
    with pytest.raises(raised, match=str(failure)) as refused:
        checkout.update("origin", "release")
    assert type(refused.value) is raised and checkout.head() == before


def test_the_export_is_unpacked_by_a_python_without_extraction_filters(code, monkeypatch):
    checkout, commit = code
    found = commit("def load(*args, **kwargs):\n    return None\n")
    monkeypatch.delattr(tarfile, "data_filter")
    unpack = tarfile.TarFile.extractall

    def old(self, path=".", members=None, *, numeric_owner=False):
        unpack(self, path, members, numeric_owner=numeric_owner, filter="fully_trusted")
    monkeypatch.setattr(tarfile.TarFile, "extractall", old)
    checkout.update("origin", "release")
    assert checkout.head() == found
