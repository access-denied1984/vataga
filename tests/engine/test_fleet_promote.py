"""`vataga hub promote` (F-T1): this runner becomes the hub with a higher term; `vataga hub status`."""
import hashlib
import json
import shutil
import socket
import tomllib
from types import SimpleNamespace

import pytest

from vataga import cli, shipped
from vataga.engine import api, daemon as daemon_, settings
from vataga.engine.fleet import routes, runner as runner_, store, writers

TOKEN_A = "synthetic-token-of-alpha-0001"
SHA = {"alpha": hashlib.sha256(TOKEN_A.encode()).hexdigest(), "beta": "b" * 64, "gamma": "c" * 64}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def write_settings(folder, hub="", listen="http://hub.example:8080", port=True, name="beta"):
    text = f'[machine]\nname = "{name}"\n[api]\ntoken_file = "{folder / "api.token"}"\n[hub]\n'
    text += f'url = "http://127.0.0.1:9"\n' if hub == "" else hub
    if port:
        text += f"port = {free_port()}\n"
    if listen:
        text += f'listen_url = "{listen}"\n'
    (folder / "engine.toml").write_text(text)


def load(folder):
    return settings.load(None, folder / "machine.toml", shipped=shipped.DIR)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return tmp_path


def make_server(folder, term=(3, "alpha"), exit_code=None):
    state = folder / "state"
    root = store.folder(state)
    root.mkdir(parents=True)
    saved = {"leases": {}, "term": list(term) if term else None, "tokens": dict(SHA), "writers": {"owner/app": "gamma"}}
    store.write(root, runner_.STATE_FILE, saved)
    daemon = SimpleNamespace(state=state, machine_file=folder / "machine.toml", exit_code=exit_code, log=lambda *a: None)
    server = api.Server(daemon, load(folder), ports=(0, 0))
    server.start()
    return server


def promote(server):
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "POST", "/api/hub/promote", {}, headers, b"{}")
    return status, json.loads(content)


@pytest.mark.parametrize("missing", ["port", "listen"])
def test_promote_without_settings_is_409(folder, missing):
    write_settings(folder, port=missing != "port", listen="" if missing == "listen" else "http://hub.example:8080")
    server = make_server(folder)
    try:
        assert promote(server) == (409, {"error": "set hub.port and hub.listen_url first"})
        assert store.term(server.state) is None and server.daemon.exit_code is None
    finally:
        server.stop()


def test_promote_sets_term_rows_writers_and_unsets_hub_url(folder):
    write_settings(folder)
    server = make_server(folder)
    try:
        status, body = promote(server)
        assert status == 200 and body["term"] == [4, "beta"]
        assert store.term(server.state) == (4, "beta")
        machines = store.machines(server.state)
        assert {name: row.token_sha256 for name, row in machines.items() if name != "beta"} == {"alpha": SHA["alpha"], "gamma": SHA["gamma"]}
        assert writers.table(server.state) == {"owner/app": "gamma"}
        assert "url" not in tomllib.loads((folder / "engine.toml").read_text())["hub"]
        assert server.daemon.exit_code == daemon_.RESTART_CODE
        assert TOKEN_A not in json.dumps(body)
        assert not any(TOKEN_A in path.read_text() for path in server.state.rglob("*") if path.is_file())
        assert TOKEN_A not in (folder / "engine.toml").read_text()
    finally:
        server.stop()


def test_term_is_persisted_before_the_settings_change(folder, monkeypatch):
    write_settings(folder)
    server = make_server(folder)
    seen = []
    real = routes.machine_file.transaction

    def spy(*args, **kwargs):
        seen.append(store.term(server.state))
        return real(*args, **kwargs)
    monkeypatch.setattr(routes.machine_file, "transaction", spy)
    try:
        assert promote(server)[0] == 200
        assert seen == [(4, "beta")]
    finally:
        server.stop()


def test_crash_between_term_and_settings_yields_the_same_term(folder, monkeypatch):
    write_settings(folder)
    server = make_server(folder)
    try:
        def crash(*args, **kwargs):
            raise OSError("disk gone")
        with monkeypatch.context() as patch:
            patch.setattr(routes.machine_file, "transaction", crash)
            with pytest.raises(OSError):
                promote(server)
        assert store.term(server.state) == (4, "beta")
        assert "url" in tomllib.loads((folder / "engine.toml").read_text())["hub"]
        assert server.daemon.exit_code is None
        status, body = promote(server)
        assert status == 200 and body["term"] == [4, "beta"] and store.term(server.state) == (4, "beta")
        assert writers.table(server.state) == {"owner/app": "gamma"}
    finally:
        server.stop()


def test_promote_without_a_term_seen_starts_at_one(folder):
    write_settings(folder)
    server = make_server(folder, term=None)
    try:
        assert promote(server)[1]["term"] == [1, "beta"]
    finally:
        server.stop()


def test_promote_on_a_hub_is_refused(folder):
    write_settings(folder, hub="")
    text = (folder / "engine.toml").read_text().replace('url = "http://127.0.0.1:9"\n', "")
    (folder / "engine.toml").write_text(text)
    server = make_server(folder)
    try:
        assert promote(server)[0] == 409 and store.term(server.state) is None
    finally:
        server.stop()


def test_runner_keeps_token_hashes_and_writers_from_answers(folder):
    write_settings(folder)
    state = folder / "state"
    (state / "fleet").mkdir(parents=True)
    run = runner_.Runner(load(folder), state, folder / "machine.toml")
    run.apply(SimpleNamespace(reload=lambda **k: None), {"term": [5, "alpha"], "tokens": SHA, "writers": {"r": "alpha"}})
    saved = store.read(store.folder(state), runner_.STATE_FILE, {})
    assert saved["tokens"] == SHA and saved["term"] == [5, "alpha"] and saved["writers"] == {"r": "alpha"}
    again = runner_.Runner(load(folder), state, folder / "machine.toml")
    assert again.tokens == SHA


def test_the_poll_answer_names_the_machines_with_their_hashes(folder):
    from vataga.engine.fleet import channel
    write_settings(folder, port=True)
    state = folder / "state"
    store.save_machine(state, store.Machine("alpha", SHA["alpha"], store.now_text(), None))
    row = store.machines(state)["alpha"]
    from datetime import datetime, timezone
    found = channel.answer(state, load(folder), row, {}, datetime.now(timezone.utc), None)
    assert found["tokens"] == {"alpha": SHA["alpha"]}


def test_cli_promote_prints_the_term_and_exits_0(folder, monkeypatch, capsys):
    write_settings(folder)
    monkeypatch.setattr(api, "ask_local", lambda loaded, path, body=None, method=None: {"term": [4, "beta"], "hub_url": "http://hub.example:8080"})
    args = SimpleNamespace(config=folder / "machine.toml")
    assert cli.run_hub_promote(args) == 0
    out = capsys.readouterr().out
    assert "4" in out and "beta" in out


def test_cli_promote_refused_exits_1(folder, monkeypatch, capsys):
    write_settings(folder, listen="")

    def refuse(loaded, path, body=None, method=None):
        raise api.LocalRefused("set hub.port and hub.listen_url first")
    monkeypatch.setattr(api, "ask_local", refuse)
    assert cli.run_hub_promote(SimpleNamespace(config=folder / "machine.toml")) == 1
    assert "set hub.port and hub.listen_url first" in capsys.readouterr().err


def test_cli_status_prints_role_term_and_url(folder, monkeypatch, capsys):
    write_settings(folder, hub='url = "http://127.0.0.1:9"\n', port=False, listen="")
    monkeypatch.setattr("vataga.engine.journal.state_root", lambda: folder / "state")
    make_server(folder).stop()
    assert cli.run_hub_status(SimpleNamespace(config=folder / "machine.toml")) == 0
    out = capsys.readouterr().out
    assert "runner" in out and "3" in out and "alpha" in out and "http://127.0.0.1:9" in out
    assert TOKEN_A not in out


# F-T2: runners follow a higher term and refuse a lower one

class OldHub:
    """A hub that answers every poll `409` with the given body (what `routes.handle_poll` answers a poll of a higher term)."""

    def __init__(self, body):
        import http.server
        import threading
        seen = self.polls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.rfile.read(int(self.headers["Content-Length"])))
                data = json.dumps(body).encode()
                self.send_response(409)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def follower(folder, term, url):
    write_settings(folder, hub=f'url = "{url}"\n', port=False, listen="", name="gamma")
    (folder / "hub-token").write_text("synthetic-token-of-gamma-0001\n")
    with open(folder / "engine.toml", "a") as handle:
        handle.write(f'token_file = "{folder / "hub-token"}"\n')
    state = folder / "state"
    root = store.folder(state)
    root.mkdir(parents=True)
    store.write(root, runner_.STATE_FILE, {"leases": {}, "term": list(term), "runner_epoch": "a" * 32})
    return runner_.Runner(load(folder), state, folder / "machine.toml")


def hub_url_of(folder):
    return tomllib.loads((folder / "engine.toml").read_text())["hub"]["url"]


@pytest.mark.parametrize("held, moves", [((3, "alpha"), True), ((4, "alpha"), True), ((4, "gamma"), False), ((5, "alpha"), False)])
def test_a_409_with_a_higher_term_moves_hub_url_and_the_poll_goes_there(folder, held, moves):
    new = OldHub({"term": [4, "beta"], "hub_url": "http://127.0.0.1:9"})
    try:
        run = follower(folder, held, new.url)
        with pytest.raises(runner_.Moved if moves else Exception):
            run.exchange()
        assert hub_url_of(folder) == ("http://127.0.0.1:9" if moves else new.url)
        if moves:
            assert run.url == "http://127.0.0.1:9"
    finally:
        new.close()


def test_a_runner_of_alpha_is_redirected_to_beta_and_polls_there(folder):
    alpha = OldHub({"term": [4, "beta"], "hub_url": ""})
    beta = OldHub({"term": [4, "beta"], "hub_url": ""})
    try:
        run = follower(folder, (3, "alpha"), alpha.url)
        run.redirected(4, "beta", beta.url)
        assert hub_url_of(folder) == beta.url
        with pytest.raises(Exception):
            run.exchange()
        assert len(beta.polls) == 1 and not alpha.polls
    finally:
        alpha.close()
        beta.close()


def test_a_409_without_a_url_or_with_a_malformed_body_changes_nothing(folder):
    for body in ({"term": [9, "beta"], "hub_url": ""}, {"term": "x", "hub_url": "http://h"}, {"term": [9, "beta"], "hub_url": 5}, ["x"]):
        old = OldHub(body)
        try:
            run = follower(folder, (3, "alpha"), old.url)
            with pytest.raises(Exception) as caught:
                run.exchange()
            assert not isinstance(caught.value, runner_.Moved) and hub_url_of(folder) == old.url
        finally:
            old.close()
            shutil.rmtree(folder / "state")


def test_simultaneous_promotes_settle_on_the_higher_number_and_name(folder):
    gamma = OldHub({"term": [4, "gamma"], "hub_url": "http://127.0.0.1:9"})
    try:
        run = follower(folder, (4, "beta"), gamma.url)
        with pytest.raises(runner_.Moved):
            run.exchange()                      # (4, "gamma") > (4, "beta")
        run.term = (4, "gamma")
        run.url = None
        write_settings(folder, hub=f'url = "{gamma.url}"\n', port=False, listen="", name="gamma")
        run.loaded = load(folder)
        with pytest.raises(Exception) as caught:
            run.exchange()                      # (4, "gamma") is not above (4, "gamma")
        assert not isinstance(caught.value, runner_.Moved)
    finally:
        gamma.close()


@pytest.mark.parametrize("kind", sorted(runner_.HANDLERS))
def test_every_command_with_a_lower_term_is_refused(folder, kind, monkeypatch):
    write_settings(folder)
    run = runner_.Runner(load(folder), folder / "state", folder / "machine.toml")
    run.term = (4, "beta")
    called = []
    daemon = SimpleNamespace(fleet=run, log=lambda *a: None)
    monkeypatch.setitem(runner_.HANDLERS, kind, lambda *a: called.append(kind) or ("ok", {}))
    run.run_command(daemon, "c1", kind, {"term": [3, "alpha"]})
    run.run_command(daemon, "c2", kind, {"term": [4, "beta"]})
    outcomes = {row["id"]: row["outcome"] for row in run.results}
    assert outcomes["c1"] == "refused" and outcomes["c2"] == "ok" and called == [kind]
