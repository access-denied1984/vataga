"""`push` waits for the pull request to show the head it pushed, and says `not shown` after `APPEAR_WAIT` seconds (ADR 0018, decision 9)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from vataga.engine import ports, run
from vataga.engine.run import Done, Pending

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


class Journal:
    def __init__(self, entries=()):
        self.entries = list(entries)

    def read(self):
        return list(self.entries)

    def append(self, entry):
        self.entries.append({**entry, "at": NOW.isoformat(timespec="seconds")})
        return self.entries[-1]


def ctx_of(shows, *, now=NOW, entries=(), state="open", local=False, pull=True):
    found = ports.Pr(number=3, state=state, head=shows, base="main", branch="feat/x") if pull else None
    clock = {"now": now}
    return SimpleNamespace(branch="feat/x", journal=Journal(entries), local=lambda: local, host=SimpleNamespace(pr_for_branch=lambda branch: found),
                           engine=SimpleNamespace(now=lambda: clock["now"]), loaded=SimpleNamespace(value=lambda key: 60)), clock


def test_a_pull_request_that_shows_the_head_is_ok():
    ctx, _ = ctx_of("new")
    assert run.head_shown(ctx, "new") == Done("ok", {"commit": "new"}, head="new")


def test_no_pull_request_a_closed_one_and_a_local_workflow_have_nothing_to_show_it():
    for found in (ctx_of("old", pull=False), ctx_of("old", state="closed"), ctx_of("old", local=True)):
        assert run.head_shown(found[0], "new").result == "ok"


def test_an_old_head_is_waited_for_until_the_wait_is_over():
    ctx, clock = ctx_of("old")
    found = run.head_shown(ctx, "new")
    assert isinstance(found, Pending) and found.retry_at == NOW.timestamp() + 60
    assert [e["pushed"] for e in ctx.journal.entries] == ["new"]       # the clock of the wait: the push of this head
    clock["now"] = NOW + timedelta(seconds=run.APPEAR_WAIT - 1)
    assert isinstance(run.head_shown(ctx, "new"), Pending)
    assert [e["pushed"] for e in ctx.journal.entries] == ["new"]       # not written again


def test_the_wait_ends_with_not_shown_and_the_old_head_in_its_data():
    ctx, clock = ctx_of("old", entries=[{"pushed": "new", "at": NOW.isoformat(timespec="seconds")}], now=NOW + timedelta(seconds=run.APPEAR_WAIT))
    ctx.facts = SimpleNamespace(head="old")
    found = run.head_shown(ctx, "new")
    assert (found.result, found.data) == ("not shown", {"commit": "new", "shown": "old"})


def test_a_push_of_another_head_does_not_count_for_this_one():
    ctx, _ = ctx_of("old", entries=[{"pushed": "earlier", "at": (NOW - timedelta(hours=1)).isoformat(timespec="seconds")}])
    assert isinstance(run.head_shown(ctx, "new"), Pending)
