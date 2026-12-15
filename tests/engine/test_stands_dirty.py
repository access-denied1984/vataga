"""The dirty slot: one notice with options per repository, and what each answer does (real processes)."""
import json
import shlex
import time
from types import SimpleNamespace

from vataga.engine import daemon, inbox, run, stands
from vataga.engine.journal import Journal
from tests.engine.test_settings import home  # noqa: F401
from tests.engine.test_stands_reconcile import (REF, bring_up, claim, claims, context, daemon_of, end_round,  # noqa: F401
                                                log_of, noting, python, recover, stand, start, until, where)

REPOSITORY = "owner/app"


def zero(ctx):
    return Journal(REPOSITORY, "0", ctx.engine.state)


def reconcile(ctx):
    def journal_of(repository, ref):
        return ctx.journal.read() if ctx.journal.path.exists() else None
    return stands.reconcile(ctx.loaded, journal_of, run.command_runner(ctx.engine), time.time(), log=lambda text: None,
                            notices_of=lambda repository: Journal(repository, "0", ctx.engine.state))


def opened(ctx):
    """`[(qid, entry)]` of the open notices of journal 0."""
    entries = zero(ctx).read()
    return list(zip(inbox.qids_of(f"{REPOSITORY}#0", entries), inbox.open_asks(entries)))


def answer(ctx, option):
    [(qid, _)] = opened(ctx)
    inbox.answer_qid(ctx.engine, qid, option)


def failing(tmp_path, runs):
    """A `down` that fails while the file `broken` exists."""
    broken = tmp_path / "broken"
    broken.write_text("")
    return python("import os, sys; open(sys.argv[1], 'a').write(sys.argv[3] + '\\n'); print('cannot stop: ' + sys.argv[4]); "
                  "sys.exit(int(os.path.exists(sys.argv[2])))", str(runs), str(broken), "{stand}", "SECRET"), broken


def dirtied(context, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("down-secret")
    runs = tmp_path / "runs"
    down, broken = failing(tmp_path, runs)
    ctx = context(down=down.replace("SECRET", f"'{{file:{secret}}}'"))
    bring_up(ctx)
    end_round(ctx)
    until(lambda: claims(ctx) == {"app": "dirty"}, lambda: reconcile(ctx))
    return ctx, broken


def test_down_fails_dirty(context, tmp_path):
    ctx, _ = dirtied(context, tmp_path)
    for _ in range(3):
        reconcile(ctx)
    [(qid, asked)] = opened(ctx)
    assert asked["asked"] == "stand app#1 did not stop" and asked["options"] == ["retry down", "mark free"]
    assert "cannot stop: ***" in asked["reason"] and "down-secret" not in zero(ctx).path.read_text()
    [row] = json.loads((where(ctx) / stands.FILE).read_text())["notices"]
    assert (row["stand"], row["slot"], row["repository"], row["qid"]) == ("app", 1, REPOSITORY, qid)
    assert claims(ctx) == {"app": "dirty"} and log_of(tmp_path, "runs") == ["app"]


def test_second_dirty_slot_waits_for_its_own_notice(context, tmp_path):
    ctx = context(extra="[stand_defaults]\nslots = 2\n")
    for number in (12, 13):
        stands.take(where(ctx), {"app": 2}, (REPOSITORY, f"{REPOSITORY}#{number}", 0), {}, number)
    for slot in (1, 2):
        stands.update(where(ctx), "app", slot, state="dirty")
    reconcile(ctx)
    reconcile(ctx)
    assert [asked["asked"] for _, asked in opened(ctx)] == ["stand app#1 did not stop"]
    answer(ctx, "mark free")
    reconcile(ctx)
    assert [asked["asked"] for _, asked in opened(ctx)] == ["stand app#2 did not stop"]


def test_retry_down_answer(context, tmp_path):
    ctx, broken = dirtied(context, tmp_path)
    reconcile(ctx)
    broken.unlink()
    answer(ctx, "retry down")
    until(lambda: claims(ctx) == {}, lambda: reconcile(ctx))
    reconcile(ctx)
    assert log_of(tmp_path, "runs") == ["app", "app"] and opened(ctx) == []
    assert json.loads((where(ctx) / stands.FILE).read_text())["notices"] == []


def test_retry_down_that_fails_again_asks_again(context, tmp_path):
    ctx, _ = dirtied(context, tmp_path)
    reconcile(ctx)
    [(first, _)] = opened(ctx)
    answer(ctx, "retry down")
    until(lambda: [qid for qid, _ in opened(ctx)] not in ([], [first]), lambda: reconcile(ctx))
    assert claims(ctx) == {"app": "dirty"} and log_of(tmp_path, "runs") == ["app", "app"]


def test_retry_down_while_the_round_is_live_on_a_partial_failure(context, tmp_path):
    runs, broken = tmp_path / "runs", tmp_path / "broken"
    broken.write_text("")
    down = 'import os, sys; open(sys.argv[1], "a").write("api\\n"); sys.exit(int(os.path.exists(sys.argv[2])))'   # no backslash inside an f-string: Python 3.11
    extra = (f"[stands.api]\nup = {json.dumps(python('import sys; sys.exit(1)'))}\n"
             f"down = {json.dumps(python(down, str(runs), str(broken)))}\n"
             '[repositories."owner/app".live_check.surfaces.api]\nstand = "api"\n')
    ctx = context(down=noting(runs, "app"), extra=extra)
    found = start(ctx)
    for _ in range(300):
        if not isinstance(found, run.Pending):
            break
        reconcile(ctx)
        time.sleep(0.05)
        found = recover(ctx)
    assert found.result == "failed" and claims(ctx) == {"api": "dirty", "app": "held"}
    reconcile(ctx)
    broken.unlink()
    answer(ctx, "retry down")
    until(lambda: claims(ctx) == {"app": "held"}, lambda: reconcile(ctx))
    reconcile(ctx)
    assert log_of(tmp_path, "runs") == ["api", "api"]


def test_mark_free_answer_frees_only_that_slot(context, tmp_path):
    ctx = context(extra="[stand_defaults]\nslots = 2\n")
    for number in (12, 13):
        stands.take(where(ctx), {"app": 2}, (REPOSITORY, f"{REPOSITORY}#{number}", 0), {}, number)
    stands.update(where(ctx), "app", 1, state="dirty")
    stands.update(where(ctx), "app", 2, state="dirty")
    stands.add_waiter(where(ctx), "app", REPOSITORY, f"{REPOSITORY}#14")
    reconcile(ctx)
    answer(ctx, "mark free")
    assert set(reconcile(ctx)) == {f"{REPOSITORY}#12", f"{REPOSITORY}#14"}
    assert [(c.slot, c.state) for c in stands.read(where(ctx))] == [(2, "dirty")]


def test_mark_free_wakes_although_the_next_notice_cannot_be_opened(context, tmp_path, monkeypatch):
    ctx = context(extra="[stand_defaults]\nslots = 2\n")
    for number in (12, 13):
        stands.take(where(ctx), {"app": 2}, (REPOSITORY, f"{REPOSITORY}#{number}", 0), {}, number)
    stands.update(where(ctx), "app", 1, state="dirty")
    stands.update(where(ctx), "app", 2, state="dirty")
    stands.add_waiter(where(ctx), "app", REPOSITORY, f"{REPOSITORY}#14")
    reconcile(ctx)
    answer(ctx, "mark free")

    def refuse(*args, **kwargs):
        raise OSError("no space")
    monkeypatch.setattr(Journal, "append", refuse)
    assert set(reconcile(ctx)) == {f"{REPOSITORY}#12", f"{REPOSITORY}#14"}


def test_a_crash_before_the_notice_was_written_or_named_leaves_one_notice(context, tmp_path):
    ctx = context()
    stands.take(where(ctx), {"app": 1}, (REPOSITORY, REF, 0), {}, 1)
    stands.update(where(ctx), "app", 1, state="dirty")
    reconcile(ctx)
    path = where(ctx) / stands.FILE
    data = json.loads(path.read_text())
    data["notices"][0]["qid"] = None            # died before the id was saved
    path.write_text(json.dumps(data))
    reconcile(ctx)
    [(qid, _)] = opened(ctx)
    assert json.loads(path.read_text())["notices"][0]["qid"] == qid
    zero(ctx).path.unlink()                     # died before the entry was appended
    reconcile(ctx)
    assert len(opened(ctx)) == 1


def test_the_daemon_opens_the_notice(context, tmp_path):
    ctx = context()
    stands.take(where(ctx), {"app": 1}, (REPOSITORY, REF, 0), {}, 1)
    stands.update(where(ctx), "app", 1, state="dirty")
    found = daemon_of(ctx, tmp_path)
    found.inbox_changed = False
    daemon.Daemon.reconcile_stands(found)
    assert [asked["asked"] for _, asked in opened(ctx)] == ["stand app#1 did not stop"]
    assert found.inbox_changed                  # the notifier looks at the inbox only then
    found.inbox_changed = False
    daemon.Daemon.reconcile_stands(found)
    assert not found.inbox_changed              # nothing new
