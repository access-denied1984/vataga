"""`vataga engine role-probe` through the CLI, over the fake Hermes gateway (tests/engine/hermes_client.py)."""
import shutil
import tempfile
from pathlib import Path

import pytest

from vataga import cli
from tests.engine import hermes_client

pytestmark = hermes_client.needs_gateway          # websockets is a declared dependency; an environment without it skips these


@pytest.fixture(autouse=True)
def gateway(tmp_path, monkeypatch):
    short = Path(tempfile.mkdtemp(prefix="p", dir="/tmp"))        # the run's unix socket lives in its state folder
    monkeypatch.setattr("vataga.engine.processes.STATE", short)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    yield
    hermes_client.stop()
    shutil.rmtree(short, ignore_errors=True)


def probe(tmp_path, monkeypatch, *extra):
    client = hermes_client.install(tmp_path, monkeypatch, {"verdict": "go", "data": {}})
    (tmp_path / "engine.toml").write_text('[agent]\nadapter = "hermes"\n' + client)
    folder = tmp_path / "f"
    folder.mkdir()
    return cli.run(["--config", str(tmp_path / "none.toml"), "engine", "role-probe", "--role", "reviewer",
                    "--model", "claude:sonnet", "--folder", str(folder), *extra])


def test_role_probe_prints_verdict_and_session(tmp_path, monkeypatch, capsys):
    assert probe(tmp_path, monkeypatch) == 0
    out = capsys.readouterr().out
    assert '"verdict": "go"' in out and hermes_client.SESSION in out


def test_model_and_default_effort_reach_the_session(tmp_path, monkeypatch):
    probe(tmp_path, monkeypatch)
    [created] = hermes_client.sent("session.create")
    assert created["model"] == "sonnet" and created["reasoning"] == "medium"


def test_effort_option_reaches_the_session(tmp_path, monkeypatch):
    probe(tmp_path, monkeypatch, "--effort", "high")
    assert hermes_client.sent("session.create")[0]["reasoning"] == "high"


def test_probe_prompt_contains_default_languages(tmp_path, monkeypatch):
    probe(tmp_path, monkeypatch)
    prompt = hermes_client.sent("prompt.submit")[0]["text"]
    assert (
        "Write code, code comments and repository documentation in English; commit messages in English; "
        "tracker text (tasks, their comments, tasks you create) in English; "
        "pull request titles, bodies and review replies in English; questions and answers to the owner in English.\n"
    ) in prompt
