"""`vataga machine settings <m> show | set <key>=<value> ... | reset <key> ...` over `GET|PUT /api/machines/{m}/settings`."""
import pytest

from vataga import cli, shipped
from vataga.engine import api, settings

LOADED = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
VERSION = "v1"
LEAVES = [{"path": "providers.local.url", "value": "http://127.0.0.1:8080", "layer": "machine"},
          {"path": "providers.local.slots", "value": 2, "layer": "shipped"}]


@pytest.fixture
def asked(monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "load", lambda *a, **k: LOADED)

    def ask(loaded, path, body=None, method=None):
        calls.append((path, body, method))
        if method == "PUT":
            return {"version": "v2", "sections": LEAVES}
        return {"version": VERSION, "sections": LEAVES if "section=" in path else []}
    monkeypatch.setattr(api, "ask_local", ask)
    return calls


def run(*words):
    return cli.main(["machine", "settings", "beta", *words])


def test_cli_show(asked, capsys):
    assert run("show") == 0
    assert asked == [("/api/machines/beta/settings?section=providers", None, "GET")]
    assert capsys.readouterr().out.splitlines() == ["providers.local.url = \"http://127.0.0.1:8080\"\tmachine",
                                                    "providers.local.slots = 2\tshipped"]


def test_cli_show_one_section_and_prefix(asked, capsys):
    assert run("show", "providers.local.slots") == 0
    assert asked[0][0] == "/api/machines/beta/settings?section=providers"
    assert capsys.readouterr().out.splitlines() == ["providers.local.slots = 2\tshipped"]


def test_cli_set_typed_values(asked, capsys):
    assert run("set", "providers.local.slots=3", "providers.local.on=true", "providers.local.name=fast",
               'providers.local.quoted="a b"', 'providers.local.models=["x", "y"]', "providers.local.eq=a=b") == 0
    assert asked[-1] == ("/api/machines/beta/settings", {"version": VERSION, "set": {
        "providers.local.slots": 3, "providers.local.on": True, "providers.local.name": "fast",
        "providers.local.quoted": "a b", "providers.local.models": ["x", "y"], "providers.local.eq": "a=b"}}, "PUT")
    assert "beta: set 6 key(s)" in capsys.readouterr().out


def test_cli_set_needs_key_value(asked, capsys):
    assert run("set", "providers.local.slots") == 1
    assert asked == [] and "key=value" in capsys.readouterr().err


def test_cli_reset(asked, capsys):
    assert run("reset", "providers.local.slots", "providers.local.url") == 0
    assert asked[-1] == ("/api/machines/beta/settings", {"version": VERSION, "reset": ["providers.local.slots", "providers.local.url"]}, "PUT")
    assert "beta: reset 2 key(s)" in capsys.readouterr().out


def test_cli_offline_409_shown(monkeypatch, capsys):
    monkeypatch.setattr(settings, "load", lambda *a, **k: LOADED)

    def refuse(loaded, path, body=None, method=None):
        raise api.LocalRefused("beta offline")
    monkeypatch.setattr(api, "ask_local", refuse)
    assert run("set", "providers.local.slots=3") == 1
    assert "beta offline" in capsys.readouterr().err
    assert run("show") == 1
    assert "beta offline" in capsys.readouterr().err
