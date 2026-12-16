"""The owner's `/providers` in the own bot: one message per managed provider with three buttons (C12), and what a tap does."""
from vataga.engine import api, notify
from vataga.engine.adapters.telegram_bot import BotNotify
from tests.engine.test_telegram_bot import Api, Daemon

LOCAL_ROWS = [
    {"name": "local", "kind": "local", "state": "open", "reason": None, "reopens": None, "reading": None,
     "runtime": {"state": "ready", "url": "http://x", "reason": None, "at": "2026-01-01T00:00:00+00:00"}, "paused_until": None},
    {"name": "ext", "kind": "local", "state": "open", "reason": None, "reopens": None, "reading": None, "runtime": None, "paused_until": None},
    {"name": "sub", "kind": "subscription", "state": "open", "reason": None, "reopens": None, "reading": None, "runtime": None, "paused_until": None},
]
MACHINES = [
    {"name": "hub", "hub": True, "local": {"local": {"runtime": "system", "state": "ready", "paused_until": None}}},
    {"name": "beta", "hub": False, "local": {
        "big": {"runtime": "system", "state": "stopped", "open": True, "reason": None, "reopens": None, "paused_until": "2030-01-01T00:00:00+00:00", "at": "x"},
        "plain": {"up": True, "at": "x"}}},
]


class Ask:
    """The local daemon: records every call, answers by path."""

    def __init__(self, hub=False, rows=None):
        self.calls, self.hub, self.rows = [], hub, rows if rows is not None else LOCAL_ROWS

    def __call__(self, path, body=None, method=None):
        self.calls.append((path, body, method))
        if path == "/api/providers":
            return self.rows
        if path == "/api/machines":
            if not self.hub:
                raise api.LocalRefused("not found")
            return MACHINES
        if path.endswith("/settings") and method == "GET":
            return {"version": "v1", "sections": []}
        if "/stop-runs" in path:
            return {"stopped": ["a#1", "a#2"]}
        return {"version": "v2", "sections": []}


def build(tmp_path, ask):
    chat = Api()
    return BotNotify("TOKEN", [42], chat, notify.Sent(tmp_path), Daemon(), machine_settings=ask), chat


def say(bot, text="/providers", user=42):
    bot.handle({"update_id": 1, "message": {"message_id": 7, "from": {"id": user}, "chat": {"id": user}, "text": text}})


def tap(bot, chat, data, user=42, message=101):
    chat.updates.append({"update_id": 2, "callback_query": {"id": "q", "from": {"id": user}, "data": data,
                                                           "message": {"message_id": message, "chat": {"id": 42}}}})
    bot.poll_once()
    return chat.of("answerCallbackQuery")[-1]["text"]


def sent_messages(chat):
    return chat.of("sendMessage")


def test_providers_message_lists_managed_only(tmp_path):
    bot, chat = build(tmp_path, Ask())
    say(bot)
    (one,) = sent_messages(chat)
    assert one["text"] == "local on this machine: ready"
    assert [b["text"] for row in one["reply_markup"]["inline_keyboard"] for b in row] == [
        "Not now — after the running role", "Not now — stop the running role", "Resume"]
    assert [b["callback_data"] for row in one["reply_markup"]["inline_keyboard"] for b in row] == ["sp3:p:0:after", "sp3:p:0:stop", "sp3:p:0:resume"]


def test_providers_lists_runner_provider_on_hub(tmp_path):
    bot, chat = build(tmp_path, Ask(hub=True))
    say(bot)
    texts = [m["text"] for m in sent_messages(chat)]
    assert texts == ["local on this machine: ready", "big on beta: stopped, paused until 2030-01-01T00:00:00+00:00"]
    assert notify.Sent(tmp_path).providers_of(42, 102) == [["", "local"], ["beta", "big"]]


def test_tap_after_sets_always_pause(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:0:after") == "paused"
    assert ask.calls[-2:] == [("/api/settings", None, "GET"), ("/api/settings", {"version": "v1", "set": {"providers.local.paused_until": "always"}}, "PUT")]
    assert not [c for c in ask.calls if c[0].endswith("stop-runs")]


def test_tap_after_relays_settings_put(tmp_path):
    ask = Ask(hub=True)
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:1:after", message=102) == "paused"
    assert ask.calls[-1] == ("/api/machines/beta/settings", {"version": "v1", "set": {"providers.big.paused_until": "always"}}, "PUT")


def test_tap_stop_pauses_then_stops_runs(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot)
    said = tap(bot, chat, "sp3:p:0:stop")
    assert said == "paused, 2 runs stopped"
    assert [c[2] for c in ask.calls[-3:]] == ["GET", "PUT", "POST"] and ask.calls[-1][0] == "/api/providers/local/stop-runs"


def test_tap_resume_unsets(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:0:resume") == "resumed"
    assert ask.calls[-1] == ("/api/settings", {"version": "v1", "reset": ["providers.local.paused_until"]}, "PUT")


def test_tap_changed_list_refused(tmp_path):
    ask = Ask(hub=True)
    bot, chat = build(tmp_path, ask)
    say(bot)
    ask.hub = False                      # the runner went away: index 1 is not what the message showed
    before = len(ask.calls)
    assert tap(bot, chat, "sp3:p:1:after", message=102) == "changed"
    assert not [c for c in ask.calls[before:] if c[2] in ("PUT", "POST")]


def test_non_owner_refused(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot, user=99)
    assert [m["text"] for m in sent_messages(chat)] == ["not allowed"] and ask.calls == []
    say(bot)
    assert tap(bot, chat, "sp3:p:0:after", user=99) == "not allowed"
    assert not [c for c in ask.calls if c[2] in ("PUT", "POST")]


def test_tap_stop_on_runner_name_shared_with_another_machine_targets_the_selected_machine(tmp_path, monkeypatch):
    monkeypatch.setitem(MACHINES[1]["local"], "local", {"runtime": "system", "state": "ready", "paused_until": None})
    ask = Ask(hub=True)
    bot, chat = build(tmp_path, ask)
    say(bot)
    index = 2
    assert notify.Sent(tmp_path).providers_of(42, 103)[index] == ["beta", "local"]
    before = len(ask.calls)
    assert tap(bot, chat, f"sp3:p:{index}:stop", message=103) == "paused, 2 runs stopped"
    assert ("/api/providers/local/stop-runs?machine=beta", {}, "POST") in ask.calls[before:]


def test_tap_stop_on_this_machine_names_no_machine(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot)
    tap(bot, chat, "sp3:p:0:stop")
    assert ("/api/providers/local/stop-runs", {}, "POST") in ask.calls


def test_tap_stop_pending_relay_is_not_reported_done(tmp_path):
    ask = Ask(hub=True)
    inner = ask.__call__
    ask.__class__ = type("A", (Ask,), {"__call__": lambda self, path, body=None, method=None:
                                       {"command": 1, "state": "sent"} if "stop-runs" in path else inner(path, body, method)})
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:1:stop", message=102) == "paused, stop sent"


def test_tap_stop_refused_by_the_machine_is_reported(tmp_path):
    ask = Ask(hub=True)
    inner = ask.__call__

    def refuse(self, path, body=None, method=None):
        if "stop-runs" in path:
            raise api.LocalRefused("beta offline")
        return inner(path, body, method)
    ask.__class__ = type("A", (Ask,), {"__call__": refuse})
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert "beta offline" in tap(bot, chat, "sp3:p:1:stop", message=102)


def test_tap_relayed_get_without_answer_is_refused(tmp_path):
    ask = Ask(hub=True)
    inner = ask.__call__
    ask.__class__ = type("A", (Ask,), {"__call__": lambda self, path, body=None, method=None:
                                       {"command": 1, "state": "sent"} if path.startswith("/api/machines/beta") and method == "GET" else inner(path, body, method)})
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert "did not answer in time" in tap(bot, chat, "sp3:p:1:after", message=102)


def test_tap_relayed_put_only_sent_is_not_reported_done(tmp_path):
    ask = Ask(hub=True)
    inner = ask.__call__
    ask.__class__ = type("A", (Ask,), {"__call__": lambda self, path, body=None, method=None:
                                       {"command": 1, "state": "sent"} if path.startswith("/api/machines/beta") and method == "PUT" else inner(path, body, method)})
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:1:after", message=102) == "pause sent, not confirmed"


def test_providers_command_requires_exact_text(tmp_path):
    ask = Ask()
    bot, chat = build(tmp_path, ask)
    say(bot, text=" /providers ")
    assert sent_messages(chat) == []
    assert ask.calls == []


def test_tap_stop_does_not_stop_when_pause_is_unconfirmed(tmp_path):
    class UnconfirmedPause(Ask):
        def __call__(self, path, body=None, method=None):
            if path == "/api/machines/beta/settings" and method == "PUT":
                self.calls.append((path, body, method))
                return {"command": 1, "state": "sent"}
            return super().__call__(path, body, method)

    ask = UnconfirmedPause(hub=True)
    bot, chat = build(tmp_path, ask)
    say(bot)
    assert tap(bot, chat, "sp3:p:1:stop", message=102) == "pause sent, not confirmed"
    assert not [call for call in ask.calls if call[0].endswith("stop-runs")]


def test_providers_message_shows_always_pause_value(tmp_path):
    rows = [dict(LOCAL_ROWS[0], paused_until="always")]
    bot, chat = build(tmp_path, Ask(rows=rows))
    say(bot)
    assert sent_messages(chat)[0]["text"] == "local on this machine: ready, paused until always"
