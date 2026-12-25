"""Stacked tasks, epics and an unrouted split (vataga/engine: ports.stacking, decide, run, daemon, the GitHub adapter).

Outside is fakes: one world holds several tasks, their branches and PRs; the journals are real ones in a temporary folder.
"""
import dataclasses
from types import SimpleNamespace

from tests.product.core_driver import CoreDriver, pull
from vataga import shipped
import pytest

from tests.engine.numbered import read_queue
from vataga.engine import api, daemon, queue_tree, run, settings, works_on
from vataga.engine.decisions import Ask, End, Step, Wait
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref
from vataga.engine.scheme_flow import SchemeFlow
from vataga.engine.ports import Facts, Pr, Task, read_facts, stacking
from tests.product import world as product_world
from tests.product.world import LOADED, REF1, REPOSITORY, go


def say_yes(tmp_path, number, head):
    Journal(REPOSITORY, number, tmp_path / "state").append(
        {"step": "owner yes on merge", "result": "yes", "head": head, "source": "owner", "payload": f"fork..{head}", "per": {"change": f"fork..{head}"}})      # the yes counts for the change


# ---- stacking

def test_the_second_task_of_an_epic_branches_from_the_first_ones_pr_and_is_retargeted_after_its_merge(tmp_path):
    world, engine = build(tmp_path)
    first = go(engine, 1, None)
    assert first[-1] == "wait owner yes on merge" and world.prs["feat/sp-1/task-1"].base == "main"
    second = go(engine, 2, None)
    assert world.prepared[-1][0] == 2 and ("2", "feat/sp-1/task-1") in [(n.split("-")[1], b) for n, b in world.merged_bases if n == "sp-2"]
    assert {base for number, base in world.prepared if number == 2} == {"feat/sp-1/task-1"}      # branched from the first's branch
    assert world.prs["feat/sp-2/task-2"].base == "feat/sp-1/task-1" and second[-1] == "wait owner yes on merge"
    say_yes(tmp_path, 1, "head-1")
    assert go(engine, 1, "merge")[-1].startswith("step merge: ok")
    world.ahead[("feat/sp-2/task-2", "main")] = 3                  # the merge put commits on main that the branch lacks
    assert run.render(run.step(engine, Ref(engine.repository, 'task', str(2), ''))) == "step retarget: ok"
    assert world.retargets == [(world.prs["feat/sp-2/task-2"].number, "main")] and world.prs["feat/sp-2/task-2"].base == "main"
    assert run.render(run.step(engine, Ref(engine.repository, 'task', str(2), ''))) == "wait owner yes on merge"       # the base is taken in by the merge that finds it moved, not by an interrupt
    assert world.merged_bases[-1] != ("sp-2", "main")


def test_a_task_waits_while_its_blocker_has_no_open_pr(tmp_path):
    world, engine = build(tmp_path)
    outcome = run.step(engine, Ref(engine.repository, 'task', str(2), ''))
    assert outcome.decision == Wait("blocked") and Journal(REPOSITORY, 2, tmp_path / "state").read() == []


def test_plain_queued_tasks_follow_their_blockers_a_waits_then_b_stacks_on_a_pr_or_starts_from_the_base(tmp_path):
    world, engine = build(tmp_path)
    world.members, world.queued = {}, [2, 1]
    assert queue_tree.ordered(read_queue(engine.tracker).tree)[0] == [1, 2]          # the blocker first, whatever the queue's order
    assert run.step(engine, Ref(engine.repository, 'task', str(2), '')).decision == Wait("blocked") and world.prepared == []
    assert run.render(run.step(engine, Ref(engine.repository, 'task', str(2), ''))) == "wait blocked"
    go(engine, 1, None)                                              # A's PR opens
    assert run.step(engine, Ref(engine.repository, 'task', str(2), '')).decision == Step("take task")
    go(engine, 2, "branch")
    assert {base for number, base in world.prepared if number == 2} == {"feat/sp-1/task-1"}


def test_a_blocker_that_closes_before_the_task_starts_lets_it_start_from_the_base(tmp_path):
    world, engine = build(tmp_path)
    assert run.step(engine, Ref(engine.repository, 'task', str(2), '')).decision == Wait("blocked")
    world.states[1] = "closed"
    go(engine, 2, "branch")
    assert {base for number, base in world.prepared if number == 2} == {"main"}


def test_blockers_that_cannot_be_read_hold_the_task(tmp_path):
    world, engine = build(tmp_path)
    world.unreadable = "a blocker of #2 is in another repository"
    outcome = run.step(engine, Ref(engine.repository, 'task', str(2), ''))
    assert outcome.decision == Wait("blocked")       # the scheme's node `blocked` holds it; it names no reason
    assert world.prepared == []


def test_a_task_is_not_held_when_wait_for_blockers_is_off(tmp_path):
    (tmp_path / "engine.toml").write_text("[skills]\nadapter = \"none\"\n[repository_defaults]\nwait_for_blockers = false\n")
    world, engine = build(tmp_path, loaded=settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR))
    assert run.step(engine, Ref(engine.repository, 'task', str(2), '')).decision == Step("take task")


def test_the_shipped_setting_waits():
    assert LOADED.repository_value(REPOSITORY, "wait_for_blockers") is True


def test_a_task_is_not_stacked_when_the_setting_is_off(tmp_path):
    (tmp_path / "engine.toml").write_text("[skills]\nadapter = \"none\"\n[repository_defaults]\nstack_on_blockers = false\n")
    world, engine = build(tmp_path, loaded=settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR))
    go(engine, 1, None)
    assert run.step(engine, Ref(engine.repository, 'task', str(2), '')).decision == Step("take task")        # no stacking, so no waiting for the blocker's PR either
    assert world.prs["feat/sp-1/task-1"].base == "main"


def test_the_shipped_setting_stacks():
    assert LOADED.repository_value(REPOSITORY, "stack_on_blockers") is True


# ---- decide

def facts(**kw):
    base = dict(task=Task(1, "t", "open", None), head="h1", base="main", pr=None, checks="none", closed=False)
    return Facts(**{**base, **kw})


WORKFLOW = SchemeFlow(LOADED.scheme(REPOSITORY, "task"), settings.SettingsLive(LOADED, REPOSITORY), False)


def build(tmp_path, verdicts=None, loaded=LOADED):
    """The product world over the shipped `task` scheme."""
    world, engine = product_world.build(tmp_path, verdicts, loaded)
    engine.workflow = WORKFLOW
    return world, engine


def e(step, result, head=None, source="role", **extra):
    return {"step": step, "result": result, "head": head, "source": source, **extra}


CHANGE = {"per": {"change": "..h1"}}        # the facts here read no fork: the change of the head h1 is `..h1`
EARLY = [e("take task", "ok"), e("branch", "ok"), e("worker", "done", "h1"), e("push", "ok", "h1", **CHANGE)]
CHECKED = EARLY + [e("reviewer", "go", "h1", **CHANGE), e("rules", "ok", "h1"), e("merge base", "ok", "h1"), e("push base", "ok", "h1"),
                   e("checks", "passed", "h1"), e("open PR", "ok", "h1"), e("review status", "ok", "h1", "engine")]
SPLIT = e("worker", "split", "h1", data={"tasks": ["a", "b"]})


@pytest.mark.parametrize("found, journal, expected", [
    (facts(blocked=(1,), wanted="main"), [], Wait("blocked")),
    (facts(blocked=(1,), wanted="main"), EARLY[:1], Step("branch")),                        # begun: not stopped any more
    (facts(pr=7, base="feat/x", wanted="main"), CHECKED, Step("retarget", via="retarget")),
    (facts(pr=7, base="feat/x", wanted="feat/x"), CHECKED, Wait("owner yes on merge")),
    (facts(pr=7, base="feat/x", wanted="main"), CHECKED + [e("owner yes on merge", "yes", "h1", "owner", **CHANGE), e("merge", "ok", "h1")],
     Step("task status: done")),                                                          # merged: no retarget any more
    (facts(pr=7, base="main", wanted="main"), CHECKED, Wait("owner yes on merge")),
    (facts(), EARLY[:3] + [SPLIT], Ask("worker", {})),                                      # a `split` no edge routes goes to the owner
])
def test_decide_stacking_and_an_unrouted_split(found, journal, expected):
    assert WORKFLOW.decisions(found, journal)[0] == expected


# ---- a split the worker answers anyway

def test_a_split_the_worker_answers_anyway_files_no_task_and_asks_the_owner(tmp_path):
    from vataga.engine import inbox
    world, engine = build(tmp_path, {("worker", 1): ("split", {"tasks": ["old"]})})
    seen = go(engine, 1, None)
    assert seen[-1].startswith("ask worker") and world.created == []
    assert inbox.find(engine, REF1).step == "worker"


def test_the_worker_is_not_told_it_may_split(tmp_path):
    world, engine = build(tmp_path)
    go(engine, 1, "worker")
    assert "ask_owner" in engine.agent.prompt and "sub-tasks" not in engine.agent.prompt and '"split"' not in engine.agent.prompt


# ---- the daemon: an epic is its tasks in dependency order

def test_dependency_order_puts_a_blocker_first_whatever_the_numbers():
    class T:
        def blockers(self, number): return {3: [7], 7: [], 5: [3]}[number]
    assert works_on.dependency_order(T(), [3, 5, 7]) == [7, 3, 5]
    assert works_on.dependency_order(T(), [5, 3]) == [3, 5]       # an outside blocker is not this epic's order


def test_a_cycle_is_left_out():
    class T:
        def blockers(self, number): return {1: [2], 2: [1], 3: []}[number]
    assert works_on.dependency_order(T(), [1, 2, 3]) == [3]


def test_an_epic_in_the_queue_is_its_open_tasks_and_not_itself(tmp_path):
    world, engine = build(tmp_path)
    assert queue_tree.ordered(read_queue(engine.tracker).tree) == ([1, 2], {'9': [1, 2]})
    world.states[1] = "closed"
    assert queue_tree.ordered(read_queue(engine.tracker).tree) == ([2], {'9': [2]})


def test_the_daemon_knows_the_tasks_of_an_epic_and_the_owners_order_names_the_epic(tmp_path):
    world, engine = build(tmp_path)
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nengine = "new"\ntracker = "github:a/b"\n'
                                          f'[queue]\norder = ["{REPOSITORY}#9"]\n')
    pull(tmp_path, REPOSITORY)
    driver = CoreDriver(tmp_path / "machine.toml", state=tmp_path / "state", connect=lambda loaded, name: engine)
    driver.poll()
    found = driver.front
    assert sorted(item.reference for item in driver.core.store.ready()) == [f"{REPOSITORY}#1", f"{REPOSITORY}#2"]
    status, queue = api.ROUTES[("GET", "/api/queue")](SimpleNamespace(daemon=found, loaded=found.loaded), {}, {}, b"")
    assert status == 200 and queue["order"] == [f"{REPOSITORY}#1", f"{REPOSITORY}#2"]
    assert [r.reference for r in api.read_rows(SimpleNamespace(daemon=found, loaded=found.loaded))[2]] == [f"{REPOSITORY}#1", f"{REPOSITORY}#2"]


def test_stacking_chooses_the_blocker_containing_all_current_heads():
    class Tracker:
        def blockers(self, number): return [1, 2]
    class Host:
        def pr_for_branch(self, branch):
            return Pr(int(branch), 'open', 'head-' + branch, 'main', branch, '')
    class Git:
        def contains(self, ancestor, head, fetch): return (ancestor, head) == ('head-1', 'head-2')
    assert stacking(Tracker(), Host(), Git(), 3, 'main', branch_of=str) == ('2', ())


class TwoBlockers:
    def task(self, number): return Task(number, "t", "open", None)
    def blockers(self, number): return [1, 2]


class PrsByNumber:
    """The branch of blocker `n` is `str(n)`, its PR's head `head-n`."""

    def pr_for_branch(self, branch):
        return Pr(int(branch), "open", "head-" + branch, "main", branch, "") if branch else None

    def checks(self, head): return "none"


class Heads:
    def __init__(self, *held, unfetched=()):
        self.held, self.unfetched = set(held), set(unfetched)

    def contains(self, ancestor, head, fetch):
        if fetch:
            self.unfetched.clear()
        return not self.unfetched & {ancestor, head} and (ancestor, head) in self.held


@pytest.mark.parametrize("held", [(), (("head-1", "head-2"),)])
def test_a_task_begun_on_the_default_keeps_its_base_and_waits_for_blockers_added_since(held):
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(*held), 3, "main", branch_of=str, begun_on="main") == ("main", (1, 2))
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(*held), 3, "main", wait=False, branch_of=str, begun_on="main") == ("main", ())


def test_a_task_begun_on_a_blocker_keeps_its_base_and_reports_an_independent_new_blocker():
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(), 3, "main", branch_of=str, begun_on="2") == ("2", (1,))
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(), 3, "main", wait=False, branch_of=str, begun_on="2") == ("2", ())
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(("head-1", "head-2")), 3, "main", branch_of=str, begun_on="2") == ("2", ())


def test_a_task_begun_on_a_blocker_reports_a_new_blocker_without_a_pr():
    found = stacking(TwoBlockers(), PrsByNumber(), Heads(), 3, "main", branch_of=lambda n: "2" if n == 2 else None, begun_on="2")
    assert found == ("2", (1,))


def test_the_facts_do_not_fetch_for_ancestry_so_a_head_not_yet_local_waits():
    git = Heads(("head-1", "head-2"), unfetched=("head-1",))
    found = read_facts(TwoBlockers(), PrsByNumber(), 3, None, git=git, stack=True, target="main", branch_of=str, fetch=True)
    assert (found.wanted, found.blocked) == ("main", (1, 2))


def test_unreadable_begun_base_holds_task():
    class Host:
        def pr_for_branch(self, branch): raise RuntimeError('host unavailable')
    assert stacking(None, Host(), None, 3, 'main', begun_on='blocker') == ('blocker', ('blockers unreadable: host unavailable',))


class UnreadableHost:
    def __init__(self, own_base=None): self.own_base = own_base
    def pr_for_branch(self, branch):
        if branch == "task":
            return Pr(number=9, head="h", base=self.own_base, branch="task", state="open") if self.own_base else None
        raise RuntimeError("host unavailable")
    def branch_head(self, branch): return "h"
    def checks(self, head): return "none"
    def default_branch(self): return "main"


class AnyGit:
    def base_ahead(self, *a): return 0
    def fork_point(self, base, head): return "fork"
    def clean_merge(self, commit, first, second): return False
    def conflict(self, branch): return False
    def commit(self, branch): return "c"
    def local_head(self, branch): return self.branch_head(branch, "local")
    def branch_head(self, branch, where): return None


@pytest.mark.parametrize("own_base,wait,expected_blocked", [
    (None, True, ("blockers unreadable: host unavailable",)),
    ("blocker", True, ("blockers unreadable: host unavailable",)),
    ("main", True, ("blockers unreadable: host unavailable",)),
    ("main", False, ()),
])
def test_a_failed_read_never_moves_a_task_off_its_base(own_base, wait, expected_blocked):
    found = read_facts(TwoBlockers(), UnreadableHost(own_base), 3, "task", git=AnyGit(), stack=True, wait=wait, target="main", begun_on="blocker")
    assert found.wanted == (own_base or "blocker")
    assert found.blocked == expected_blocked


def test_default_base_still_waits_for_new_blocker_without_pr():
    class Tracker:
        def blockers(self, number): return [1]
    class Host:
        def pr_for_branch(self, branch): return None
    assert stacking(Tracker(), Host(), None, 3, 'main', branch_of=str, begun_on='main') == ('main', (1,))


def test_default_base_reports_unreadable_blockers():
    class Tracker:
        def blockers(self, number): raise RuntimeError('tracker unavailable')
    assert stacking(Tracker(), None, None, 3, 'main', begun_on='main') == ('main', ('blockers unreadable: tracker unavailable',))


def test_a_task_begun_on_a_blocker_whose_pr_is_gone_is_restacked_on_the_open_blocker_left():
    class OnlyFirst(PrsByNumber):
        def pr_for_branch(self, branch):
            return None if branch == "2" else super().pr_for_branch(branch)

    assert stacking(TwoBlockers(), OnlyFirst(), Heads(), 3, "main", branch_of=str, begun_on="2") == ("1", (2,))


def test_a_task_begun_on_a_blocker_whose_pr_is_closed_never_chooses_another_blockers_branch():
    class ClosedSecond(PrsByNumber):
        def pr_for_branch(self, branch):
            pr = super().pr_for_branch(branch)
            return dataclasses.replace(pr, state="closed") if pr is not None and branch == "2" else pr

    assert stacking(TwoBlockers(), ClosedSecond(), Heads(), 3, "main", branch_of=str, begun_on="2") == ("main", (1, 2))
    assert stacking(TwoBlockers(), ClosedSecond(), Heads(), 3, "main", wait=False, branch_of=str, begun_on="2") == ("main", ())


def test_a_task_not_begun_is_stacked_on_the_open_blocker_that_holds_the_other_one():
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(("head-1", "head-2")), 3, "main", branch_of=str) == ("2", ())
    assert stacking(TwoBlockers(), PrsByNumber(), Heads(), 3, "main", branch_of=str) == ("main", (1, 2))
