"""Synchronization of the former-hub scenario with the term notice and its sender."""
import itertools
import threading
import time
from types import SimpleNamespace

import pytest

from tests.product.steps import fleet_steps
from vataga.engine.fleet import store


def test_answers_waits_for_delayed_term(tmp_path, monkeypatch):
    """The step polls alpha until it holds beta's term instead of sleeping a fixed time."""
    alpha = tmp_path / "alpha"
    store.set_term(alpha / "state", 3, "alpha", "http://alpha")

    def deliver(_daemon):
        def notice():
            time.sleep(0.3)
            store.set_term(alpha / "state", 4, "beta", "https://beta.example:2")
        scene.hub_beta.notice = threading.Thread(target=notice)
        scene.hub_beta.notice.start()

    def poll(*_args):
        return store.term(alpha / "state")

    scene = SimpleNamespace(alpha=alpha, alpha_url="http://alpha", hub_beta=SimpleNamespace(tell_former=deliver),
                           beta_daemon=None, back=SimpleNamespace(call=poll, TOKEN={"gamma": "token"}))
    monkeypatch.setattr(fleet_steps, "stop_former", lambda _scene: "75")
    fleet_steps._answers(scene)
    assert scene.redirect == (4, "beta")


def test_answers_fails_when_term_never_arrives(tmp_path, monkeypatch):
    alpha = tmp_path / "alpha"
    store.set_term(alpha / "state", 3, "alpha", "http://alpha")
    scene = SimpleNamespace(alpha=alpha, alpha_url="http://alpha", hub_beta=SimpleNamespace(tell_former=lambda _: None),
                           beta_daemon=None, back=SimpleNamespace(call=lambda *_: None, TOKEN={"gamma": "token"}))
    monkeypatch.setattr(fleet_steps, "stop_former", lambda _scene: "75")
    # the first check is inside the deadline, every later one is past it, whatever the number of calls
    clock = itertools.chain(iter([0]), itertools.repeat(21))
    monkeypatch.setattr(time, "monotonic", clock.__next__)
    with pytest.raises(AssertionError, match="term"):
        fleet_steps._answers(scene)


def test_answers_joins_the_notice_sender_before_returning(tmp_path, monkeypatch):
    """The step joins the notice sender, so the former hub is not stopped before the term notice is answered."""
    finished = threading.Event()
    release = threading.Event()

    class Hub:
        def tell_former(self, daemon):
            self.notice = threading.Thread(target=lambda: (release.wait(0.5), finished.set()))
            self.notice.start()

    hub = Hub()
    back = SimpleNamespace(TOKEN={"gamma": "token"}, call=lambda *args: (409, {}))
    scene = SimpleNamespace(hub_beta=hub, beta_daemon=None, alpha=tmp_path, alpha_url="url", back=back)
    monkeypatch.setattr(fleet_steps.store, "term", lambda path: (4, "beta"))
    monkeypatch.setattr(fleet_steps, "stop_former", lambda scene: "75")
    timer = threading.Timer(0.5, release.set)
    timer.start()
    try:
        fleet_steps._answers(scene)
        assert finished.is_set()
    finally:
        release.set()
        timer.join()
        hub.notice.join()