"""A `wait` node with `why` or `why_from`: its waiting entry (`run.keep_reason_waits`), the reason on the row of the queue (`daemon.waits_text`)
and, with `notice`, the notice in journal 0 (`notices.reason_waits`). The wait here holds task 13 until it has the label `go`, and gives its
labels as the reasons. That the daemon calls these is held by tests/contract/test_contract.py."""
import tomllib
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import notices
from vataga.dispatch.domain.wait_notices import standing_waits, unread_tokens, wait_notice_changes
from vataga.engine import daemon, inbox, run, scheme, settings
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.scheme_flow import SchemeFlow

REPOSITORY = "a/b"
GATE = '''
[workflows.task.nodes.gate]
kind = "wait"
until = "'go' in labels"
why = "not marked to go"
why_from = "labels"
interruptible = true
next = "done"
'''


class Memory:
    """The journal of a task, kept in memory."""
    def __init__(self):
        self.entries = []

    def read(self):
        return list(self.entries)

    def append(self, entry):
        self.entries.append(entry)


def held(notice=False, why_from=True):
    """Task 13 before its gate, labelled `red`."""
    table = tomllib.loads(GATE)["workflows"]["task"]
    table["start"] = "gate"
    table["nodes"]["done"] = {"kind": "end", "reason": "done"}
    table["nodes"]["gate"]["notice"] = notice
    if not why_from:
        del table["nodes"]["gate"]["why_from"]
    return SimpleNamespace(flow=SchemeFlow(scheme.parse("task", table), None, None), journal=Memory(),
                           facts=SimpleNamespace(subject=SimpleNamespace(labels=("red",))))


def stands(ctx, *labels):
    """The task is looked at while it stands at the gate, with `labels` when some are given."""
    if labels:
        ctx.facts.subject.labels = labels
    run.keep_reason_waits(ctx, [Wait("gate")])


def leaves(ctx):
    run.keep_reason_waits(ctx, [])


def told(ctx):
    return [entry["reason"] for entry in ctx.journal.read() if "reasons" in entry]


def row(ctx):
    return daemon.waits_text(ctx.journal.read(), "gate")


def look(folder, ctx, listed=True, unknown=False):
    """The notices are looked at; `listed`: the task has not ended. The notices that are open."""
    ref = SimpleNamespace(name=lambda: "13")
    mine = [(f"{REPOSITORY}#13", ref, ctx.journal.read())] if listed else []
    notices.reason_waits(REPOSITORY, folder, mine, [ref] if unknown else [], "core", 1, lambda text: None)
    found = {}
    for entry in Journal(REPOSITORY, 0, folder).read():
        if "asked" in entry:
            found[entry["token"]] = entry
        else:
            found.pop(entry["token"], None)
    return list(found.values())


def seen(folder, ask):
    Journal(REPOSITORY, 0, folder).append(inbox.closing_step(ask, "owner", inbox.SEEN))


def test_a_wait_with_a_notice_is_in_the_inbox_until_the_task_goes_on(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    ask, = look(tmp_path, ctx)
    assert ask["reason"] == "not marked to go: red" and ask["options"] == ["seen"]
    stands(ctx)
    assert told(ctx) == ["not marked to go: red"]
    assert look(tmp_path, ctx) == [ask]
    stands(ctx, "red", "blue")
    changed, = look(tmp_path, ctx)
    assert changed["reason"] == "not marked to go: red; blue"
    leaves(ctx)
    assert look(tmp_path, ctx) == []
    assert row(ctx) == "waits: gate"


def test_a_wait_without_one_is_told_in_the_queue_only(tmp_path):
    ctx = held()
    stands(ctx)
    assert row(ctx) == "waits: gate: not marked to go: red"
    assert look(tmp_path, ctx) == []


def test_seen_puts_the_notice_away_until_the_reasons_change(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    ask, = look(tmp_path, ctx)
    seen(tmp_path, ask)
    stands(ctx)
    assert look(tmp_path, ctx) == []
    stands(ctx, "blue")
    ask, = look(tmp_path, ctx)
    assert ask["reason"] == "not marked to go: blue"


def test_the_same_reasons_after_the_task_left_the_wait_are_told_again(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    seen(tmp_path, look(tmp_path, ctx)[0])
    leaves(ctx)
    stands(ctx)
    assert told(ctx) == ["not marked to go: red"] * 2
    assert len(look(tmp_path, ctx)) == 1


def test_a_wait_the_task_left_is_ended_once_and_tells_no_reason():
    ctx = held()
    stands(ctx)
    leaves(ctx)
    leaves(ctx)
    ended = ctx.journal.read()[1:]
    assert ended == [{"waiting": "gate", "gone": True, "source": "engine"}]


def test_the_notice_closes_when_the_task_is_stopped(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    look(tmp_path, ctx)
    ctx.journal.append({"action": "stop", "source": "owner"})
    assert look(tmp_path, ctx) == []


def test_the_notice_closes_when_the_task_is_closed(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    look(tmp_path, ctx)
    assert look(tmp_path, ctx, listed=False) == []


def test_the_notice_of_a_task_that_cannot_be_read_stays(tmp_path):
    ctx = held(notice=True)
    stands(ctx)
    ask, = look(tmp_path, ctx)
    assert look(tmp_path, ctx, listed=False, unknown=True) == [ask]


def test_the_waits_told_in_the_inbox_are_marked_by_their_entries_in_journal_order():
    late, early = {"waiting": "two", "reason": "b", "inbox": True}, {"waiting": "one", "reason": "a", "inbox": True}
    quiet = {"waiting": "queued", "reason": "c"}
    tasks = [("a/b#13", "13", [(5, late), (4, quiet), (2, early)]), ("a/b#14", "14", [(0, quiet)])]
    assert standing_waits(tasks) == {"wait:13": ([2, 5], "a/b#13 waits: one, two", "a; b")}


def test_a_task_that_cannot_be_read_is_named_by_its_token():
    assert unread_tokens(["13"]) == {"wait:13"}


def test_an_ask_closed_otherwise_than_by_seen_is_opened_again():
    ask = {"asked": "waits", "token": "wait:13", "waits": [0]}
    closed = {"step": "core", "result": "resolved", "token": "wait:13"}
    assert wait_notice_changes([ask, closed], {"wait:13": [0]}) == (["wait:13"], [])


@pytest.mark.parametrize("after, left", [
    ([], True),
    ([{"notice": "gate"}], True),
    ([{"waiting": "gate", "gone": True, "source": "engine"}], False),
    ([{"waiting": "worker", "waiting_for": "pool", "reason": "no model"}], True),
    ([{"started": "worker", "handle": "h"}], False),
    ([{"step": "worker", "result": "done"}], False),
    ([{"asked": "worker", "options": {}}], False),
    ([{"action": "stop"}], False),
    ([{"ended": "done"}], False),
    ([{"started": "worker", "handle": "h", "token": "b"}], True),
])
def test_the_reasons_stay_until_the_task_leaves_the_wait(after, left):
    entry = {"waiting": "gate", "reasons": ["red"], "reason": "red"}
    assert bool(run.reason_waits([entry, *after])) is left


def test_a_wait_may_give_its_text_alone():
    ctx = held(why_from=False)
    stands(ctx)
    stands(ctx)
    assert row(ctx) == "waits: gate: not marked to go"
    assert len(ctx.journal.read()) == 1


def load(folder, text):
    """The shipped settings with `text` as the engine's own."""
    return settings.load(None, machine_file=folder / "machine.toml", machine_text=text, shipped=shipped.DIR)


def gate(folder):
    start = load(folder, "").scheme(REPOSITORY, "task").start
    return f'[workflows.task]\nstart = "gate"\n{GATE.replace(chr(34) + "done" + chr(34), chr(34) + start + chr(34))}'


@pytest.mark.parametrize("fact", ["nothing", "closed"])
def test_why_from_names_a_text_fact(tmp_path, fact):
    text = gate(tmp_path).replace('why_from = "labels"', f'why_from = "{fact}"')
    with pytest.raises(settings.SettingsError, match="no fact"):
        load(tmp_path, text)


def test_only_a_wait_has_a_notice(tmp_path):
    with pytest.raises(settings.SettingsError, match="only a wait"):
        load(tmp_path, "[workflows.task.nodes.worker]\nnotice = true\n")
