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
    assert engine["hub"]["url"] == "http://beta.example:2" and engine["hub"]["port"] > 0 and "lease_ttl" not in engine["hub"]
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
    assert (status, body) == (409, {"term": [4, "beta"], "hub_url": "http://beta.example:2"})


@pytest.mark.parametrize("term", [(3, "alpha"), (2, "zed"), (3, "aaa")])
def test_an_equal_or_lower_term_is_refused_with_409(former, term):
    answer = call(former.url, "term", TOKEN["beta"], {"term": list(term), "hub_url": "http://beta.example:2"})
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


def test_the_notice_is_sent_again_after_a_crash_between_term_and_settings(former, tmp_path, monkeypatch):
    hub, _, daemon = promoted(tmp_path / "beta", former.url)
    store.set_term(former.folder / "state", 4, "beta", "http://beta.example:2")      # the former hub stored the term, then died
    hub.tell_former(daemon)
    hub.notice.join(20)
    output, code = former.finish()
    assert code == "75" and tomllib.loads((former.folder / "engine.toml").read_text())["hub"]["url"] == "http://beta.example:2"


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
        status, body = call(url, "term", TOKEN["beta"], {"term": [4, "beta"], "hub_url": "http://beta.example:2"})
        (folder / "stop").write_text("")
        process.wait(timeout=20)
    finally:
        if process.poll() is None:
            process.kill()
    assert (status, body) == (200, {"ok": True})
    assert tomllib.loads(file.read_text())["hub"]["url"] == "http://beta.example:2"
    assert (folder / "exit-code").read_text() == "75" and store.term(folder / "state") == (4, "beta")
