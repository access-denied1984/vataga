"""The notice of a hold (ADR 0009, decision 5): `open_ask_of` finds one token's notice in journal 0, and `model_wait` notes nothing of a task
when every closed model of its role is closed by a hold."""
from types import SimpleNamespace

from vataga.engine import inbox, providers, run

DAEMON = {"asked": "newer runs", "options": {}, "head": None, "source": "daemon"}
HOLD = {"asked": "held: nous: limit until 07:40", "options": {}, "head": None, "token": "hold:nous", "source": "daemon"}
HOLD_ENDS = {"step": "daemon", "result": "released", "token": "hold:nous", "source": "daemon"}


def test_the_notice_of_a_hold_does_not_hide_the_notice_of_the_daemon():
    entries = [DAEMON, HOLD]
    assert inbox.open_ask_of(entries) == DAEMON
    assert inbox.open_ask_of(entries, "hold:nous") == HOLD


def test_the_end_of_a_hold_closes_its_notice_only():
    entries = [DAEMON, HOLD, HOLD_ENDS]
    assert inbox.open_ask_of(entries, "hold:nous") is None
    assert inbox.open_ask_of(entries) == DAEMON


def test_a_close_of_the_daemon_leaves_the_notice_of_a_hold_open():
    entries = [DAEMON, HOLD, {"step": "daemon", "result": "taken over", "source": "daemon"}]
    assert inbox.open_ask_of(entries) is None
    assert inbox.open_ask_of(entries, "hold:nous") == HOLD


def test_a_held_write_does_not_hide_a_notice():
    entries = [DAEMON, {"asked": "write held", "write": "abc", "options": {}, "source": "engine"}]
    assert inbox.open_ask_of(entries) == DAEMON


def test_no_notice_gives_none():
    assert inbox.open_ask_of([]) is None
    assert inbox.open_ask_of([DAEMON], "hold:laptop") is None


class Journal:
    def __init__(self):
        self.entries = []

    def read(self):
        return list(self.entries)

    def append(self, entry):
        self.entries.append(entry)


def waiting(reasons):
    values = {"tiers": ["local", "standard"], "roles.worker.tier_min": "local"}
    ctx = SimpleNamespace(loaded=SimpleNamespace(value=values.get), journal=Journal(), facts=SimpleNamespace(head="h"))
    return ctx, run.model_wait(ctx, "worker", "worker", providers.Wait(None, tuple(reasons)))


def test_a_role_with_every_closed_model_held_notes_no_notice_and_still_waits_for_the_pool():
    ctx, pending = waiting(["nous:solar: held: limit: HTTP 429", "nous:hermes: held: unavailable"])
    assert ctx.journal.entries == []
    assert pending.wait["waiting_for"] == "pool" and pending.wait["pools"] == ["nous"]


def test_a_role_with_a_model_closed_for_another_reason_notes_the_notice():
    ctx, _ = waiting(["nous:solar: held: limit: HTTP 429", "laptop:qwen: banned"])
    assert [e["notice"] for e in ctx.journal.entries if "notice" in e] == \
        ["worker waits for a pool: no model of tier local or higher is open (nous, laptop)"]
