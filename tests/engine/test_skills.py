"""Skill sets: roles are told to load working practices through the `Skills` port (vataga/engine/skills.py), chosen by settings."""
from vataga import shipped
import json

import pytest

from vataga import cli
from vataga.engine import describe, settings, skills
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal

from tests.engine import claude_client
from tests.engine.test_run import NUMBER, REPOSITORY, SCRIPT, build, drive, engine_step

WORKER = ["test-driven-development", "systematic-debugging", "verification-before-completion"]


LISTED = {}         # adapter -> what its `describe` lists (a str: the reason it failed)


@pytest.fixture(autouse=True)
def client_listing(monkeypatch):
    """The client's own listing (`describe.of`) replaced by `LISTED`; no client is started."""
    LISTED.clear()
    monkeypatch.setattr(describe, "of", lambda loaded, adapter, client, now: LISTED[adapter] if isinstance(LISTED.get(adapter), str)
                        else {"protocol": 1, "capabilities": {}, "skills": LISTED.get(adapter, [])})


def install(adapter, names):
    LISTED[adapter] = list(names)


def settings_with(tmp_path, extra="", installed=("test-driven-development", "systematic-debugging", "receiving-code-review",
                                                 "verification-before-completion")):
    install("claude", installed)
    (tmp_path / "engine.toml").write_text(extra)
    return settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


def worker_prompt(tmp_path, loaded):
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 5)
    return world, agent, engine


def test_a_worker_with_the_shipped_skills_is_told_to_load_the_three(tmp_path):
    world, agent, engine = worker_prompt(tmp_path, settings_with(tmp_path))
    prompt = agent.started[0]["prompt"]
    assert all(f"`{name}`" in prompt for name in WORKER)
    assert "receiving-code-review" not in prompt


def test_the_reviewer_is_given_no_skill(tmp_path):
    world, agent, engine = worker_prompt(tmp_path, settings_with(tmp_path))
    drive(engine, 4)                                    # the worker's result, its push, the reviewer starts
    assert agent.started[1]["role"] == "reviewer"
    assert "working practices" not in agent.started[1]["prompt"].lower()


def test_each_shipped_role_has_the_skills_of_the_inventory():
    """docs/research/superpowers-by-role.md: the kept skills of each role."""
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    expected = {"worker": WORKER, "fixer": [*WORKER, "receiving-code-review"], "reviewer": [], "pr reviewer": [],
                "qa": ["verification-before-completion"], "triage": ["systematic-debugging", "verification-before-completion"],
                "orchestrator": [], "splitter": []}
    assert {role: loaded.value(f"roles.{role}.skills") for role in expected} == expected


def test_the_adapter_none_adds_no_lines_and_asks_for_no_install(tmp_path):
    world, agent, engine = worker_prompt(tmp_path, settings_with(tmp_path, '[skills]\nadapter = "none"\n', installed=()))
    assert len(agent.started) == 1
    assert not any(name in agent.started[0]["prompt"] for name in WORKER)


def test_a_role_with_no_skills_gets_no_lines(tmp_path):
    world, agent, engine = worker_prompt(tmp_path, settings_with(tmp_path, '[roles.worker]\nskills = []\n', installed=()))
    assert len(agent.started) == 1 and "working practices" not in agent.started[0]["prompt"].lower()


def test_a_missing_skill_starts_no_agent_and_names_it_in_the_inbox(tmp_path):
    loaded = settings_with(tmp_path, installed=("test-driven-development",))
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 4)
    outcome = engine_step(engine)
    assert outcome.decision == Wait("worker") and agent.started == []
    asked = [e for e in Journal(REPOSITORY, NUMBER, tmp_path / "state").read() if "asked" in e]
    assert len(asked) == 1 and asked[0]["asked"] == "worker: missing skills"
    assert "systematic-debugging" in asked[0]["reason"] and "verification-before-completion" in asked[0]["reason"]
    assert "test-driven-development" not in asked[0]["reason"].split("Install")[0]
    assert "claude plugin install superpowers@claude-plugins-official" in asked[0]["reason"]
    engine_step(engine)
    assert len([e for e in Journal(REPOSITORY, NUMBER, tmp_path / "state").read() if "asked" in e]) == 1   # asked once


def test_the_step_starts_once_the_skills_are_installed(tmp_path):
    loaded = settings_with(tmp_path, installed=())
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 4)
    assert engine_step(engine).decision == Wait("worker")
    install("claude", WORKER)
    engine_step(engine)
    assert len(agent.started) == 1


def ready(tmp_path, adapter, names, **listed):
    (tmp_path / "engine.toml").write_text("")
    port = skills.connect(settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR))
    return port.ready(adapter, names, {})


def test_skill_found_by_suffix(tmp_path):
    install("claude", ["superpowers:test-driven-development", "systematic-debugging", "other:verification-before-completion-x"])
    assert ready(tmp_path, "claude", ["test-driven-development", "systematic-debugging", "verification-before-completion"]) \
        == ["verification-before-completion"]


def test_each_agent_is_asked_for_its_own_listing(tmp_path):
    install("hermes", ["systematic-debugging"])
    install("codex", ["test-driven-development"])
    names = ["systematic-debugging", "test-driven-development"]
    assert ready(tmp_path, "hermes", names) == ["test-driven-development"]
    assert ready(tmp_path, "codex", names) == ["systematic-debugging"]


def test_skill_missing_named_with_install_hint(tmp_path):
    loaded = settings_with(tmp_path, installed=("test-driven-development",))
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 4)
    engine_step(engine)
    asked = [e for e in Journal(REPOSITORY, NUMBER, tmp_path / "state").read() if "asked" in e]
    assert "systematic-debugging" in asked[0]["reason"] and "Install: claude plugin install" in asked[0]["reason"]


def test_describe_failure_reason_shown(tmp_path):
    LISTED["claude"] = "the client printed no system/init"
    loaded = settings_with(tmp_path)
    LISTED["claude"] = "the client printed no system/init"
    port = skills.connect(loaded)
    assert port.ready("claude", WORKER, {}) == WORKER
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 4)
    engine_step(engine)
    asked = [e for e in Journal(REPOSITORY, NUMBER, tmp_path / "state").read() if "asked" in e]
    assert agent.started == [] and "the client printed no system/init" in asked[0]["reason"]


def test_dirs_key_refused(tmp_path):
    (tmp_path / "engine.toml").write_text('[skills.superpowers.claude]\ndirs = ["/x"]\n')
    with pytest.raises(settings.SettingsError) as error:
        settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    assert "skills.superpowers.claude.dirs" in str(error.value) and "listing" in str(error.value)


def test_the_shipped_settings_keep_install_and_no_dirs():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    from vataga.engine.agents import NAMES
    for agent in NAMES:
        assert loaded.value(f"skills.superpowers.{agent}.install")


def test_an_unknown_adapter_is_a_settings_error_listing_the_registry(tmp_path):
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "ghost"\n')
    with pytest.raises(settings.SettingsError) as error:
        settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    assert "superpowers" in str(error.value) and "none" in str(error.value)


def test_role_probe_reports_from_describe(tmp_path, monkeypatch, capsys):
    client = claude_client.install(tmp_path, monkeypatch, {"verdict": "disproved", "data": {"reason": "r"}})
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr("vataga.engine.processes.STATE", tmp_path / "state")
    install("claude", ["superpowers:systematic-debugging"])
    (tmp_path / "engine.toml").write_text(client)
    folder = tmp_path / "f"
    folder.mkdir()
    code = cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "role-probe", "--role", "triage",
                    "--model", "claude:sonnet", "--folder", str(folder)])
    out = capsys.readouterr().out
    assert code == 0
    assert "skills triage (superpowers, claude): systematic-debugging installed, verification-before-completion MISSING" in out


def test_transient_listing_failure_is_reported_once(tmp_path, monkeypatch):
    loaded = settings_with(tmp_path)
    answers = iter(["temporary listing failure", {"skills": WORKER}])
    monkeypatch.setattr(describe, "of", lambda *args: next(answers))
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 4)
    engine_step(engine)
    asked = [e for e in Journal(REPOSITORY, NUMBER, tmp_path / "state").read() if "asked" in e]
    assert "temporary listing failure" in asked[0]["reason"]


def test_empty_skills_do_not_query_client(tmp_path, monkeypatch):
    from vataga.engine import probe
    loaded = settings_with(tmp_path, '[roles.worker]\nskills = []\n')
    def forbidden(*args):
        raise AssertionError("client listing was queried")
    monkeypatch.setattr(describe, "of", forbidden)
    assert probe.report_skills("worker", "claude:sonnet", loaded)[0].endswith("none")
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 5)
    assert agent.started


def test_probe_reports_original_listing_failure(tmp_path, monkeypatch):
    from vataga.engine import probe
    loaded = settings_with(tmp_path)
    answers = iter(["temporary listing failure", {"skills": WORKER}])
    monkeypatch.setattr(describe, "of", lambda *args: next(answers))
    line, _ = probe.report_skills("worker", "claude:sonnet", loaded)
    assert "temporary listing failure" in line
