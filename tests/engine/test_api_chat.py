"""`POST /api/chat` on the core's front door: the message is admitted, and the core sends it once a slot is free."""
import json
from types import SimpleNamespace

from tests.engine.test_daemon import REPOSITORY, chat_of, machine  # noqa: F401  (`machine`: a fixture)
from vataga.engine import api, chat
from tests.engine.test_daemon import settle


def test_api_chat_waits_for_slot(machine, monkeypatch):
    machine.tracker.add(1)
    found = machine.core()
    engine, ref, sent = chat_of(machine, found, monkeypatch)
    server = SimpleNamespace(daemon=found, loaded=found.loaded)
    settle(found)
    assert machine.calls == [1] and found.free_for(REPOSITORY) == 0                  # every slot is busy
    status, message = api.post_chat(server, {}, {}, json.dumps({"ref": ref.text(), "text": "hi"}).encode())
    assert (status, message["state"]) == (202, "queued") and sent == []              # admitted, not sent on the API's thread
    settle(found)
    assert chat.get(engine, ref, message["id"])["state"] == "queued" and sent == []
    machine.finish(1)
    settle(found)                                                                     # a slot frees: the core sends it
    assert chat.get(engine, ref, message["id"])["state"] == "replied" and len(sent) == 1


def test_api_chat_goes_at_once_with_a_free_slot(machine, monkeypatch):
    found = machine.core()
    engine, ref, sent = chat_of(machine, found, monkeypatch)
    server = SimpleNamespace(daemon=found, loaded=found.loaded)
    status, message = api.post_chat(server, {}, {}, json.dumps({"ref": ref.text(), "text": "hi"}).encode())
    assert (status, message["state"]) == (202, "queued")
    settle(found)
    assert chat.get(engine, ref, message["id"])["state"] == "replied" and len(sent) == 1
