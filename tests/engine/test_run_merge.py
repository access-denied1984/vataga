"""Merges into one target run one at a time (`run.merge_lock`): the read of the target, the up-to-date check, the merge and the check of its
result are one span. A fake host and git record the order; two threads merge into the same target. A push merge the gate held or refused is
journalled not sent, so recovery runs it again instead of settling it against a target that moved while the write waited."""
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from vataga.engine import inbox, run
from vataga.engine.decisions import End
from tests.engine.test_git_adapter import run as sh, world  # noqa: F401  (fixture)
from vataga.engine.writes import gate

SETTINGS = {"merge_via": "host", "require_up_to_date": True, "merge_method": "merge"}


class Host:
    """A code host whose target moves on every merge; `merge` takes a moment, so an unlocked second merge reads the old target meanwhile."""

    def __init__(self):
        self.target, self.moves, self.events, self.guard = "t0", 0, [], threading.Lock()

    def pr_for_branch(self, branch): return None

    def branch_head(self, branch):
        with self.guard:
            self.events.append("branch_head")
            return self.target

    def merge(self, pr, head):
        time.sleep(0.2)
        with self.guard:
            self.events.append("merge")
            self.moves += 1
            self.merged_over, self.target = self.target, f"t{self.moves}"

    def pr(self, number):
        with self.guard:
            return SimpleNamespace(merge_commit="mc", state="merged", head="h", base="master", commits=1)

    def first_parents(self, sha, count): return [self.merged_over]


class Git:
    def contains(self, ancestor, head, fetch): return ancestor == "t0"      # a head made over the first target only


def context(tmp_path, host, git=None, **settings):
    values = {**SETTINGS, **settings}
    return SimpleNamespace(
        engine=SimpleNamespace(repository="demo", state=tmp_path), host=host, git=git or Git(), branch="feat/x", entries=[],
        facts=SimpleNamespace(base="master", head="h", pr=7, wanted=None, target="master", in_epic_branch=False, epic=None),
        source=lambda: ("local", False), journal=SimpleNamespace(append=lambda entry: None),
        loaded=SimpleNamespace(repository_value=lambda repository, key: values.get(key), value=lambda key, default=None: 1),
        works=SimpleNamespace(recheck=None))


def merge_in_threads(tmp_path, host):
    found = []
    threads = [threading.Thread(target=lambda: found.append(run.host_merge_now(context(tmp_path, host), "merge"))) for _ in range(2)]
    for thread in threads:
        thread.start()
        time.sleep(0.05)
    for thread in threads:
        thread.join(5)
    return found


def test_merges_into_one_target_are_serial(tmp_path):
    host = Host()
    merge_in_threads(tmp_path, host)
    assert host.events == ["branch_head", "merge", "branch_head"]       # the second head is read after the first merge; behind, it merges nothing


def test_second_merge_sees_the_moved_target(tmp_path):
    host = Host()
    found = merge_in_threads(tmp_path, host)
    assert sorted(done.result for done in found) == ["behind", "ok"] and host.moves == 1
    assert [done.data["old"] for done in found if done.result == "behind"] == ["t1"]


def test_merge_lock_does_not_block_branch_lock(tmp_path):
    engine = SimpleNamespace(repository="demo", state=tmp_path)
    taken = []

    def take():
        with run.merge_lock(engine, "master"):
            taken.append("merge")

    with run.branch_lock(engine, "master"):         # a branch of the same name is held: the merge lock is another lock
        thread = threading.Thread(target=take)
        thread.start()
        thread.join(2)
    assert taken == ["merge"] and not thread.is_alive()


def recording(monkeypatch):
    seen = []

    @contextmanager
    def lock(engine, target):
        seen.append(("in", target))
        yield
        seen.append(("out", target))

    monkeypatch.setattr(run, "merge_lock", lock)
    return seen


def test_merge_locally_takes_the_same_lock(tmp_path, monkeypatch):
    seen = recording(monkeypatch)

    class LocalGit:
        @contextmanager
        def integration_lock(self, wait):
            yield

        def main_checkout(self): return tmp_path

        def prepare_merge(self, *args):
            seen.append(("plan", None))
            return SimpleNamespace(outcome="behind", old="t1")

    ctx = context(tmp_path, Host(), LocalGit())
    ctx.subject = SimpleNamespace(id=7, number=7, title="calc: add power")
    ctx.loaded.repository_value = lambda repository, key: {"require_up_to_date": True, "merge_message": "merge {number}: {title}"}.get(key)
    assert run.git_merge_locally(ctx, "merge locally").result == "behind"
    assert seen == [("in", "master"), ("plan", None), ("out", "master")]


def test_host_push_merge_takes_the_same_lock(tmp_path, monkeypatch):
    seen = recording(monkeypatch)

    class PushGit:
        def branch_head(self, target, where):
            seen.append(("read", None))
            return "t1"

        def contains(self, ancestor, head, fetch): return False

    ctx = context(tmp_path, Host(), PushGit(), merge_via="push")
    assert run.host_merge_now(ctx, "merge").result == "behind"
    assert seen == [("in", "master"), ("read", None), ("out", "master")]


class RemoteGit:
    """The target of a push merge, at `t1` until moved; `push_merge` raises the `errors` in order, then pushes."""

    def __init__(self, *errors):
        self.target, self.errors, self.merges = "t1", list(errors), []

    def branch_head(self, target, where): return self.target

    def contains(self, ancestor, head, fetch): return True

    def build_merge(self, base, head, text):
        self.merges.append((base, head))
        return f"m{len(self.merges)}"

    def push_merge(self, target, base, new):
        if self.errors:
            raise self.errors.pop(0)


def push_world(tmp_path, *errors):
    """A push merge against a journal that records: the PR is open at the approved head, and `push_merge` raises the `errors` in order."""
    entries = []
    return SimpleNamespace(
        engine=SimpleNamespace(repository="demo", state=tmp_path), host=SimpleNamespace(
            pr=lambda number: SimpleNamespace(state="open", head="h", base="master", merge_commit="mc", commits=1),
            pr_for_branch=lambda branch: SimpleNamespace(number=7, state="open", head="h", base="master", url="https://pr")),
        git=RemoteGit(*errors), branch="feat/x", entries=entries,
        subject=SimpleNamespace(id=7, number=7, title="calc: add power"),
        facts=SimpleNamespace(base="master", head="h", pr=7, wanted=None, target="master", in_epic_branch=False, epic=None),
        source=lambda: ("local", False), journal=SimpleNamespace(append=entries.append),
        loaded=SimpleNamespace(repository_value=lambda repository, key: {"merge_via": "push", "require_up_to_date": True,
                                                                        "merge_message": "merge {number}: {title}"}.get(key),
                               value=lambda key, default=None: 1))


@pytest.mark.parametrize("error", [gate.WriteHeld("outcome of m1 is open", ("m1",)), gate.WriteRefused("superseded by 2")])
def test_a_held_push_merge_is_not_unchecked_when_the_target_moves(tmp_path, error):
    """The push the gate held or refused never left: while the merge waits the target may move, and the next step must not settle that
    attempt as `unchecked` — recovery reads its start as not sent, runs the merge again, and the start stays unfinished (no start is closed
    by the mark), so an earlier start that may have been sent is still there to be settled."""
    ctx = push_world(tmp_path, error)
    with pytest.raises(type(error)):
        run.host_push_merge(ctx, "merge", None, "master", "h", False)
    [start] = [e for e in ctx.entries if "started" in e]
    [marked] = [e for e in ctx.entries if "not_sent" in e]
    assert marked["not_sent"] == start["attempt"]                    # the mark ties to that one start
    assert not {"step", "started", "aborted"} & marked.keys()        # and closes no start: recovery still sees it
    ctx.git.target = "t9"                                            # the target moves while the write waits
    assert run.merge_recover(ctx, "merge", run.unfinished(ctx.entries)[("merge", "")]) is None


def test_an_earlier_start_that_may_have_been_sent_is_still_settled_by_itself(tmp_path):
    """A crash during the push leaves a start that may have been sent; the replay the gate held is marked not sent. The mark of the
    replay must not hide the earlier start: it is still settled against its own base and new, not against the replay's."""
    ctx = push_world(tmp_path, RuntimeError("the engine died during the push"), gate.WriteHeld("outcome of m1 is open", ("m1",)))
    with pytest.raises(RuntimeError):
        run.host_push_merge(ctx, "merge", None, "master", "h", False)
    with pytest.raises(gate.WriteHeld):
        run.host_push_merge(ctx, "merge", None, "master", "h", False)
    started = run.unfinished(ctx.entries)[("merge", "")]
    [first, second] = started
    assert second["new"] != first["new"]                              # the replay builds its own merge commit
    [marked] = [e for e in ctx.entries if "not_sent" in e]
    assert marked["not_sent"] == second["attempt"]                    # only the replay is marked not sent
    ctx.git.target = "t9"                                             # the target moves while the merge waits
    found = run.merge_recover(ctx, "merge", started)
    assert found is not None and found.result == "unchecked"
    assert found.data["old"] == first["base"]
    assert found.data["reason"] == f"the target is neither {first['base']} nor {first['new']}"


# ---- a pinned round whose graph holds no ask before the write: the owner is asked at the write itself

def pinned_local(tmp_path, monkeypatch, world):   # noqa: F811
    from tests.engine import test_local_merge as local
    repo, _, _, engine = local.build(tmp_path, monkeypatch, world, standing="")
    assert local.step(engine) == ("merge base", "ok")
    before = sh(repo, "rev-parse", "master")
    return repo, engine, before


def open_questions(tmp_path):
    from tests.engine import test_run as base
    return [e["asked"] for e in base.journal(tmp_path).read() if "asked" in e]


def test_pinned_round_without_requires_asks_owner_once(tmp_path, monkeypatch, world):   # noqa: F811
    from tests.engine import test_run as base
    repo, engine, before = pinned_local(tmp_path, monkeypatch, world)
    for _ in range(3):
        assert base.label(base.engine_step(engine)) == ("merge locally: approval", None)
    assert open_questions(tmp_path) == ["merge locally: approval"]
    assert sh(repo, "rev-parse", "master") == before


def test_answering_pinned_approval_resumes_same_write(tmp_path, monkeypatch, world):   # noqa: F811
    from tests.engine import test_run as base
    repo, engine, before = pinned_local(tmp_path, monkeypatch, world)
    base.engine_step(engine)
    assert base.label(inbox.answer(engine, base.TASK, "yes")) == ("merge locally", "ok")
    assert sh(repo, "rev-parse", "master") != before


def test_pinned_approval_yes_and_stop_through_inbox(tmp_path, monkeypatch, world):   # noqa: F811
    from tests.engine import test_run as base
    repo, engine, before = pinned_local(tmp_path, monkeypatch, world)
    base.engine_step(engine)
    outcome = inbox.answer(engine, base.TASK, "stop")
    assert outcome.decision == End("stopped by the owner")  # this graph has no `stop` end node
    assert sh(repo, "rev-parse", "master") == before


def test_pinned_round_with_earlier_owner_yes_proceeds(tmp_path, monkeypatch, world):   # noqa: F811
    from tests.engine import test_run as base
    repo, engine, before = pinned_local(tmp_path, monkeypatch, world)
    head = run.read(engine, base.TASK, base.journal(tmp_path).read()).head
    base.journal(tmp_path).append({"step": "merge locally: approval", "result": "yes", "source": "owner", "head": head, "payload": head})
    assert base.label(base.engine_step(engine)) == ("merge locally", "ok")
    assert open_questions(tmp_path) == []
