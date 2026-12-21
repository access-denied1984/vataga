"""The owner's `/machine <m> set <key>=<value>` and `/machine <m> show` in the own bot, relayed to `/api/machines/{m}/settings`."""
from vataga.engine import api
from vataga.engine.adapters.telegram_bot import BotNotify
from tests.engine.test_telegram_bot import Api, Daemon
from vataga.engine import notify

LEAVES = [{"path": "providers.local.slots", "value": 3, "layer": "machine"}]


def build(tmp_path, relay):
    chat = Api()
    bot = BotNotify("TOKEN", [42], chat, notify.Sent(tmp_path), Daemon(), machine_settings=relay)
    return bot, chat


def say(bot, text, user=42):
    bot.handle({"update_id": 1, "message": {"message_id": 7, "from": {"id": user}, "chat": {"id": user}, "text": text}})


def relay_of(calls, answer=None, refuse=None):
    def relay(path, body=None, method=None):
        calls.append((path, body, method))
        if refuse:
            raise api.LocalRefused(refuse)
        return answer if answer is not None else {"version": "v1", "sections": LEAVES}
    return relay


def test_bot_set_relays(tmp_path):
    calls = []
    bot, chat = build(tmp_path, relay_of(calls))
    say(bot, "/machine beta set providers.local.slots=3 providers.local.on=true")
    assert calls[-1] == ("/api/machines/beta/settings", {"version": "v1", "set": {"providers.local.slots": 3, "providers.local.on": True}}, "PUT")
    (sent,) = chat.of("sendMessage")
    assert sent["chat_id"] == 42 and sent["reply_parameters"] == {"message_id": 7}
    assert "providers.local.slots = 3" in sent["text"] and "beta" in sent["text"]


def test_bot_show_relays(tmp_path):
    calls = []
    bot, chat = build(tmp_path, relay_of(calls))
    say(bot, "/machine beta show")
    assert calls == [("/api/machines/beta/settings?section=providers", None, "GET")]
    assert "providers.local.slots = 3" in chat.of("sendMessage")[0]["text"]


def test_bot_non_owner_refused(tmp_path):
    calls = []
    bot, chat = build(tmp_path, relay_of(calls))
    say(bot, "/machine beta set providers.local.slots=3", user=99)
    assert calls == []
    assert [m["text"] for m in chat.of("sendMessage")] == ["not allowed"]


def test_bot_bad_key_shows_machine_error(tmp_path):
    calls = []
    bot, chat = build(tmp_path, relay_of(calls, refuse="providers.nope.x: unknown key"))
    say(bot, "/machine beta set providers.nope.x=1")
    (sent,) = chat.of("sendMessage")
    assert "providers.nope.x: unknown key" in sent["text"]


def test_bot_usage_when_malformed(tmp_path):
    calls = []
    bot, chat = build(tmp_path, relay_of(calls))
    say(bot, "/machine beta set oops")
    assert calls == [] and "usage" in chat.of("sendMessage")[0]["text"]
