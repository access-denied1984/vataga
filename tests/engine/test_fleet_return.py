"""The former hub learns the new term and becomes a runner (C17)."""
import hashlib
import json
import os
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import settings
from vataga.engine.fleet import hub as hub_, keys, routes, store

from tests.engine.former_hub_support import HERE, TOKEN, call, free_port, load, old_hub, promoted, sha  # noqa: F401



@pytest.fixture
def former(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    process = subprocess.Popen([sys.executable, str(HERE / "former_hub_daemon.py"), str(folder)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, "PYTHONPATH": str(HERE.parent.parent)})
    for _ in range(200):
        if (folder / "port").exists() and (folder / "port").read_text():
            break
        time.sleep(0.05)
    else:
        process.kill()
        raise AssertionError(process.communicate()[1].decode())
    url = f"http://127.0.0.1:{(folder / 'port').read_text()}"

    def finish():
        (folder / "stop").write_text("")
        process.wait(timeout=20)
        return process.stdout.read().decode() + process.stderr.read().decode(), (folder / "exit-code").read_text()

    yield SimpleNamespace(folder=folder, url=url, finish=finish, process=process)
    if process.poll() is None:
        process.kill()

def test_the_former_hub_is_demoted_and_its_leaves_are_kept(former, tmp_path):
    hub, state, daemon = promoted(tmp_path / "beta", former.url)
    hub.tell_former(daemon)
    hub.notice.join(20)
    output, code = former.finish()
    assert code == "75"
    engine = tomllib.loads((former.folder / "engine.toml").read_text())
    assert engine["hub"]["url"] == "https://beta.example:2" and engine["hub"]["port"] > 0 and "lease_ttl" not in engine["hub"]
    saved = sorted((former.folder / "fleet").glob("former-hub-*.toml"))
    assert len(saved) == 1 and tomllib.loads(saved[0].read_text()) == {"hub": {"lease_ttl": 77}}
    assert store.term(former.folder / "state") == (4, "beta")
    assert not (store.folder(state) / hub_.FORMER_FILE).exists()
    assert all(secret not in output for secret in TOKEN.values())


def test_runners_of_the_former_hub_are_redirected_by_its_409(former, tmp_path):
    hub, _, daemon = promoted(tmp_path / "beta", former.url)
    hub.tell_former(daemon)
    hub.notice.join(20)
    time.sleep(0.2)
    status, body = call(former.url, "poll", TOKEN["gamma"], {"machine": "gamma", "term": [3, "alpha"]})
    former.finish()
    assert (status, body) == (409, {"term": [4, "beta"], "hub_url": "https://beta.example:2"})


@pytest.mark.parametrize("term", [(3, "alpha"), (2, "zed"), (3, "aaa")])
def test_an_equal_or_lower_term_is_refused_with_409(former, term):
    answer = call(former.url, "term", TOKEN["beta"], {"term": list(term), "hub_url": "https://beta.example:2"})
    output, code = former.finish()
    assert answer == (409, {"term": [3, "alpha"]})
    assert code == "None" and "former-hub" not in str(list((former.folder).rglob("*")))
    assert tomllib.loads((former.folder / "engine.toml").read_text())["hub"]["lease_ttl"] == 77


def test_a_notice_without_a_machine_token_is_refused(former):
    assert call(former.url, "term", "synthetic-wrong-token", {"term": [4, "beta"], "hub_url": "http://x"})[0] == 401
    former.finish()


def test_a_machine_cannot_send_a_term_of_another_machine(former):
    assert call(former.url, "term", TOKEN["gamma"], {"term": [99, "gamma-x"], "hub_url": "http://evil.example"})[0] == 403
    assert call(former.url, "term", TOKEN["gamma"], {"term": [99, "beta"], "hub_url": "http://evil.example"})[0] == 403
    output, code = former.finish()
    assert code == "None" and tomllib.loads((former.folder / "engine.toml").read_text())["hub"]["lease_ttl"] == 77


def test_a_malformed_notice_is_400(former):
    assert call(former.url, "term", TOKEN["beta"], {"term": "4", "hub_url": "http://x"})[0] == 400
    former.finish()


def test_an_earlier_saved_file_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    old_hub(tmp_path / "a")
    loaded = load(tmp_path / "a")
    moment = __import__("datetime").datetime(2026, 1, 2, 3, 4, 5, tzinfo=__import__("datetime").timezone.utc)
    first = keys.set_aside(tmp_path / "a", loaded, moment)[1]
    first.write_text("# the owner edited this\n")
    second = keys.set_aside(tmp_path / "a", loaded, moment)[1]
    assert first != second and first.read_text() == "# the owner edited this\n" and first.name.startswith("former-hub-20260102T030405Z")


def test_the_saved_file_survives_the_next_write_of_fleet_keys(tmp_path):
    root = tmp_path / "fleet"
    root.mkdir()
    (root / "former-hub-20260102T030405Z.toml").write_text("x = 1\n")
    (root / "gone.toml").write_text("y = 1\n")
    keys.write(tmp_path, {"": ""})
    assert [file.name for file in root.glob("*.toml")] == ["former-hub-20260102T030405Z.toml"]


def test_an_equal_term_is_refused_even_if_the_url_has_not_been_changed(former):
    store.set_term(former.folder / "state", 4, "beta", "https://beta.example:2")
    assert call(former.url, "term", TOKEN["beta"], {"term": [4, "beta"], "hub_url": "https://beta.example:2"}) == (409, {"term": [4, "beta"]})
    _, code = former.finish()
    assert code == "None"


def test_a_higher_term_is_recorded_when_url_is_already_current(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    file = folder / "engine.toml"
    file.write_text(file.read_text().replace("[hub]\n", '[hub]\nurl = "http://127.0.0.1:23456"\n').replace("lease_ttl = 77\n", ""))
    from vataga.engine import api
    daemon = SimpleNamespace(state=folder / "state", machine_file=folder / "machine.toml", exit_code=None, log=lambda *a: None)
    server = api.Server(daemon, load(folder), ports=(0, 0))
    server.start()
    try:
        answer = call(f"http://127.0.0.1:{server.hub_port}", "term", TOKEN["beta"], {"term": [4, "beta"], "hub_url": "http://127.0.0.1:23456"})
        assert answer == (200, {"ok": True})
        assert store.term(folder / "state") == (4, "beta")
    finally:
        server.stop()


def test_an_unreachable_former_hub_is_tried_again_after_retry_wait(tmp_path):
    hub, state, daemon = promoted(tmp_path / "beta", f"http://127.0.0.1:{free_port()}")
    hub.tell_former(daemon)
    hub.notice.join(20)
    assert (store.folder(state) / hub_.FORMER_FILE).exists()
    hub.tell_former(daemon)                                  # within retry_wait: no new request
    assert hub.noticed_at is not None


def test_the_step_does_not_wait_for_the_former_hub(tmp_path, monkeypatch):
    import threading
    release = threading.Event()
    monkeypatch.setattr(hub_.urllib.request, "urlopen", lambda *a, **k: (release.wait(20), (_ for _ in ()).throw(OSError("gone")))[1])
    hub, _, daemon = promoted(tmp_path / "beta", "http://127.0.0.1:9")
    started = time.monotonic()
    hub.tell_former(daemon)
    assert time.monotonic() - started < 2 and hub.notice.is_alive()
    release.set()
    hub.notice.join(20)


def test_an_answer_to_an_old_notice_keeps_a_new_promotion(former, tmp_path, monkeypatch):
    import threading
    release = threading.Event()
    opened = threading.Event()
    urlopen = urllib.request.urlopen

    def delayed(*args, **kwargs):
        opened.set()
        assert release.wait(20)
        return urlopen(*args, **kwargs)

    hub, state, daemon = promoted(tmp_path / "beta", former.url)
    monkeypatch.setattr(hub_.urllib.request, "urlopen", delayed)
    hub.tell_former(daemon)
    assert opened.wait(10)
    newer = {"term": [5, "beta"], "url": "http://new-former.example:1"}
    with store.locked(state) as root:
        store.write(root, hub_.FORMER_FILE, newer)
    release.set()
    hub.notice.join(20)
    former.finish()
    assert store.read(store.folder(state), hub_.FORMER_FILE, None) == newer


def test_a_notice_with_a_missing_term_does_not_interrupt_the_hub(tmp_path):
    hub, state, daemon = promoted(tmp_path / "beta", "http://127.0.0.1:9")
    with store.locked(state) as root:
        store.write(root, hub_.FORMER_FILE, {"url": "http://127.0.0.1:9"})
    hub.tell_former(daemon)
    assert hub.notice is None


def test_a_runner_of_the_former_hub_is_repointed(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    file = folder / "engine.toml"
    file.write_text(file.read_text().replace("[hub]\n", '[hub]\nurl = "http://127.0.0.1:9"\n').replace("lease_ttl = 77\n", ""))
    process = subprocess.Popen([sys.executable, str(HERE / "former_hub_daemon.py"), str(folder)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, "PYTHONPATH": str(HERE.parent.parent)})
    try:
        for _ in range(200):
            if (folder / "port").exists() and (folder / "port").read_text():
                break
            time.sleep(0.05)
        url = f"http://127.0.0.1:{(folder / 'port').read_text()}"
        status, body = call(url, "term", TOKEN["beta"], {"term": [4, "beta"], "hub_url": "https://beta.example:2"})
        (folder / "stop").write_text("")
        process.wait(timeout=20)
    finally:
        if process.poll() is None:
            process.kill()
    assert (status, body) == (200, {"ok": True})
    assert tomllib.loads(file.read_text())["hub"]["url"] == "https://beta.example:2"
    assert (folder / "exit-code").read_text() == "75" and store.term(folder / "state") == (4, "beta")


def test_real_cores_promote_and_the_former_hub_and_runner_reconnect(tmp_path, monkeypatch):
    """Promotion and both redirects survive actual exits and starts of the cores."""
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    from vataga.engine.fleet import runner as runner_

    alpha, beta, gamma = (tmp_path / name for name in ("alpha", "beta", "gamma"))
    alpha_port, beta_port = free_port(), free_port()
    alpha_url, beta_url = f"http://127.0.0.1:{alpha_port}", f"http://127.0.0.1:{beta_port}"
    old_hub(alpha, alpha_port)
    (alpha / "engine.toml").write_text((alpha / "engine.toml").read_text().replace("http://alpha.example:1", alpha_url))
    store.set_term(alpha / "state", 3, "alpha", alpha_url)
    for folder, name, port, url in ((beta, "beta", beta_port, alpha_url), (gamma, "gamma", free_port(), alpha_url)):
        folder.mkdir()
        (folder / f"{name}.token").write_text(TOKEN[name])
        (folder / "engine.toml").write_text(
            f'[machine]\nname = "{name}"\n[hub]\nurl = "{url}"\nport = {port}\n'
            f'listen_url = "http://127.0.0.1:{port}"\ntoken_file = "{folder / (name + ".token")}"\nretry_wait = 1\npoll_wait = 1\nrequest_timeout = 2\n')
        root = store.folder(folder / "state")
        root.mkdir(parents=True)
        store.write(root, runner_.STATE_FILE, {"term": [3, "alpha"], "tokens": {n: sha(n) for n in TOKEN}})
    for folder in (alpha, beta, gamma):
        with (folder / "engine.toml").open("a") as file:
            file.write(f'\n[api]\nport = {free_port()}\npublic_port = {free_port()}\ntoken_file = "{folder / "api.token"}"\n' if folder != alpha else "")
    for folder in (alpha, beta, gamma):
        with (folder / "engine.toml").open("a") as file:        # a repository of the core's, so that it serves alone
            file.write('\n[repositories.app]\nengine = "new"\ncore = "pull"\n')
    # alpha already has an api table.
    file = alpha / "engine.toml"
    file.write_text(file.read_text().replace("[api]\n", f'[api]\nport = {free_port()}\npublic_port = {free_port()}\n'))
    processes = []
    program = '''import asyncio, signal, sys, threading
from pathlib import Path
from vataga.dispatch.adapters.door import Door
from vataga.dispatch.adapters.serve import Core, serving
p = Path(sys.argv[1]); stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
core = Core(p / "machine.toml", state=p / "state", log=lambda text: print(text, flush=True), door=Door)
with serving(core.state):
    core.start()
    try:
        asyncio.run(core.serve(stop))
    finally:
        core.shutdown()
sys.exit(core.exit_code or 0)
'''

    def start(folder):
        process = subprocess.Popen([sys.executable, "-c", program, str(folder)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   env={**os.environ, "PYTHONPATH": str(HERE.parent.parent)})
        processes.append(process)
        return process

    def wait_for(check, seconds=25):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            try:
                if check():
                    return
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(.05)
        raise AssertionError("the state of a core did not arrive")

    try:
        second = start(beta)
        beta_settings = tomllib.loads((beta / "engine.toml").read_text())
        beta_api = f'http://127.0.0.1:{beta_settings["api"]["port"]}'
        wait_for(lambda: (beta / "api.token").exists())
        def promote():
            req = urllib.request.Request(beta_api + "/api/hub/promote", data=b"{}", method="POST",
                                         headers={"Authorization": "Bearer " + (beta / "api.token").read_text().strip()})
            try:
                with urllib.request.urlopen(req, timeout=1) as response:
                    return json.load(response)
            except OSError:
                return None
        result = None
        def promoted_once():
            nonlocal result
            result = promote()
            return result is not None
        wait_for(promoted_once)
        assert result["term"] == [4, "beta"]
        assert second.wait(timeout=25) == 75
        second = start(beta)
        first = start(alpha)
        assert first.wait(timeout=30) == 75
        first = start(alpha)
        wait_for(lambda: store.machines(beta / "state").get("alpha") is not None and store.machines(beta / "state")["alpha"].last_seen is not None)
        third = start(gamma)
        wait_for(lambda: tomllib.loads((gamma / "engine.toml").read_text())["hub"]["url"] == beta_url)
        wait_for(lambda: store.machines(beta / "state").get("gamma") is not None and store.machines(beta / "state")["gamma"].last_seen is not None)
        assert tomllib.loads((alpha / "engine.toml").read_text())["hub"]["url"] == beta_url
        assert list((alpha / "fleet").glob("former-hub-*.toml"))
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                output = process.communicate(timeout=15)[0].decode()
                print(output)
            except subprocess.TimeoutExpired:
                process.kill()
                output = process.communicate()[0].decode()
            assert all(secret not in output for secret in TOKEN.values())


def test_concurrent_notices_cannot_regress_the_term(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    daemon = SimpleNamespace(state=folder / "state", machine_file=folder / "machine.toml", exit_code=None)
    server = SimpleNamespace(state=folder / "state", daemon=daemon, loaded=load(folder), clock=time.time)
    reached, newer_written = threading.Event(), threading.Event()
    set_term = store.set_term
    def delayed(state, number, name, url):
        if number == 4:
            reached.set()
            newer_written.wait(1)
        set_term(state, number, name, url)
        if number == 5:
            newer_written.set()
    monkeypatch.setattr(store, "set_term", delayed)
    def notice(number, name):
        return routes.term_notice(server, {}, {":machine": name}, json.dumps({"term": [number, name], "hub_url": f"http://127.0.0.1:{20000 + number}"}).encode())
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(notice, 4, "beta")
        assert reached.wait(5)
        second = pool.submit(notice, 5, "gamma")
        assert first.result(timeout=5)[0] == 200
        assert second.result(timeout=5)[0] == 200
    assert store.term(folder / "state") == (5, "gamma")
    assert tomllib.loads((folder / "engine.toml").read_text())["hub"]["url"] == "http://127.0.0.1:20005"


def test_a_crash_after_recording_the_term_leaves_the_machine_demoted(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    daemon = SimpleNamespace(state=folder / "state", machine_file=folder / "machine.toml", exit_code=None)
    server = SimpleNamespace(state=folder / "state", daemon=daemon, loaded=load(folder), clock=time.time)
    set_term = store.set_term
    def crash(*args):
        set_term(*args)
        raise RuntimeError("synthetic crash")
    monkeypatch.setattr(store, "set_term", crash)
    body = json.dumps({"term": [4, "beta"], "hub_url": "http://127.0.0.1:20004"}).encode()
    with pytest.raises(RuntimeError, match="synthetic crash"):
        routes.term_notice(server, {}, {":machine": "beta"}, body)
    monkeypatch.setattr(store, "set_term", set_term)
    assert routes.term_notice(server, {}, {":machine": "beta"}, body) == (409, {"term": [4, "beta"]})
    assert tomllib.loads((folder / "engine.toml").read_text())["hub"]["url"] == "http://127.0.0.1:20004"


def test_a_retry_after_a_crash_before_recording_the_term_completes_demotion(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder, free_port())
    daemon = SimpleNamespace(state=folder / "state", machine_file=folder / "machine.toml", exit_code=None)
    server = SimpleNamespace(state=folder / "state", daemon=daemon, loaded=load(folder), clock=time.time)
    set_term = store.set_term
    def crash(*args):
        raise RuntimeError("synthetic crash")
    monkeypatch.setattr(store, "set_term", crash)
    body = json.dumps({"term": [4, "beta"], "hub_url": "http://127.0.0.1:20004"}).encode()
    with pytest.raises(RuntimeError, match="synthetic crash"):
        routes.term_notice(server, {}, {":machine": "beta"}, body)
    monkeypatch.setattr(store, "set_term", set_term)
    assert routes.term_notice(server, {}, {":machine": "beta"}, body) == (200, {"ok": True})
    assert store.term(folder / "state") == (4, "beta")
    assert len(list((folder / "fleet").glob("former-hub-*.toml"))) == 1


@pytest.mark.parametrize("url", ["http://example.com:8080", "https://user:secret@example.com", "https://example.com/#fragment", "http://localhost:99999"])
def test_invalid_hub_url_is_refused_without_changing_state(former, url):
    before = (former.folder / "engine.toml").read_text()
    status, body = call(former.url, "term", TOKEN["beta"], {"term": [4, "beta"], "hub_url": url})
    output, code = former.finish()
    assert status == 400
    assert "secret" not in json.dumps(body) + output
    assert code == "None" and (former.folder / "engine.toml").read_text() == before
    assert store.term(former.folder / "state") == (3, "alpha")
    assert not list((former.folder / "fleet").glob("former-hub-*.toml"))


def test_repository_named_like_archive_does_not_overwrite_it(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    name = "former-hub-20260102T030405Z"
    folder = tmp_path / "alpha"
    old_hub(folder)
    engine = folder / "engine.toml"
    engine.write_text(engine.read_text().replace("[hub]\n", '[hub]\nurl = "https://hub.example"\n').replace("lease_ttl = 77\n", ""))
    archive = folder / "fleet" / f"{name}.toml"
    archive.parent.mkdir()
    archive.write_text('hub.lease_ttl = 77\nqueue.order = ["archive"]\n')
    baseline = settings.load(name, machine_file=folder / "machine.toml", shipped=shipped.DIR).value("queue.order")
    keys.write(folder, {"": "", name: 'queue.order = ["a"]\n'})
    assert archive.read_text() == 'hub.lease_ttl = 77\nqueue.order = ["archive"]\n'
    assert settings.load(name, machine_file=folder / "machine.toml", shipped=shipped.DIR).value("queue.order") == ["a"]
    keys.write(folder, {"": ""})
    assert settings.load(name, machine_file=folder / "machine.toml", shipped=shipped.DIR).value("queue.order") == baseline
    assert baseline not in (["a"], ["archive"])
    assert archive.read_text() == 'hub.lease_ttl = 77\nqueue.order = ["archive"]\n'


@pytest.mark.parametrize("runner", [True, False])
def test_existing_repository_named_like_archive_keeps_its_settings(tmp_path, monkeypatch, runner):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    name = "former-hub-project"
    folder = tmp_path / "alpha"
    old_hub(folder)
    engine = folder / "engine.toml"
    if runner:
        engine.write_text(engine.read_text().replace("[hub]\n", '[hub]\nurl = "https://hub.example"\n').replace("lease_ttl = 77\n", ""))
    legacy = folder / "fleet" / f"{name}.toml"
    legacy.parent.mkdir()
    legacy.write_text('queue.order = ["legacy"]\n')
    assert settings.load(name, machine_file=folder / "machine.toml", shipped=shipped.DIR).value("queue.order") == ["legacy"]


@pytest.mark.parametrize("suffix", ["", "-1"])
def test_archive_is_not_loaded_as_legacy_repository_settings(tmp_path, monkeypatch, suffix):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    name = f"former-hub-20260102T030405Z{suffix}"
    folder = tmp_path / "alpha"
    old_hub(folder)
    archive = folder / "fleet" / f"{name}.toml"
    archive.parent.mkdir()
    archive.write_text('queue.order = ["archive"]\n')
    assert settings.load(name, machine_file=folder / "machine.toml", shipped=shipped.DIR).value("queue.order") != ["archive"]
    assert archive.read_text() == 'queue.order = ["archive"]\n'


def test_cleanup_removes_unambiguous_legacy_repository_after_new_settings_arrive(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    tmp_path = tmp_path / "alpha"
    old_hub(tmp_path)
    name = "former-hub-project"
    baseline = settings.load(name, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR).value("queue.order")
    root = tmp_path / "fleet"
    root.mkdir()
    legacy = root / "former-hub-project.toml"
    legacy.write_text('queue.order = ["old"]\n')
    archive = root / "former-hub-20260102T030405Z-1.toml"
    archive.write_text('queue.order = ["archive"]\n')
    keys.write(tmp_path, {"": "", "former-hub-project": 'queue.order = ["new"]\n'})
    assert not legacy.exists()
    assert archive.read_text() == 'queue.order = ["archive"]\n'
    assert (tmp_path / ".fleet-repositories" / "former-hub-project.toml").read_text() == 'queue.order = ["new"]\n'

    keys.write(tmp_path, {"": ""})
    assert settings.load(name, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR).value("queue.order") == baseline
    assert baseline not in (["old"], ["new"])


def test_signature_watches_a_repository_named_like_an_archive(tmp_path, monkeypatch):
    from vataga.engine import daemon
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder)
    file = folder / ".fleet-repositories" / "former-hub-project.toml"
    file.parent.mkdir()
    file.write_text('queue.order = ["a"]\n')
    fake = SimpleNamespace(machine_file=folder / "machine.toml", loaded=SimpleNamespace(names=lambda _: []))
    assert str(file) in daemon.Daemon.signature(fake)


def test_settings_view_merges_use_the_file_of_a_repository_named_like_an_archive(tmp_path, monkeypatch):
    from vataga.engine import settings_view
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    folder = tmp_path / "alpha"
    old_hub(folder)
    engine = folder / "engine.toml"
    engine.write_text(engine.read_text().replace("[hub]\n", '[hub]\nurl = "https://hub.example"\n').replace("lease_ttl = 77\n", ""))
    name = "former-hub-project"
    file = folder / ".fleet-repositories" / f"{name}.toml"
    file.parent.mkdir()
    file.write_text('queue.order = ["own"]\n')
    machine = folder / "machine.toml"
    base = settings.load(None, machine, shipped=shipped.DIR)
    assert settings_view._merges(base, [name], machine, None)[name] is not base
