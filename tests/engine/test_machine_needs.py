"""`machine.needs`: the list of what the machine needs, who may write it and how it is checked (vataga/engine/machine_check.py)."""
import sys
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import jobs
from vataga.engine import describe, isolation, run, settings, settings_view
from vataga.engine import machine_check
from vataga.engine.fleet import routes
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref
from tests.engine.test_daemon import Inline, Machine, REPOSITORY
from tests.engine.test_daemon import settle

UNMET = machine_check.unmet        # taken at import: the autouse `machine_ready` fixture stubs it for each test
SHIPPED_NEEDS = ["skills", "isolation", "disk", "check program", "deny list"]


@pytest.fixture(autouse=True)
def no_config(monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)


def load(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(text)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def only(tmp_path, text, extra=""):
    """The settings with the shipped needs made to pass and `text` as the need `n`."""
    silenced = "".join(f'[machine.needs."{name}"]\ncheck = "true"\n' for name in SHIPPED_NEEDS)
    return load(tmp_path, f"{silenced}[machine.needs.n]\n{text}\n{extra}")


def unmet(loaded, tmp_path, repositories=None):
    return [cause.key for cause in UNMET(loaded, repositories or {}, tmp_path / "state")]


def test_the_five_needs_are_shipped_and_only_told(tmp_path):
    found = {need.name: need for need in machine_check.needs(load(tmp_path))}
    assert sorted(found) == sorted(SHIPPED_NEEDS)
    assert all(need.check == need.name and need.fix == "" for need in found.values())
    assert [name for name, need in found.items() if need.inside] == ["isolation"]


def test_a_need_the_owner_adds_has_the_defaults(tmp_path):
    found = {need.name: need for need in machine_check.needs(load(tmp_path, '[machine.needs."claude skills"]\ncheck = "true"\n'))}
    need = found["claude skills"]
    assert (need.fix, need.condition, need.inside, need.every, need.timeout) == ("", "", False, 3600, 600)
    assert need.show == {"queue": 0, "inbox": 0, "telegram": 0}


@pytest.mark.parametrize("command, expected", [("true", []), ("false", ["need:n"]), ("no-such-program-xyz", ["need:n"])])
def test_a_command_meets_the_need_by_exit_0(tmp_path, command, expected):
    assert unmet(only(tmp_path, f'check = "{command}"'), tmp_path) == expected


@pytest.fixture
def ran(monkeypatch):
    """The commands the checks would run, each with its timeout; the command `probe` is over it."""
    seen = []
    monkeypatch.setattr(machine_check, "_run", lambda command, timeout, *args: seen.append((command, timeout)) or ("too long" if command == "probe" else None, ""))
    return seen


def test_a_check_is_held_to_the_timeout_of_its_need(tmp_path, ran):
    assert unmet(only(tmp_path, 'check = "probe"\ntimeout = 7'), tmp_path) == ["need:n"]
    assert ("probe", 7) in ran


def test_a_command_over_its_timeout_is_killed():
    why, _ = machine_check._run("sleep 30", 0.05)
    assert "longer than 0.05 seconds" in why


def test_a_check_runs_no_command_that_mends(tmp_path):
    assert unmet(only(tmp_path, f'check = "false"\nfix = "touch {tmp_path / "mended"}"'), tmp_path) == ["need:n"]
    assert not (tmp_path / "mended").exists()


@pytest.fixture
def boundary(monkeypatch):
    """A boundary that only marks what runs inside it."""
    monkeypatch.delenv("INSIDE", raising=False)
    monkeypatch.setitem(isolation.ADAPTERS, "bwrap", lambda loaded, argv, env, writable, readable=(): ["env", "INSIDE=1", *argv])


ISOLATED = '[isolation]\nadapter = "bwrap"\nrequire = "all"\n'


@pytest.mark.parametrize("command, expected", [('test -n "$INSIDE"', []), ('test -z "$INSIDE"', ["need:n"])])
def test_a_need_checked_inside_the_isolation_is_judged_there(tmp_path, boundary, command, expected):
    loaded = only(tmp_path, f"check = '{command}'\ninside = true", ISOLATED)
    assert unmet(loaded, tmp_path, {"demo": loaded}) == expected


@pytest.mark.parametrize("text, extra", [
    ("", '[isolation]\nadapter = "bwrap"\n'),                 # no run of the repository is isolated
    ("", '[isolation]\nrequire = "all"\n'),                   # no boundary: no run starts (`run.boundary_wait`)
    ("for = \"repository == 'other'\"", ISOLATED)])
def test_a_need_inside_is_not_run_for_a_repository_with_no_such_run(tmp_path, boundary, text, extra):
    loaded = only(tmp_path, f'check = "false"\ninside = true\n{text}', extra)
    assert unmet(loaded, tmp_path, {"demo": loaded}) == []


def test_a_need_inside_is_held_to_its_own_timeout(tmp_path, boundary, ran):
    loaded = only(tmp_path, 'check = "probe"\ninside = true\ntimeout = 7', ISOLATED)
    assert unmet(loaded, tmp_path, {"demo": loaded}) == ["need:n"]
    assert ("probe", 7) in ran


@pytest.mark.parametrize("fails", [False, True])
def test_the_isolation_check_starts_the_python_inside(tmp_path, monkeypatch, fails):
    def adapter(loaded, argv, env, writable, readable=()):
        return ["sh", "-c", "echo no encodings >&2; exit 1"] if fails else argv
    monkeypatch.setitem(isolation.ADAPTERS, "bwrap", adapter)
    loaded = only(tmp_path, 'check = "isolation"', ISOLATED)
    found = UNMET(loaded, {"demo": loaded}, tmp_path / "state", ["n"])        # the shipped need `isolation` is inside too
    assert [cause.key for cause in found] == (["need:n"] if fails else [])
    if fails:
        assert sys.executable in found[0].text and "no encodings" in found[0].text and "demo" in found[0].text


@pytest.mark.parametrize("listed, expected", [
    (["test-driven-development", "systematic-debugging", "verification-before-completion", "receiving-code-review"], []),
    ([], ["need:n"])])
def test_the_skills_check_asks_the_client_listing(tmp_path, monkeypatch, listed, expected):
    monkeypatch.setattr(describe, "of", lambda *args: {"protocol": 1, "capabilities": {}, "skills": listed})
    loaded = only(tmp_path, 'check = "skills"')
    assert unmet(loaded, tmp_path, {"demo": loaded}) == expected


def test_the_skills_check_asks_the_agent_of_every_model_of_a_role(tmp_path, monkeypatch):
    every = ["test-driven-development", "systematic-debugging", "verification-before-completion", "receiving-code-review"]
    monkeypatch.setattr(describe, "of", lambda loaded, adapter, *args: {
        "protocol": 1, "capabilities": {}, "skills": [] if adapter == "codex" else every})
    loaded = only(tmp_path, 'check = "skills"', '[roles.worker]\nmodels = ["claude:sonnet", "codex:terra"]\n')
    [cause] = UNMET(loaded, {"demo": loaded}, tmp_path / "state")
    assert "codex agent lacks" in cause.text and "claude agent lacks" not in cause.text
    assert "Install" in cause.text


@pytest.mark.parametrize("check", ["skills", "check program", "deny list"])
def test_a_check_of_the_engine_looks_only_where_the_need_is_for(tmp_path, monkeypatch, check):
    monkeypatch.setattr(describe, "of", lambda *args: {"protocol": 1, "capabilities": {}, "skills": []})
    monkeypatch.setattr(machine_check, "checks", lambda loaded, repository: [machine_check.Cause("checks:x", "x is missing")])
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(tmp_path / "none.txt"))
    loaded = only(tmp_path, f'check = "{check}"\nfor = "repository == \'other\'"', "[repositories.demo]\npublic = true\n")
    assert unmet(loaded, tmp_path, {"demo": loaded}) == []


@pytest.mark.parametrize("public, listed, expected", [(True, False, ["need:n"]), (True, True, []), (False, False, [])])
def test_the_deny_list_check_matters_for_a_public_repository(tmp_path, monkeypatch, public, listed, expected):
    terms = tmp_path / "deny_terms.txt"
    if listed:
        terms.write_text("secret\n")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(terms))
    loaded = only(tmp_path, 'check = "deny list"', f"[repositories.demo]\npublic = {str(public).lower()}\n")
    assert unmet(loaded, tmp_path, {"demo": loaded}) == expected


def test_the_disk_and_check_program_checks_are_the_ones_of_the_machine_check(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_check, "disk", lambda loaded, places: [machine_check.Cause("disk:tmp", "tmp is full")])
    monkeypatch.setattr(machine_check, "checks", lambda loaded, repository: [machine_check.Cause("checks:x", f"{repository}: x is missing")])
    loaded = only(tmp_path, 'check = "disk"', '[machine.needs.m]\ncheck = "check program"\n')
    found = UNMET(loaded, {"demo": loaded}, tmp_path / "state")
    assert [(cause.key, cause.text) for cause in found] == [("need:n", "tmp is full"), ("need:m", "demo: x is missing")]


@pytest.mark.parametrize("text, said", [
    ('fix = "true"', "check"),
    ('check = "true"\nevery = 0', "at least 1"),
    ('check = "true"\ntimeout = 0', "at least 1"),
    ('check = "true"\nshow = {{ web = 0 }}', "not one of"),
    ('check = "true"\nfor = "agent =="', "not a condition"),
    ('check = "true"\nfor = "task == 1"', "task"),
    ('check = "true"\nfor = "touched(\'a\')"', "touched")])
def test_a_need_that_cannot_be_read_is_refused(tmp_path, text, said):
    with pytest.raises(settings.SettingsError, match=said):
        load(tmp_path, f"[machine.needs.n]\n{text.replace('{{', '{').replace('}}', '}')}\n")


def test_a_condition_over_the_four_names_is_taken(tmp_path):
    load(tmp_path, """[machine.needs.n]\ncheck = "true"\nfor = "agent == 'claude' && role != 'qa' && repository == 'a' && workflow == 'b'"\n""")


@pytest.mark.parametrize("file", ["engine/demo.toml", "fleet/demo.toml"])
def test_only_the_machines_own_file_writes_a_need(tmp_path, file):
    """`engine/`: the settings repository; `fleet/`: what a hub sent, kept after `hub promote`."""
    folder = tmp_path / "machine"
    folder.mkdir()
    if file.startswith("engine/"):
        repo = tmp_path / "repo"
        (repo / "engine").mkdir(parents=True)
        (repo / file).write_text('[machine.needs.n]\ncheck = "true"\n')
        (folder / "machine.toml").write_text(f'config_repo = "{repo}"\n')
    else:
        (folder / "fleet").mkdir()
        (folder / file).write_text('[machine.needs.n]\ncheck = "true"\n')
    with pytest.raises(settings.SettingsError, match="machine.needs.n.check"):
        settings.load("demo", folder / "machine.toml", shipped=shipped.DIR)


def context(tmp_path, listener, text=""):
    return settings_view.Context(listener, load(tmp_path, text))


@pytest.mark.parametrize("set_, reset", [
    ({"machine.needs.skills.fix": "x"}, []), ({"machine.needs.new.check": "x"}, []), ({}, ["machine.needs.skills.fix"]),
    ({}, ["machine.needs.skills"]), ({}, ["machine.needs"]), ({}, ["machine"])])
def test_the_public_listener_writes_no_need_whatever_public_readonly_says(tmp_path, set_, reset):
    open_ = '[web]\npublic_readonly = []\nsettings_edit = ["local", "public"]\n[machine.needs.skills]\nfix = "true"\n'
    with pytest.raises(settings_view.Refused) as refused:
        settings_view.check_edit(context(tmp_path, "public", open_), set_, reset)
    assert refused.value.status == 403
    settings_view.check_edit(context(tmp_path, "local", open_), set_, reset)


@pytest.mark.parametrize("table", ["machine", "machine.needs", "machine.needs.skills"])
def test_the_public_listener_resets_no_table_of_needs_of_another_machine(tmp_path, table):
    with pytest.raises(settings_view.Refused):
        routes.check_public_tables(load(tmp_path, "[web]\npublic_readonly = []\n"), [table])


@pytest.mark.parametrize("listener, readonly", [("public", True), ("local", False)])
def test_the_page_shows_a_need_as_the_listener_may_write_it(tmp_path, listener, readonly):
    load(tmp_path, '[web]\npublic_readonly = []\nsettings_edit = ["local", "public"]\n')
    body = settings_view.view(tmp_path / "machine.toml", None, listener, section="machine", state=tmp_path / "state")
    found = {entry["path"]: entry for entry in body["sections"]}
    assert found["machine.needs.skills.check"]["readonly"] is readonly


def test_the_daemon_checks_the_needs_once_when_it_starts(tmp_path, monkeypatch):
    seen, said = [], []
    monkeypatch.setattr(machine_check, "unmet", lambda *args: seen.append(args) or [machine_check.Cause("need:n", "n is missing")])
    found = Machine(tmp_path).core()
    found.log = said.append
    settle(found)
    settle(found)
    assert len(seen) == 1
    assert found.core.keeper.unmet == {"n": "n is missing"}
    assert any("n is missing" in line for line in said)


def test_a_check_of_the_needs_that_fails_does_not_stop_the_daemon(tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("boom")
    monkeypatch.setattr(machine_check, "unmet", broken)
    said = []
    found = Machine(tmp_path).core()
    found.log = said.append
    settle(found)
    assert any("boom" in line for line in said)


def test_the_needs_are_checked_for_a_pulled_repository_too(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(machine_check, "unmet", lambda loaded, repositories, *args: seen.append(list(repositories)) or [])
    found = Machine(tmp_path).core()
    found.tick()
    assert seen[-1:] == [found.served()] and seen[-1]


@pytest.mark.parametrize("holder, used", [("here", True), ("elsewhere", False), (None, False)])
def test_a_run_of_the_core_uses_a_need(tmp_path, monkeypatch, holder, used):
    found = Machine(tmp_path).core()
    here = settings.machine_name(found.loaded)
    lease = holder and SimpleNamespace(executor=SimpleNamespace(machine=here if holder == "here" else "other"))
    held = [SimpleNamespace(reference="demo#1", executor=lease.executor)] if lease else []
    monkeypatch.setattr(found.core.store, "leases", lambda: held)
    assert jobs.in_use(found.core, SimpleNamespace(condition="")) is used


@pytest.mark.parametrize("state, known, stopped, used", [
    (run.RUNNING, True, False, True), (run.FINISHED, True, False, False),
    (run.RUNNING, False, False, True),       # not discovered yet, as after a restart
    (run.RUNNING, True, True, True),         # the repository stopped, its command goes on
])
def test_a_command_that_runs_uses_a_need(tmp_path, monkeypatch, state, known, stopped, used):
    machine = Machine(tmp_path)
    found = machine.core()
    assert found.core.engine(REPOSITORY) is not None      # connected once
    if known:
        found.add(Ref(REPOSITORY, "task", "1"), "test")
    if stopped:
        monkeypatch.setattr(found.core, "engine", lambda repository: None)
    Journal(REPOSITORY, 1, machine.state).append({"started": "checks", "handle": "c1", "runs": "command"})
    monkeypatch.setattr(run, "command_runner", lambda engine: SimpleNamespace(poll=lambda handle: state))
    assert jobs.in_use(found.core, SimpleNamespace(condition="")) is used
