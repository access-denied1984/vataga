import threading
import time
from types import SimpleNamespace

import pytest

from tests.product.steps import fleet_steps
from vataga.engine.fleet import store


def test_answers_waits_for_delayed_term(tmp_path, monkeypatch):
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
    monkeypatch.setattr(time, "monotonic", iter([0, 21]).__next__)
    with pytest.raises(AssertionError, match="term"):
        fleet_steps._answers(scene)
