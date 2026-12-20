"""`GET /api/providers`: each provider's verdict, its reading, its runtime and its pause (C11)."""
from datetime import datetime, timedelta, timezone

from vataga.engine import api, runtimes
from tests.engine.test_api_reads import providers_server

UNTIL = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
MACHINE = ('[providers.box]\nkind = "local"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n'
           f'paused_until = "{UNTIL}"\n[providers.far]\nkind = "local"\nurl = "http://127.0.0.1:9"\nmodels = ["m"]\n'
           '[providers.gone]\nkind = "local"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n'
           'paused_until = "2020-01-01T00:00:00+00:00"\n')


def rows(tmp_path, monkeypatch):
    server = providers_server(tmp_path, monkeypatch)
    (tmp_path / "engine.toml").write_text(MACHINE)
    from vataga import shipped
    from vataga.engine import settings
    server.loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    runtimes.update(server.daemon.state, "box", lambda found: {**found, "state": "ready", "url": "http://127.0.0.1:9", "ready_at": UNTIL})
    status, found = api.ROUTES[("GET", "/api/providers")](server, {}, {}, b"")
    assert status == 200
    return {row["name"]: row for row in found}


def test_get_providers_runtime_and_pause(tmp_path, monkeypatch):
    by = rows(tmp_path, monkeypatch)
    assert set(by["box"]) == {"name", "kind", "state", "reason", "reopens", "reading", "runtime", "paused_until"}
    assert by["box"]["runtime"] == {"state": "ready", "url": "http://127.0.0.1:9", "reason": None, "at": UNTIL}
    assert by["box"]["paused_until"] == UNTIL and by["box"]["state"] == "closed"
    assert by["far"]["runtime"] is None and by["far"]["paused_until"] is None
    assert by["gone"]["paused_until"] is None           # an expired pause is no pause
    assert by["claude"]["runtime"] is None and by["claude"]["paused_until"] is None


def test_get_providers_without_state_root(tmp_path, monkeypatch):
    server = providers_server(tmp_path, monkeypatch)
    from vataga import shipped
    from vataga.engine import settings
    (tmp_path / "engine.toml").write_text(MACHINE)
    server.loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    server.daemon.state = None
    monkeypatch.setattr(api.journal, "state_root", lambda: tmp_path / "root")
    status, found = api.ROUTES[("GET", "/api/providers")](server, {}, {}, b"")
    assert status == 200 and {row["name"] for row in found} >= {"box", "far"}
