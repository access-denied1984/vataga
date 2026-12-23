"""The digest (ADR 0022, decisions 1 and 2): when it is due, what goes into it, and when the notice `filed` closes."""
from datetime import datetime

import pytest

from vataga.engine import notify, settings
from vataga.engine.ports import NotifyError
from tests.engine.test_notify import SET_UP, Recorder, ask, item, load as load_settings, machine
from tests.engine.test_telegram_bot import Api
from vataga.engine.adapters.telegram_bot import BotNotify

MONDAY = datetime(2026, 1, 5, 9, 0)


def load(tmp_path, keys=""):
    """The shipped settings with a notifier that is set up, and the `keys` of `[telegram]`."""
    return load_settings(tmp_path, f'[telegram]\nvia = "none"\n{keys}')


def notice(number, step=None):
    return {**item(f"demo#0@{number}", step or f"filed: finding-{number}: a defect"), "kind": "notice", "options": ["seen"]}


class Phone(Recorder):
    def send(self, found, open_url):
        self.last = found
        return super().send(found, open_url)


def pass_(loaded, sent, phone, items, now, since=datetime(2026, 1, 5, 8, 0)):
    closed = []
    notify.run(loaded, phone, sent, items, now, log=lambda *_: None, since=lambda qid: since, told=closed.append)
    return closed


@pytest.fixture
def sent(tmp_path):
    return notify.Sent(tmp_path)


@pytest.mark.parametrize("times, now, found", [
    (["09:00"], datetime(2026, 1, 5, 9, 0), datetime(2026, 1, 5, 9, 0)),
    (["09:00"], datetime(2026, 1, 5, 8, 59), datetime(2026, 1, 4, 9, 0)),
    (["09:00", "18:00"], datetime(2026, 1, 5, 20, 0), datetime(2026, 1, 5, 18, 0)),
    (["Mon 09:00"], datetime(2026, 1, 11, 23, 0), datetime(2026, 1, 5, 9, 0)),
    (["Mon 09:00"], datetime(2026, 1, 5, 8, 0), datetime(2025, 12, 29, 9, 0)),
    ([], datetime(2026, 1, 5, 9, 0), None),
])
def test_the_last_time_of_the_digest(times, now, found):
    assert notify.last_digest(times, now) == found


@pytest.mark.parametrize("value", ['"9:00"', '"24:00"', '"09:60"', '"Monday 09:00"', '"09:00-10:00"'])
def test_a_digest_time_that_is_none_is_refused(tmp_path, value):
    with pytest.raises(settings.SettingsError, match="telegram.digest_at"):
        load(tmp_path, f"digest_at = [{value}]\n")


def test_the_waiting_notices_are_one_message_without_buttons_and_the_filed_ones_close(tmp_path, sent):
    loaded, phone = load(tmp_path), Phone()
    closed = pass_(loaded, sent, phone, [notice(1), notice(2)], MONDAY)
    assert len(phone.sends) == 1 and phone.sends[0][1] == "" and phone.last["options"] == []
    assert "finding-1" in phone.last["title"] and "finding-2" in phone.last["title"]
    assert closed == ["demo#0@1", "demo#0@2"] and sent.open_sent() == {}


def test_a_notice_waits_for_the_next_time_of_the_digest(tmp_path, sent):
    loaded, phone = load(tmp_path), Phone()
    assert pass_(loaded, sent, phone, [notice(1)], MONDAY, since=datetime(2026, 1, 5, 9, 1)) == [] and phone.sends == []


def test_quiet_hours_hold_the_digest(tmp_path, sent):
    loaded, phone = load(tmp_path, 'quiet_hours = ["08:00-10:00"]\n'), Phone()
    pass_(loaded, sent, phone, [notice(1)], MONDAY)
    assert phone.sends == []


def test_a_notice_the_owner_is_not_told_of_is_in_no_digest(tmp_path, sent):
    loaded, phone = load(tmp_path, 'notify = ["owner yes on merge"]\n'), Phone()
    assert pass_(loaded, sent, phone, [notice(1)], MONDAY) == [] and phone.sends == []


def test_a_question_is_sent_at_once_even_when_its_name_is_in_the_digest(tmp_path, sent):
    loaded, phone = load(tmp_path), Phone()
    pass_(loaded, sent, phone, [item("demo#1@0", "filed: not a notice")], MONDAY, since=datetime(2026, 1, 6))
    assert [qid for qid, _ in phone.sends] == ["demo#1@0"]


def test_another_notice_in_the_digest_stays_open_and_is_told_once(tmp_path, sent):
    loaded, phone = load(tmp_path, 'digest = ["held"]\n'), Phone()
    items = [notice(1, "held: claude: quota")]
    assert pass_(loaded, sent, phone, items, MONDAY) == [] and pass_(loaded, sent, phone, items, MONDAY) == []
    assert len(phone.sends) == 1


def test_a_digest_that_was_refused_is_sent_on_the_next_pass(tmp_path, sent):
    class Refusing(Phone):
        def send(self, found, open_url):
            raise NotifyError("down")

    loaded, phone = load(tmp_path), Phone()
    assert pass_(loaded, sent, Refusing(), [notice(1)], MONDAY) == []
    assert pass_(loaded, sent, phone, [notice(1)], MONDAY) == ["demo#0@1"] and len(phone.sends) == 1


def test_a_filed_notice_sent_to_nobody_stays_open(tmp_path, sent):
    class Silent(Phone):
        def send(self, found, open_url):
            return []

    loaded = load(tmp_path)
    assert pass_(loaded, sent, Silent(), [notice(1)], MONDAY) == []


def test_a_notice_that_was_sent_but_not_closed_is_closed_on_the_next_pass_and_not_sent_again(tmp_path, sent):
    loaded, phone = load(tmp_path), Phone()
    pass_(loaded, sent, phone, [notice(1)], MONDAY)
    assert pass_(loaded, sent, phone, [notice(1)], MONDAY) == ["demo#0@1"] and len(phone.sends) == 1


def test_a_long_digest_is_cut_into_messages_that_name_every_finding(tmp_path, sent):
    class All(Phone):
        def send(self, found, open_url):
            self.titles = [*getattr(self, "titles", []), found["title"]]
            return super().send(found, open_url)

    loaded, phone = load(tmp_path), All()
    closed = pass_(loaded, sent, phone, [notice(n, f"filed: finding-{n}: " + "x" * 500) for n in range(30)], MONDAY)
    assert len(phone.titles) > 1 and all(len(title) <= 3600 for title in phone.titles)
    assert len(closed) == 30 and all(any(f"finding-{n}:" in title for title in phone.titles) for n in range(30))


def test_relayed_filed_notice_closes_on_its_own_machine(machine):
    from vataga.engine import inbox
    from vataga.engine.journal import Journal
    from vataga.engine.fleet import runner

    journal = Journal('demo', '0', machine.state)
    journal.append({'asked': 'filed: finding-1: defect', 'options': {}})
    daemon = machine.daemon(notifier=Phone())
    runner.handle_told(daemon, {'qid': 'demo#0@0'})
    assert not inbox.is_open(machine.state, 'demo#0@0')


def test_remote_notice_closure_is_queued_once(machine):
    from vataga.engine.fleet import store

    daemon = machine.daemon(notifier=Phone())
    daemon.close_told('demo#0@0~alpha')
    daemon.close_told('demo#0@0~alpha')
    commands = store.pending(machine.state, 'alpha')
    assert len(commands) == 1
    assert commands[0].kind == 'told' and commands[0].args == {'qid': 'demo#0@0'}


def two_owners(tmp_path, sent):
    """The own bot with two owners, the second of whom refuses until `api.failing` is cleared."""
    api = Api()
    api.failing = {2}
    return BotNotify("TOKEN", [1, 2], api, sent, lambda *_: "ok"), api


def texts(api, owner):
    return [payload["text"] for payload in api.of("sendMessage") if payload["chat_id"] == owner]


def test_a_partly_sent_digest_is_retried_as_it_was_when_another_notice_joins(tmp_path, sent):
    loaded, (bot, api) = load(tmp_path), two_owners(tmp_path, sent)
    assert pass_(loaded, sent, bot, [notice(1)], MONDAY) == []
    api.failing, api.calls = set(), []
    assert pass_(loaded, sent, bot, [notice(1), notice(2)], MONDAY) == ["demo#0@1", "demo#0@2"]
    [first] = texts(api, 1)
    assert "finding-2" in first and "finding-1" not in first
    assert ["finding-1" in text for text in texts(api, 2)] == [True, False]


def test_a_retried_digest_leaves_out_a_notice_that_was_seen(tmp_path, sent):
    loaded, (bot, api) = load(tmp_path), two_owners(tmp_path, sent)
    pass_(loaded, sent, bot, [notice(1), notice(2)], MONDAY)
    api.failing, api.calls = set(), []
    assert pass_(loaded, sent, bot, [notice(2)], MONDAY) == ["demo#0@2"]
    assert texts(api, 1) == []
    [second] = texts(api, 2)
    assert "finding-2" in second and "finding-1" not in second
    assert sent.pending() == []


def test_a_pending_digest_with_no_open_notice_left_is_closed(tmp_path, sent):
    loaded, (bot, api) = load(tmp_path), two_owners(tmp_path, sent)
    pass_(loaded, sent, bot, [notice(1)], MONDAY)
    api.calls = []
    pass_(loaded, sent, bot, [], MONDAY)
    assert api.of("sendMessage") == [] and sent.pending() == []


def test_quiet_hours_hold_the_retry_of_a_digest(tmp_path, sent):
    loaded, (bot, api) = load(tmp_path), two_owners(tmp_path, sent)
    pass_(loaded, sent, bot, [notice(1)], MONDAY)
    api.failing, api.calls = set(), []
    quiet = load(tmp_path, 'quiet_hours = ["08:00-10:00"]\n')
    assert pass_(quiet, sent, bot, [notice(1), notice(2)], MONDAY) == [] and api.of("sendMessage") == []
    assert len(sent.pending()) == 1


class Refused(Phone):
    """Refuses every notice until `down` is cleared, and counts the tries; a question goes through."""

    down, tries = True, 0

    def send(self, found, open_url):
        if found.get("kind") == "notice":
            self.tries += 1
            if self.down:
                raise NotifyError("down")
        return super().send(found, open_url)


@pytest.mark.parametrize("keys", ["", "digest = []\n"], ids=["a digest", "a filed notice by itself"])
def test_a_refused_notice_is_tried_again_only_after_the_poll_interval(machine, keys):
    from vataga.engine.journal import Journal

    Journal("demo", "0", machine.state).append({"asked": "filed: finding-1: defect", "options": {}, "since": "2026-01-05T08:00:00+00:00"})
    machine.set(SET_UP.replace("owners = [42]\n", "owners = [42]\n" + keys))
    daemon = machine.daemon(notifier=Refused())
    daemon.now = lambda: MONDAY
    interval = daemon.value("daemon.poll_interval")
    daemon.notify_owner()
    lines = daemon.sent.path.read_text()
    assert daemon.notifier.tries == 1

    daemon.notify_owner()                       # nothing changed
    daemon.inbox_changed = True                 # a journal changed, or the poll ran
    daemon.notify_owner()
    daemon.now = lambda: MONDAY.replace(day=6)  # the next time of the digest came
    machine.time += interval - 1
    daemon.notify_owner()
    assert daemon.notifier.tries == 1 and daemon.sent.path.read_text() == lines

    machine.time += 1                           # the interval has passed: no other change is needed
    daemon.notify_owner()
    daemon.notify_owner()
    assert daemon.notifier.tries == 2

    daemon.notifier.down = False
    machine.time += interval
    daemon.notify_owner()
    assert daemon.notifier.tries == 3 and daemon.sent.pending() == []


def test_a_question_is_sent_at_once_while_a_refused_notice_waits(machine):
    from vataga.engine.journal import Journal

    Journal("demo", "0", machine.state).append({"asked": "filed: finding-1: defect", "options": {}, "since": "2026-01-05T08:00:00+00:00"})
    daemon = machine.daemon(notifier=Refused())
    daemon.now = lambda: MONDAY
    daemon.notify_owner()
    ask(machine)
    daemon.inbox_changed = True
    daemon.notify_owner()
    assert [qid for qid, _ in daemon.notifier.sends] == ["demo#5@0"] and daemon.notifier.tries == 1
