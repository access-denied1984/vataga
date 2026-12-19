"""Synchronization of the former-hub scenario with the notice sender."""
import threading
from types import SimpleNamespace

from tests.product.steps import fleet_steps


def test_answers_waits_for_notice_sender_to_finish(tmp_path, monkeypatch):
    finished = threading.Event()
    release = threading.Event()

    class Hub:
        def tell_former(self, daemon):
            self.notice = threading.Thread(target=lambda: (release.wait(1), finished.set()))
            self.notice.start()

    hub = Hub()
    back = SimpleNamespace(TOKEN={"gamma": "token"}, call=lambda *args: (409, {}))
    scene = SimpleNamespace(hub_beta=hub, beta_daemon=None, alpha=tmp_path, alpha_url="url", back=back)
    monkeypatch.setattr(fleet_steps.store, "term", lambda path: (4, "beta"))
    monkeypatch.setattr(fleet_steps, "stop_former", lambda scene: "75")
    timer = threading.Timer(0.1, release.set)
    timer.start()
    try:
        fleet_steps._answers(scene)
        assert finished.is_set()
    finally:
        release.set()
        timer.join()
        hub.notice.join()
