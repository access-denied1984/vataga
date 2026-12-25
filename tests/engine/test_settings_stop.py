"""A workflow that does not load stops its repository, not the engine."""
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
from tests.product.core_driver import CoreDriver, pull
from vataga.dispatch.adapters.serve import Core
from vataga.dispatch.application.ready import record_event
from vataga.engine import api, daemon, inbox, problems, refs, settings, settings_view
from vataga.engine.fleet import routes
from vataga.engine.journal import Journal
from vataga.dispatch.adapters.store import Store
from vataga.engine.writes import scopes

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

        def set(self, extra="", pulled=False):
            """`pulled`: the core serves alpha."""
            repositories = REPOSITORIES.replace('"fake:alpha"\n', '"fake:alpha"\ncore = "pull"\n') if pulled else REPOSITORIES
            (tmp_path / "engine.toml").write_text(repositories + extra)

        def load(self, repository=None, **kw):
            return settings.load(repository, self.file, shipped=shipped.DIR, **kw)

        def daemon(self):
            return daemon.Daemon(self.file, state=self.state, connect=lambda loaded, repository: SimpleNamespace(loaded=loaded), log=self.logs.append)

        def asks(self, repository="alpha"):
            return [e for e in Journal(repository, 0, self.state).read() if "asked" in e]

        def unloaded(self):
            """The open problems of settings that do not load."""
            return problems.open_problems(self.state)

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


def alpha_line(machine, line, extra=""):
    """`line` in alpha's own table."""
    machine.set(extra)
    file = machine.file.parent / "engine.toml"
    file.write_text(file.read_text().replace("[repositories.alpha]\n", f"[repositories.alpha]\n{line}\n"))


#: what alpha's own settings break: (a line of `[repositories.alpha]`, its other tables)
OWN = {
    "prefix that is none": ("", '[repositories.alpha.workflows.task]\nprefix = "Bad"\n'),
    "prefix clash": ('enabled_workflows = ["task", "pr review"]', '[repositories.alpha.workflows.task]\nprefix = "review-"\n'),
    "same starts_from": ('enabled_workflows = ["task", "task local"]', ""),
    "different base_from": ('enabled_workflows = ["task local", "epic"]', ""),
    "folder clash": ("", '[repositories.alpha.workflows.finding]\nfolder = "remainder-{id}"\n'),
    "works_on against starts_from": ("", '[repositories.alpha.workflows.task]\nworks_on = "epic"\n'),
    "sort key": ("", '[repositories.alpha.workflows.task]\nbase_order = [["nope"]]\n'),
    "adapter without a command": ('code_host = "process:none"', ""),
    "list that is none": ("enabled_workflows = 1", ""),
}


@pytest.mark.parametrize("case", OWN)
def test_what_a_repository_s_own_settings_break_stops_that_one_only(machine, case):
    alpha_line(machine, *OWN[case])
    assert list(machine.load(others_stop=True).broken) == ["alpha"]
    machine.load("beta", others_stop=True)
    with pytest.raises(settings.SettingsError) as refused:
        machine.load("alpha", others_stop=True)
    assert settings.of_workflows(refused.value, "alpha")        # the daemon and the core stop it alone


def test_the_same_starts_from_by_default_refuses_every_load(machine):
    """Not one repository's settings: alpha's own table is about something else."""
    machine.set('[repositories.alpha.workflows.task]\ntakes_slot = true\n'
                '[repository_defaults]\nenabled_workflows = ["task", "task local"]\n')
    for repository in (None, "beta", "alpha"):
        with pytest.raises(settings.SettingsError):
            machine.load(repository, others_stop=True)


def test_the_view_of_a_repository_whose_workflows_do_not_load_shows_the_merge_without_it(machine):
    of_the_repository(machine)
    for repository in ("alpha", "beta"):
        assert settings_view.view(machine.file, repository, "local", state=machine.state)["repository"] == repository


def test_the_view_refuses_any_other_error_of_a_repository(machine):
    of_the_repository(machine)
    (machine.file.parent / "repo" / "engine" / "alpha.toml").write_text("[repository_defaults]\nnonsense = 1\n")
    with pytest.raises(settings.SettingsError, match="nonsense"):
        settings_view.view(machine.file, "alpha", "local", state=machine.state)


def test_the_problem_is_kept_once_and_closed_when_the_settings_load(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    assert found.engine("alpha") is None and found.engine("alpha") is None
    [problem] = machine.unloaded()
    assert problem.name == "alpha" and "nowhere" in problem.reason
    machine.set()
    found.reload(force=True)
    assert found.engine("alpha") is not None
    assert machine.unloaded() == []


def test_a_problem_the_owner_saw_is_not_shown_again(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    found.engine("alpha")
    [row] = inbox.problem_items(machine.state, "inbox")
    assert found.answer_tap(row.qid, "seen", "owner") == "ok"
    found.engine("alpha")
    assert inbox.problem_items(machine.state, "inbox") == []


def test_a_repository_that_does_not_load_does_not_hold_the_changes_of_another(machine):
    machine.set(BROKEN)
    found = machine.daemon()
    assert found.engine("alpha") is None
    machine.set(BROKEN + "[queue]\nparallel = 7\n")
    found.reload(force=True)
    assert found.value("queue.parallel") == 7


def test_the_core_tells_of_a_repository_that_does_not_load(machine):
    machine.set(BROKEN)
    core = Core(machine.file, state=machine.state, connect=lambda loaded, repository: SimpleNamespace(loaded=loaded), log=machine.logs.append)
    assert core.engine("alpha") is None and core.engine("beta") is not None
    assert [problem.name for problem in machine.unloaded()] == ["alpha"]
    core.shutdown()


def test_missing_settings_loader_refuses_update(tmp_path, monkeypatch):
    checkout = daemon.Checkout(tmp_path / "vataga")
    checkout.machine_file = tmp_path / "machine.toml"
    monkeypatch.setattr(checkout, "git", lambda *args: str(tmp_path) if args[0] == "rev-parse" else "")
    with pytest.raises(daemon.CannotUpdate, match="cannot load the settings of the machine"):
        checkout.check_settings("abc123")


@pytest.mark.parametrize("returncode", [0, 1])
def test_settings_check_accepts_only_code_that_loads(tmp_path, monkeypatch, returncode):
    checkout = daemon.Checkout(tmp_path / "vataga")
    checkout.machine_file = tmp_path / "machine.toml"

    def git(*args):
        if args[0] == "rev-parse":
            return str(tmp_path)
        if args[0] == "ls-tree":
            return "vataga/engine/settings.py"
        if args[0] == "-C":
            with tarfile.open(args[4], "w"):
                pass
        return ""

    monkeypatch.setattr(checkout, "git", git)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=returncode, stderr="broken"))
    if returncode:
        with pytest.raises(daemon.CannotUpdate, match="cannot load the settings of the machine"):
            checkout.check_settings("abc123")
    else:
        checkout.check_settings("abc123")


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
    assert [problem.name for problem in machine.unloaded()] == ["alpha"]
    if kind == "core":
        found.shutdown()


def test_a_step_in_flight_uses_its_original_engine_when_the_workflow_breaks(machine):
    found = machine.daemon()
    original = found.engine("alpha")
    machine.set(BROKEN)
    found.reload(force=True)
    found.known["alpha#1"] = SimpleNamespace(repository="alpha")
    found.ran["alpha#1"] = original
    assert found.engine("alpha") is None
    assert found.engine_of_step("alpha#1") is original


@pytest.mark.parametrize("ref", ["release", None])
def test_the_code_is_followed_when_its_repository_does_not_load(machine, ref):
    machine.set(BROKEN + '[daemon]\ncode_repository = "alpha"\n' +
                (f'code_ref = "{ref}"\n' if ref else ""))
    found = machine.daemon()
    found.started_at = "old"
    found.checkout = SimpleNamespace(resolve=lambda remote, branch: "new")
    found.moved_to = "due"
    found.look_at_code()
    assert found.moved_to == ("new" if ref else None)     # with no ref and no base there is no host to ask: nothing stays due
    if not ref:
        found.moved_to = "due"
        found.update_code()                               # nor is an update made
        assert found.exit_code is None


# ---- the agents of a repository that stops while they run

class Agents:
    """An agent runner whose runs the test ends."""

    def __init__(self, root):
        self.root, self.running, self.scrubbed, self.pending = root, set(), [], []

    def poll(self, handle):
        return daemon.RUNNING if handle in self.running else daemon.FINISHED

    def home(self, handle):
        return self.root / handle

    def pending_scrubs(self):
        return self.pending

    def scrub(self, handle, values):
        self.scrubbed.append(handle)
        return True


def with_a_running_agent(machine, kind):
    """A daemon or a core that counts one running agent of alpha#1; `(it, the agents)`."""
    agents = Agents(machine.file.parent / "runs")
    agents.running.add("a1")

    def connect(loaded, repository):
        return SimpleNamespace(loaded=loaded, repository=repository, state=machine.state, agent=agents, command=agents)

    machine.set(pulled=kind == "core")
    journal = Journal("alpha", 1, machine.state)
    journal.append({"workflow": "task", "source": "engine"})
    journal.append({"started": "worker", "handle": "a1"})
    if kind == "daemon":
        found = daemon.Daemon(machine.file, state=machine.state, connect=connect, log=machine.logs.append)
        found.add(refs.parse(found.loaded_of("alpha"), "alpha#1"), "test")
        found.watch_commands()
    else:
        found = Core(machine.file, state=machine.state, connect=connect, log=machine.logs.append, clock=lambda: 0.0)
        found.store = Store(machine.state / "core.db", ttl=60, keep=10)
        found.watch("alpha#1", journal.read())
        found.look_at_runs("alpha#1", 0, 0)
    assert found.held_slots() == 1
    return found, agents


@pytest.mark.parametrize("kind", ["daemon", "core"])
def test_the_running_agents_of_a_stopped_repository_hold_their_slots_until_they_end(machine, kind):
    found, agents = with_a_running_agent(machine, kind)
    machine.set(BROKEN, pulled=kind == "core")
    read_again(found)
    assert found.engine("alpha") is None

    def look():
        if kind == "daemon":
            found.watch_commands()
        else:
            found.look_at_runs("alpha#1", 1, found.flying.get("alpha#1", 0))

    look()
    assert found.held_slots() == 1
    if kind == "core":
        assert [handle for _, handle, _ in found.runs_watched()] == ["a1"]
    agents.running.clear()
    look()
    assert found.held_slots() == 0
    if kind == "core":
        found.shutdown()


@pytest.mark.parametrize("kind", ["daemon", "core"])
def test_a_slotless_workflow_stays_slotless_when_its_repository_stops(machine, kind):
    machine.set("[repositories.alpha.workflows.task]\ntakes_slot = false\n")
    agents = Agents(machine.file.parent / "runs")
    connect = lambda loaded, repository: SimpleNamespace(loaded=loaded)
    found = (daemon.Daemon if kind == "daemon" else Core)(machine.file, state=machine.state, connect=connect, log=machine.logs.append)
    assert found.engine("alpha") is not None
    ref = refs.parse(found.loaded_of("alpha"), "alpha#1")
    machine.set(BROKEN)
    read_again(found)
    if kind == "daemon":
        found.known["alpha#1"] = SimpleNamespace(repository="alpha", ref=ref)
        assert found.takes_slot("alpha#1") is False
    else:
        assert found.takes_slot("alpha", ref) is False
        found.shutdown()


def test_the_core_keeps_the_stop_of_a_task_while_its_repository_does_not_load(machine):
    found, _agents = with_a_running_agent(machine, "core")
    machine.set(BROKEN, pulled=True)
    read_again(found)
    found.rounds.add("alpha#1")
    found.finish_rounds()
    assert found.rounds == {"alpha#1"}
    found.shutdown()


def test_the_leftover_scrub_keeps_the_runs_of_a_stopped_repository(machine):
    machine.set(BROKEN)
    agents = Agents(machine.file.parent / "runs")
    agents.pending = ["a1", "old"]
    Journal("alpha", 1, machine.state).append({"started": "worker", "handle": "a1"})
    found = daemon.Daemon(machine.file, state=machine.state, log=machine.logs.append,
                          connect=lambda loaded, repository: SimpleNamespace(loaded=loaded, repository=repository, state=machine.state, agent=agents))
    found.add(refs.parse(found.loaded_of("beta"), "beta#1"), "test")
    assert found.engine("alpha") is None
    found.scrub_leftovers()
    assert agents.scrubbed == ["old"]

@pytest.mark.parametrize("kind", ["daemon", "core"])
def test_reload_rejects_non_workflow_error_even_if_repository_was_unloaded(machine, kind, monkeypatch):
    machine.set(BROKEN)
    found = running(machine, kind)
    assert found.engine("alpha") is None
    old = found.loaded
    original = found.load

    def load(repository, *args, **kwargs):
        if repository == "alpha":
            raise settings.SettingsError("unrelated settings error")
        return original(repository, *args, **kwargs)

    monkeypatch.setattr(found, "load", load)
    read_again(found)
    assert found.loaded is old
    if kind == "core":
        found.shutdown()


def test_dispatch_steps_healthy_repository_when_another_workflow_does_not_load(machine, tmp_path):
    from tests.engine.test_daemon import Machine, HeldSteps

    world_dir = tmp_path / 'world'
    world_dir.mkdir()
    world = Machine(world_dir)
    machine.set(BROKEN)
    pull(machine.file.parent, "alpha", "beta")
    pool = HeldSteps()
    found = CoreDriver(machine.file, state=machine.state, connect=world.connect, step=world.step, pool=pool, log=machine.logs.append)
    for reference in ("alpha#1", "beta#2"):
        record_event(found.core.store, "retry", reference.partition("#")[0], reference, {}, 0.0)
    found.core.dispatch(found.core.clock())
    assert [args[1].text() for _, _, args in pool.waiting] == ['beta#2']


def answer_of_the_notice(machine, tmp_path, monkeypatch):
    """`engine answer alpha#0 seen` over an open notice of journal 0 of alpha; the exit code."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    Journal("alpha", 0).append({"asked": "a notice", "token": "notice", "options": {}, "head": None, "reason": "why", "source": "daemon"})
    return cli.run_engine_answer(SimpleNamespace(reference="alpha#0", config=machine.file, option="seen", text=None, words=None))


@pytest.mark.parametrize("break_", [of_the_machine, of_the_repository])
def test_the_cli_answers_a_notice_of_a_repository_that_does_not_load(machine, tmp_path, monkeypatch, break_):
    break_(machine)
    assert answer_of_the_notice(machine, tmp_path, monkeypatch) == 0
    entries = Journal("alpha", 0).read()
    assert len(entries) == 2 and entries[-1]["source"] == "owner", entries


def test_the_cli_does_not_answer_over_another_settings_error(machine, tmp_path, monkeypatch, capsys):
    machine.set(BROKEN + '[queue]\nparallel = "many"\n')
    assert answer_of_the_notice(machine, tmp_path, monkeypatch) == 1
    assert "queue.parallel" in capsys.readouterr().err
    assert len(Journal("alpha", 0).read()) == 1


@pytest.mark.parametrize("own", ['works_on = "nonsense"', "bogus = 1"], ids=["check", "flatten"])
def test_a_name_listed_by_default_that_only_a_stopped_repository_defines_is_kept(machine, own):
    machine.set(f'[repositories.alpha.workflows.x]\n{own}\n[repository_defaults]\nenabled_workflows = ["task", "x"]\n')
    for repository in (None, "beta"):
        assert list(machine.load(repository, others_stop=True).broken) == ["alpha"]


def test_a_name_listed_by_default_that_no_repository_defines_refuses_every_load(machine):
    machine.set('[repositories.alpha.workflows.x]\nbogus = 1\n[repository_defaults]\nenabled_workflows = ["task", "y"]\n')
    for repository in (None, "beta"):
        with pytest.raises(settings.SettingsError, match='"y"'):
            machine.load(repository, others_stop=True)
