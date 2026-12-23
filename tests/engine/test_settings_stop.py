"""A workflow that does not load stops its repository, not the engine (ADR 0021 decision 7)."""
import subprocess

import pytest

from vataga import shipped
from vataga.engine import daemon, settings
from vataga.engine.journal import Journal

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
    from vataga.dispatch.adapters.serve import Core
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
