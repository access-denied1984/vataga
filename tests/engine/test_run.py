"""`engine step`: one step of a task, read from facts and the journal, recorded before and after (vataga/engine/run.py).

Everything outside is a fake: tracker, code host, git and agent. The journal is a real one in a temporary folder.
"""
from vataga import shipped
import fcntl
import json
import os
from dataclasses import replace
from types import SimpleNamespace
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.engine.numbered import Numbered
from vataga.engine import adapter_agent, agents, processes, providers, run, settings, test_runs
from vataga.engine.journal import state_root
from vataga.engine.adapters.git import clean, status_outside
from vataga.engine.agent import FINISHED, RUNNING, UNKNOWN
from vataga.engine.decisions import Ask, End, Step, Wait
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr, PushContentRefused, PushRefused, RemoteMoved, StaleHead, Task
from vataga.engine.refs import Ref
from vataga.engine.scheme_flow import SchemeFlow
from vataga.engine.works_on import WORKS_ON
from tests.engine import schemes

REPOSITORY = "demo"
NUMBER = 7
TASK = Ref(REPOSITORY, "task", str(NUMBER), "")      # the reference of the task under test


USAGE = {"input": 5, "output": 6, "cache_read": 7, "cache_write": 8, "reasoning": 2}


class Crash(BaseException):
    """The engine process dies here: nothing after it runs, and no handler of an ordinary error sees it."""


class World:
    """The outside: one task, its branch and PR, the local clone."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.status, self.closed = "ready", False
        self.local, self.remote, self.merged = "c0", {}, False
        self.branched = False       # there is a local branch of the task
        self.pr_number, self.created, self.checks_result = None, 0, "passed"
        self.statuses, self.merges, self.crash = [], 0, None
        self.commits = 0
        self.merge_conflict = self.conflict = False
        self.cleanups = 0
        self.close_reasons = []
        self.branch, self.opened = "feat/sp-7/calc-add-power", None
        self.edits = []
        self.threads = []
        self.target_head, self.contained, self.parents, self.commits_in_pr = "m0", True, None, 1
        self.contains_calls, self.parent_calls = [], []
        self.take_in_answer, self.take_in_commit, self.take_ins = None, None, []     # what `take_in` answers, the head it leaves the worktree at, and the `last` it was given

    def pr(self, branch):
        if self.pr_number is None:
            return None
        return Pr(self.pr_number, "merged" if self.merged else "open", self.remote[branch], "main", branch, "https://pr",
                  merge_commit="mc" if self.merged else "", commits=self.commits_in_pr)


class Tracker(Numbered):
    def __init__(self, world): self.w = world

    def task(self, number):
        return Task(number, "calc: add power", "closed" if self.w.closed else "open", self.w.status, "https://t/7", "the body")

    def closing_reference(self, number): return f"Closes #{number}"
    def blockers(self, number): return []
    def epic_tasks(self, number): return []
    def epic_of(self, number): return None
    def mentions(self, me, since): return []
    def find_marked(self, marker): return []

    def close(self, number, reason):
        if self.w.closed:
            return False
        self.w.closed = True
        self.w.close_reasons.append(reason)
        return True

    def set_status(self, number, event):
        if self.w.status == event:
            return False
        self.w.status = event
        self.w.statuses.append(event)
        return True


class Host:
    def __init__(self, world): self.w = world

    def pr_for_branch(self, branch): return self.w.pr(branch)
    def pr(self, number): return self.w.pr(self.w.branch)
    def branch_head(self, branch): return self.w.target_head if branch == "main" else self.w.remote.get(branch)

    def first_parents(self, sha, count):
        self.w.parent_calls.append((sha, count))
        return list(self.w.parents if self.w.parents is not None else ["m0"] * count)[:count]
    def default_branch(self): return "main"
    def me(self): return "me"
    def checks(self, head): return self.w.checks_result
    def me(self): return "me"
    def open_prs(self): return []
    def threads(self, pr): return self.w.threads

    def open_pr(self, branch, base, title, body):
        if self.w.pr_number is None:
            self.w.pr_number = 12
            self.w.created += 1
            self.w.opened = (title, body)
        if self.w.crash == "open_pr":
            raise Crash()
        return self.w.pr(branch)

    def edit_pr(self, pr, body):
        self.w.edits.append((pr, body))
        return True

    def merge(self, pr, head):
        if self.w.crash == "stale":
            raise StaleHead("moved")
        if head != self.w.remote[self.w.pr(self.w.branch).branch]:
            raise StaleHead("moved")
        if self.w.merged:
            return False
        self.w.merged = True
        self.w.merges += 1
        if self.w.crash == "merge":
            raise Crash()
        return True


class Git:
    def __init__(self, world):
        self.w = world

    def folder(self, number, n=1): return str(self.w.tmp / "sp-7") + (f"-r{n}" if n > 1 else "")
    def exists(self, branch): return branch == getattr(self, "on_remote", None)

    def prepare(self, branch, folder, base=None, *_):
        Path(folder).mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", folder], check=True)
        self.w.branched = True
        return folder

    def unpushed(self, branch): return self.w.local != "c0" and self.w.local != self.w.remote.get(branch)
    def holds(self, commit): return True
    def worktree_of(self, branch): return None
    def text_at(self, rev, path): return None
    def base_ahead(self, branch, base=None, *_): return 0
    def fork_point(self, base, head): return "fork"
    def sync_branch(self, folder, branch, fetch): return "current"
    def local_head(self, branch): return self.branch_head(branch, "local")
    def branch_head(self, branch, where):
        if where == "local" and self.w.branched and branch == self.w.branch:
            return self.w.local
        return self.w.remote.get(branch)
    def clean_merge(self, commit, first, second): return False

    def contains(self, ancestor, head, fetch):
        self.w.contains_calls.append((ancestor, head, fetch))
        return self.w.contained
    def commit(self, branch): return self.w.local
    def conflict(self, branch): return self.w.conflict
    def outgoing(self, folder, expected_remote_head): return [self.w.branch, "calc: add power"]

    def merge_base(self, folder, base=None, *_):
        if self.w.merge_conflict:
            self.w.conflict = True
            return "conflict"
        return "merged"

    def status_outside(self, folder, keep): return status_outside(folder, keep)
    def clean(self, folder, keep): return clean(folder, keep)

    def remove(self, branch, folder): self.w.cleanups += 1

    def take_in(self, folder, branch, last):
        remote = self.w.remote.get(branch)
        self.w.take_ins.append(last)
        if self.w.take_in_commit:
            self.w.local = self.w.take_in_commit
        self.w.conflict = self.w.conflict or self.w.take_in_answer == "conflict"      # the merge is left open in the folder
        return self.w.take_in_answer or ("missing" if remote is None else "current"), remote

    def push(self, folder, expected_remote_head):
        remote = self.w.remote.get(self.w.branch)
        if remote == self.w.local:
            return False
        if remote != expected_remote_head:
            raise RemoteMoved("moved")
        self.w.remote[self.w.branch] = self.w.local
        return True


class Agent:
    """Roles answer from a script, one verdict per run; a worker leaves a commit behind."""

    def __init__(self, world, script, running=0):
        self.w, self.script, self.running = world, {k: list(v) for k, v in script.items()}, running
        self.started, self.waiting, self.done = [], {}, {}
        self.effects = {}       # role -> what it leaves in its folder (a callable of the folder and the world)

    def start(self, spec, handle=None, env=None, isolate=False):
        role, model, folder, prompt, effort = spec.role, spec.model, spec.folder, spec.prompt, spec.effort
        if self.w.crash == "before_agent_start":
            raise Crash()
        self.started.append({"role": role, "model": model, "folder": folder, "prompt": prompt, "effort": effort,
                             "handle": handle, "spec": spec})
        verdict, data = self.script[role].pop(0)
        if role == "worker" and self.w.conflict and verdict == "done":      # the worker resolves the merge and commits it
            self.w.conflict = self.w.merge_conflict = False
        if role == "worker" and verdict in ("done", "ask_owner"):       # a worker that asks has worked: no progress is a question of one that did not
            self.w.commits += 1
            self.w.local = f"c{self.w.commits}"
        if role in self.effects:
            self.effects[role](folder, self.w)
        self.done[handle] = {"verdict": verdict, "data": data, "session": f"s-{handle}", "usage": USAGE}
        self.waiting[handle] = self.running
        if self.w.crash == "after_agent_start":
            raise Crash()
        return handle

    def poll(self, handle):
        if handle not in self.waiting:
            return UNKNOWN
        if self.waiting[handle] > 0:
            self.waiting[handle] -= 1
            return RUNNING
        return FINISHED

    def result(self, handle): return self.done[handle]

    def stop(self, handle, force=False):
        self.stopped = getattr(self, "stopped", []) + [(handle, force)]
        self.waiting[handle] = 0
        return "gone"


PICK = lambda role, loaded, now, **_: providers.Pick("claude:sonnet")
def no_skills_machine():
    """A machine file whose engine.toml turns the skill set off: these tests do not depend on what this machine has installed."""
    folder = Path(tempfile.mkdtemp(prefix="engine-test-"))
    (folder / "engine.toml").write_text('[skills]\nadapter = "none"\n')
    return folder / "machine.toml"


LOADED = settings.load(None, machine_file=no_skills_machine(), shipped=shipped.DIR)


def build(tmp_path, script=None, running=0, choose=PICK, workflow=None):
    world = World(tmp_path)
    agent = Agent(world, script or {}, running)
    engine = run.Engine(LOADED, REPOSITORY, Tracker(world), Host(world), Git(world), agent,
                        state=tmp_path / "state", choose=choose, workflow=workflow)
    return world, agent, engine


def shipped_task(loaded=None):
    """The flow of the shipped `task` scheme over the live settings of the fakes."""
    loaded = loaded or LOADED
    return SchemeFlow(loaded.scheme(REPOSITORY, "task"), settings.SettingsLive(loaded, REPOSITORY), False)


def journal(tmp_path):
    return Journal(REPOSITORY, NUMBER, tmp_path / "state")


def owner_yes(tmp_path, head):
    """The owner's yes to the merge of `head`: it counts for the change (`fork..head` in these fakes) and is bound to it."""
    change = f"fork..{head}"
    journal(tmp_path).append({"step": "owner yes on merge", "result": "yes", "head": head, "source": "owner", "payload": change, "per": {"change": change}})


def label(outcome):
    d = outcome.decision
    return (d.name if isinstance(d, Step) else getattr(d, "step", None) or d.reason, outcome.result)


SCRIPT = {"worker": [("done", {}), ("done", {})],
          "reviewer": [("no_go", {"findings": ["power(0, 0) is not defined"]}), ("go", {})]}


def drive(engine, count):
    return [engine_step(engine) for _ in range(count)]


def engine_step(engine):
    return run.step(engine, TASK)


def test_a_task_goes_from_take_to_done_through_a_no_go_review(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    seen = [label(o) for o in drive(engine, 17)]
    assert seen == [("take task", "ok"), ("branch", "ok"), ("close replaced PR", "none"),
                    ("worker", "started"), ("worker", "done"),
                    ("reviewer", "started"), ("reviewer", "no_go"),
                    ("worker", "started"), ("worker", "done"),
                    ("reviewer", "started"), ("reviewer", "go"), ("rules", "ok"), ("merge base", "ok"), ("push", "ok"),
                    ("checks", "passed"), ("open PR", "ok"), ("review status", "ok")]
    asked = engine_step(engine)
    assert asked.decision == Wait("owner yes on merge")
    assert world.created == 1 and world.opened[0] == "calc: add power"
    head = world.remote[world.branch]
    owner_yes(tmp_path, head)
    assert label(engine_step(engine)) == ("merge", "ok") and world.merged
    assert label(engine_step(engine)) == ("task status: done", "ok") and world.status == "done"
    assert label(engine_step(engine)) == ("close task", "ok") and world.closed and world.close_reasons == ["completed"]
    assert engine_step(engine).decision == End("done")
    assert [m["role"] for m in agent.started] == ["worker", "reviewer", "worker", "reviewer"]
    assert world.statuses == ["taken", "done"]
    assert engine_step(engine).decision == End("done") and world.cleanups == 1       # once, and no failure again
    assert [e["result"] for e in journal(tmp_path).read() if e.get("step") == "cleanup"] == ["ok"]
    assert any(e.get("started") == "cleanup" for e in journal(tmp_path).read())


def test_every_step_is_recorded_before_and_after_with_the_head(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 5)
    entries = journal(tmp_path).read()
    take = [e for e in entries if e.get("started") == "take task"]
    assert take and take[0]["source"] == "engine"
    names = [e.get("started") or e.get("step") for e in entries]
    assert entries[0]["workflow"] == "task"                       # a journal begins with the workflow that made it
    entries = [e for e in entries[1:] if "scheme" not in e]        # the pin of the scheme is no step
    assert names.index("take task") < names.index("branch") and entries[1] == take[0]       # the start comes first, after taking the branch
    assert entries[0]["run"] == "taken" and entries[0]["branch"] == world.branch and take[0]["branch"] == world.branch
    worker = [e for e in entries if e.get("step") == "worker"][0]
    assert worker["result"] == "done" and worker["head"] == "c0" and worker["data"]["commit"] == "c1"     # nothing is pushed by it
    assert world.remote.get(world.branch) is None
    assert worker["source"] == "role" and worker["session"] == "s-" + agent.started[0]["handle"]


def test_the_next_worker_is_told_what_the_reviewer_found(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 10)
    first, second = [m["prompt"] for m in agent.started if m["role"] == "worker"]
    assert "power(0, 0) is not defined" not in first and "power(0, 0) is not defined" in second
    assert "calc: add power" in first and "the body" in first
    assert "end with your result as one JSON object" in first and "done" in first and ".vataga" not in first.rsplit("\n", 3)[-1]
    assert agent.started[0]["model"] == "claude:sonnet" and agent.started[0]["effort"] == "medium"


def test_a_crash_after_open_pr_before_the_journal_write_opens_no_second_pr(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 15)
    world.crash = "open_pr"
    with pytest.raises(Crash):
        engine_step(engine)
    assert world.created == 1
    assert [e for e in journal(tmp_path).read() if e.get("step") == "open PR"] == []
    world.crash = None
    found = engine_step(engine)
    assert label(found) == ("open PR", "ok") and world.created == 1      # found in the facts and recorded
    assert label(engine_step(engine)) == ("review status", "ok")
    assert [e["result"] for e in journal(tmp_path).read() if e.get("step") == "open PR"] == ["ok"]
    assert engine_step(engine).decision == Wait("owner yes on merge") and world.created == 1


def test_a_crash_after_merge_is_checked_against_the_pr_not_merged_again(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    owner_yes(tmp_path, world.remote[world.branch])
    world.crash = "merge"
    with pytest.raises(Crash):
        engine_step(engine)
    world.crash = None
    assert label(engine_step(engine)) == ("merge", "ok")
    assert world.merges == 1


def test_a_running_agent_is_waited_for_and_not_started_twice(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, running=2)
    drive(engine, 3)
    assert label(engine_step(engine)) == ("worker", "started")
    assert engine_step(engine).decision == Wait("worker")
    assert engine_step(engine).decision == Wait("worker")
    assert label(engine_step(engine)) == ("worker", "done")
    assert len(agent.started) == 1


def test_an_agent_started_before_a_crash_is_read_by_its_handle_not_started_again(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 3)
    engine_step(engine)                             # the worker is started and its handle written
    fresh = run.Engine(LOADED, REPOSITORY, engine.tracker, engine.host, engine.git, agent, state=engine.state, choose=PICK)
    assert label(run.step(fresh, TASK)) == ("worker", "done")
    assert len(agent.started) == 1


def test_a_provider_that_must_wait_makes_the_step_a_wait_and_starts_nothing(tmp_path):
    wait = lambda role, loaded, now, **_: providers.Wait(None, ("claude:sonnet: closed",))
    world, agent, engine = build(tmp_path, SCRIPT, choose=wait)
    drive(engine, 3)
    before = len(journal(tmp_path).read())
    outcome = engine_step(engine)
    assert outcome.decision == Wait("worker") and "claude:sonnet: closed" in outcome.note
    assert agent.started == []
    assert [e for e in journal(tmp_path).read()[before:] if "waiting" not in e and "notice" not in e] == []


def test_waiting_journalled_once_per_note(tmp_path):
    notes = iter(["a: closed", "a: closed", "a: closed", "b: closed"])
    wait = lambda role, loaded, now, **_: providers.Wait(None, (next(notes),))
    world, agent, engine = build(tmp_path, SCRIPT, choose=wait)
    drive(engine, 3)
    for _ in range(4):
        engine_step(engine)
    waits = [e for e in journal(tmp_path).read() if "waiting" in e]
    assert [(e["waiting"], e["source"]) for e in waits] == [("worker", "engine")] * 2
    assert [e["reason"] for e in waits] == ["no model is open: a: closed", "no model is open: b: closed"]


def test_a_failed_agent_is_recorded_and_run_again(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("failed", {"reason": "agent exited with code 1"}), ("done", {})]})
    drive(engine, 4)
    assert label(engine_step(engine)) == ("worker", "failed")
    again = engine_step(engine)
    assert label(again) == ("worker", "started") and world.remote.get(world.branch) is None      # nothing of the failed run was pushed


def test_a_worker_that_fails_in_every_round_asks_the_owner_at_its_round_limit(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("failed", {"reason": "agent exited with code 1"})] * 3})
    drive(engine, 11)
    asked = engine_step(engine)
    assert asked.decision == Ask("worker: round limit", {"one more round": "", "stop": ""}) and world.remote.get(world.branch) is None


def test_a_remote_that_moves_between_the_read_and_the_push_is_push_moved_and_push_runs_again_not_a_crash(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("done", {})], "reviewer": [("go", {})]})
    drive(engine, 9)                                                  # reviewed and the target taken in; the push is next
    pushes = []
    def moves(folder, expected):
        pushes.append(expected)
        if len(pushes) == 1:
            raise RemoteMoved("moved")
        world.remote[world.branch] = world.local
    engine.git.push = moves
    done = engine_step(engine)
    assert label(done) == ("push", "moved") and "moved" in journal(tmp_path).read()[-1]["data"]["reason"]
    assert label(engine_step(engine)) == ("push", "ok") and len(pushes) == 2


def test_a_new_head_after_the_owner_yes_sends_the_task_back_to_the_review(tmp_path):
    world, agent, engine = build(tmp_path, {**SCRIPT, "reviewer": SCRIPT["reviewer"] + [("go", {})]})
    drive(engine, 18)
    head = world.remote[world.branch]
    owner_yes(tmp_path, head)
    world.remote[world.branch] = "newer"
    assert engine_step(engine).decision == Step("push") and world.merges == 0       # the change is another: the commit is taken in (`push`), then reviewed


def test_a_stale_head_at_merge_merges_nothing_and_records_no_merge(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    head = world.remote[world.branch]
    owner_yes(tmp_path, head)
    world.crash = "stale"
    outcome = engine_step(engine)
    entries = journal(tmp_path).read()
    assert outcome.decision == Step("merge") and outcome.result is None and "moved" in outcome.note
    assert world.merges == 0 and [e for e in entries if e.get("step") == "merge"] == []
    assert entries[-1]["aborted"] == "merge"


def test_a_question_is_recorded_once_for_the_inbox(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("failed", {"reason": "x"})] * 3})
    drive(engine, 13)
    engine_step(engine)
    engine_step(engine)
    asked = [e for e in journal(tmp_path).read() if "asked" in e]
    assert len(asked) == 1 and asked[0]["asked"] == "worker: round limit" and asked[0]["options"] == ["one more round", "stop"]


def test_one_lock_per_task(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    path = journal(tmp_path).path.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = path.open("w")
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        busy = engine_step(engine)
        assert busy.decision == Wait("busy") and journal(tmp_path).read() == []
    finally:
        fd.close()
    assert label(engine_step(engine)) == ("take task", "ok")


def test_a_step_kind_is_a_registry_entry(tmp_path, monkeypatch):
    calls = []
    kind = run.Kind(run=lambda ctx, step: (calls.append(step), run.Done("ok"))[1])
    monkeypatch.setitem(run.KINDS, "ping", kind)
    monkeypatch.setitem(run.ACTIONS, "ping", run.Action("ping", kind.run, results=frozenset({"ok"})))
    world, agent, engine = build(tmp_path, workflow=flow("take task", "ping"))
    assert [label(engine_step(engine)) for _ in range(2)] == [("take task", "ok"), ("ping", "ok")]
    assert calls == ["ping"] and engine_step(engine).decision == End("done")


def test_every_action_the_shipped_schemes_name_is_in_the_registry():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    named = {node.do or node.id for workflow in loaded.names("workflows") for node in loaded.scheme(None, workflow).nodes.values() if node.kind == "action"}
    assert named <= set(run.ACTIONS)
    assert {"set status", "branch", "merge base", "checks", "open PR", "merge", "close task", "cleanup"} <= set(run.ACTIONS)
    assert {run.ACTIONS[name].kind for name in run.ACTIONS} <= {"tracker", "git", "codehost", "command"}
    assert run.ACTIONS["post review"].approved_by == "owner yes on review" and run.ACTIONS["post review"].consumes == "draft"
    assert run.ACTIONS["merge"].needs_host == ("merge",)


def test_the_cli_refuses_a_reference_without_a_task(capsys, tmp_path):
    from vataga import cli
    assert cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "step", "demo"]) == 2
    assert "'demo' is not <repository>#<reference>" in capsys.readouterr().err


def test_a_finished_task_has_its_worktree_cleaned_up_once(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    owner_yes(tmp_path, world.remote[world.branch])
    drive(engine, 3)
    assert world.cleanups == 0
    ended = engine_step(engine)
    assert ended.decision == End("done") and world.cleanups == 1


def test_the_pr_body_carries_the_trackers_closing_reference(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    assert "Closes #7" in world.opened[1] and "https://t/7" in world.opened[1]


def test_the_closing_reason_is_a_setting(tmp_path, monkeypatch):
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n[repository_defaults]\nclose_reason = "not_planned"\n')
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    world, agent, engine = build(tmp_path, SCRIPT)
    engine.loaded = loaded
    drive(engine, 19)
    owner_yes(tmp_path, world.remote[world.branch])
    drive(engine, 3)
    assert world.close_reasons == ["not_planned"]


def test_a_closed_by_someone_midway_has_its_worktree_cleaned_up_too(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 3)
    world.closed = True
    assert engine_step(engine).decision == End("task closed") and world.cleanups == 1


def test_a_task_the_engine_never_touched_has_nothing_to_clean_up(tmp_path):
    world, agent, engine = build(tmp_path)
    world.closed = True
    assert engine_step(engine).decision == End("task closed") and world.cleanups == 0


def test_the_handle_is_journalled_before_the_agent_starts(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 4)
    handles = [e["handle"] for e in journal(tmp_path).read() if e.get("handle")]
    assert handles == [agent.started[0]["handle"]] and handles[0]


def test_a_crash_between_the_agent_start_and_the_journal_does_not_start_a_second_agent(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 3)
    world.crash = "after_agent_start"
    with pytest.raises(Crash):
        engine_step(engine)
    world.crash = None
    assert label(engine_step(engine)) == ("worker", "done") and len(agent.started) == 1


def test_a_crash_before_the_agent_knew_its_handle_starts_one_agent_under_a_new_handle(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 3)
    world.crash = "before_agent_start"
    with pytest.raises(Crash):
        engine_step(engine)
    world.crash = None
    assert label(engine_step(engine)) == ("worker", "started")
    assert len(agent.started) == 1 and label(engine_step(engine)) == ("worker", "done")
    assert len([e for e in journal(tmp_path).read() if e.get("handle")]) == 2


def test_a_base_conflict_is_resolved_by_the_worker_in_the_worktree_and_then_merge_base_goes_on(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {}), ("go", {})]})
    drive(engine, 8)
    world.merge_conflict = True        # the target is taken in after the review
    seen = [label(o) for o in drive(engine, 8)]
    assert seen == [("merge base", None), ("worker", "started"), ("worker", "done"),     # the merge the worker finished is no clean one: reviewed again
                    ("reviewer", "started"), ("reviewer", "go"), ("rules", "ok"), ("merge base", "ok"), ("push", "ok")]
    resolver = agent.started[2]
    assert resolver["role"] == "worker" and resolver["folder"] == str(tmp_path / "sp-7")
    assert "unfinished merge" in resolver["prompt"] and "conflict" in resolver["prompt"]
    assert "merge of the base" in resolver["prompt"] and "somebody else" not in resolver["prompt"]
    assert world.remote[world.branch] == "c2"                       # the resolution is pushed by the step `push`
    assert any(e.get("aborted") == "merge base" for e in journal(tmp_path).read())


def test_a_workflow_that_reviews_no_resolution_records_none_and_reviews_the_resolved_task_again(tmp_path):
    shipped_flow = shipped_task()       # a scheme pinned before resolutions, or a repository's own: no node lists `resolution`
    nodes = {key: replace(node, per=tuple(f for f in node.per if f != "resolution")) for key, node in shipped_flow.scheme.nodes.items()}
    without = SchemeFlow(replace(shipped_flow.scheme, nodes=nodes), shipped_flow.live, False)
    world, agent, engine = build(tmp_path, {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {}), ("go", {})]}, workflow=without)
    engine.git.fork_point = lambda base, head: "target" if head == "c2" else "fork"      # `c2`, the resolution, holds the target
    drive(engine, 8)
    world.merge_conflict = True
    seen = [label(o) for o in drive(engine, 8)]
    assert seen.index(("reviewer", "go")) < seen.index(("push", "ok"))
    assert not any("resolution" in (e.get("data") or {}) for e in journal(tmp_path).read())


RESOLVING = {"started": "worker", "merging": True, "commit": "c1"}


@pytest.mark.parametrize("after, open_still", [
    ([{"step": "rules", "result": "changed"}], False),        # what the worker fixes next is a new change
    ([{"step": "rules", "result": "ok"}, {"step": "conflict review", "result": "no_go"}], True),     # the fix of the resolution is a part of it
])
def test_a_resolution_is_closed_when_the_rules_check_sends_it_back(after, open_still):
    ctx = SimpleNamespace(entries=[RESOLVING, {"step": "worker", "result": "done"}, *after], flow=shipped_task())
    assert run.open_resolution(ctx) == (RESOLVING if open_still else None)


def test_an_ordinary_worker_is_not_told_about_a_merge(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 4)
    assert "unfinished merge" not in agent.started[0]["prompt"]


def test_a_conflict_the_worker_cannot_resolve_goes_to_the_owner_at_the_conflict_round_limit(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("done", {})] + [("failed", {"reason": "no"})] * 5, "reviewer": [("go", {})]})
    drive(engine, 8)
    world.merge_conflict = True
    assert label(engine_step(engine)) == ("merge base", None)
    for _ in range(5):
        assert label(engine_step(engine)) == ("worker", "started")
        assert label(engine_step(engine)) == ("worker", "failed")
    asked = engine_step(engine)
    assert asked.decision == Ask("base conflict: round limit", {"one more round": "", "stop": ""})        # the edges of the scheme route the answers
    assert len(agent.started) == 7                  # and no retry loop of the git step


def merging_without_the_owner(tmp_path, script=SCRIPT):
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\npath = "/x"\nmerge_without_owner = true\n')
    world, agent, engine = build(tmp_path, script)
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    return world, agent, engine


def test_merge_without_owner_passes_the_owner_step_by_itself_with_no_inbox_entry(tmp_path):
    world, agent, engine = merging_without_the_owner(tmp_path)
    drive(engine, 17)
    assert label(engine_step(engine)) == ("owner yes on merge", "yes")
    assert label(engine_step(engine)) == ("merge", "ok") and world.merged
    entries = journal(tmp_path).read()
    owner = [{k: v for k, v in e.items() if k != "at"} for e in entries if e.get("step") == "owner yes on merge"]
    assert owner == [{"step": "owner yes on merge", "result": "yes", "head": world.remote[world.branch], "source": "setting",
                      "commit": world.local, "per": {"change": f"fork..{world.remote[world.branch]}", "resolution": "", "remote_head": world.local}}]
    assert not any("asked" in e for e in entries)


def test_merge_without_owner_off_waits_for_the_owner(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    assert engine_step(engine).decision == Wait("owner yes on merge") and not world.merged


def test_merge_without_owner_does_not_skip_review_and_checks_on_a_new_head(tmp_path):
    world, agent, engine = merging_without_the_owner(tmp_path, {**SCRIPT, "reviewer": SCRIPT["reviewer"] + [("go", {})]})
    drive(engine, 17)
    assert label(engine_step(engine)) == ("owner yes on merge", "yes")
    world.remote[world.branch] = "newhead"          # somebody else's push after the setting's yes: taken in, then reviewed again
    world.take_in_answer, world.take_in_commit = "forward", "newhead"
    assert label(engine_step(engine)) == ("push", "ok")
    assert label(engine_step(engine)) == ("reviewer", "started") and not world.merged

# ---- checks by the repository's command

@pytest.fixture
def own_runs_only(tmp_path, monkeypatch):
    """The process scan finds the live processes of this test's command runs by their session (its leader is the recorded pid), not by
    their environ: what else runs on the host, and which environ can be read, is no part of the test. The scan itself is tested in
    test_agents.py."""
    def owned(token, since=None, name=processes.TOKEN_ENV):
        records = [json.loads(record.read_text()) for record in (tmp_path / "commands").glob("*/run.json")]
        leaders = {record["pid"] for record in records if record["run_token"] == token}
        found = processes.Owned()
        for pid in (int(entry) for entry in os.listdir("/proc") if entry.isdigit()):
            try:
                if os.getsid(pid) in leaders and processes.process_start(pid) is not None:
                    found.fds.append(os.pidfd_open(pid))
            except ProcessLookupError:
                pass                    # it ended since it was listed
        return found
    monkeypatch.setattr(processes, "owned", owned)


def command_engine(tmp_path, command, checks_from="command", script=None):
    from vataga.engine.adapters.command_check import CommandCheck
    (tmp_path / "engine.toml").write_text(
        f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nchecks_from = "{checks_from}"\ncheck = {json.dumps(command)}\n')
    world, agent, engine = build(tmp_path, script or SCRIPT)
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    engine.command = CommandCheck(state=tmp_path / "commands")
    world.checks_result = "none"
    return world, agent, engine


def to_checks(engine):
    seen = [label(engine_step(engine)) for _ in range(14)]
    assert seen[-4:] == [("reviewer", "go"), ("rules", "ok"), ("merge base", "ok"), ("push", "ok")]


def finish(engine, limit=200):
    """Steps until the command run has ended (it is a separate process)."""
    import time
    for _ in range(limit):
        outcome = engine_step(engine)
        if outcome.result in ("passed", "failed"):
            return outcome
        time.sleep(0.05)
    raise AssertionError("the command did not end")


def test_a_passing_command_makes_checks_passed_on_the_head(tmp_path):
    world, agent, engine = command_engine(tmp_path, "echo all good")
    to_checks(engine)
    outcome = finish(engine)
    entry = [e for e in journal(tmp_path).read() if e.get("step") == "checks"][-1]
    assert (outcome.result, entry["result"], entry["head"]) == ("passed", "passed", world.remote[world.branch])
    assert "all good" in entry["data"]["tail"] and entry["data"]["exit"] == 0
    assert label(engine_step(engine)) == ("open PR", "ok")


def test_a_failing_command_sends_the_worker_the_tail_of_its_output(tmp_path):
    script = {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {}), ("go", {})]}
    world, agent, engine = command_engine(tmp_path, "seq 1 2000; echo 'FAILED test_x' >&2; exit 3", script=script)
    for _ in range(7):
        engine_step(engine)
    outcome = finish(engine)
    assert outcome.result == "failed"
    entry = [e for e in journal(tmp_path).read() if e.get("step") == "checks"][-1]
    assert entry["data"]["exit"] == 3 and "FAILED test_x" in entry["data"]["tail"] and entry["data"]["head"].startswith("1\n2")
    assert label(engine_step(engine)) == ("worker", "started")
    assert "FAILED test_x" in agent.started[-1]["prompt"]


def test_a_new_head_runs_the_command_again(tmp_path):
    script = {"worker": [("done", {})] * 2, "reviewer": [("go", {})] * 3}
    world, agent, engine = command_engine(tmp_path, "echo run >> $PWD/../runs.txt", script=script)
    for _ in range(7):
        engine_step(engine)
    assert finish(engine).result == "passed"
    world.remote[world.branch] = "c9"       # someone pushed: a new head, reviewed again, then checked again
    assert finish(engine).result == "passed"
    assert (tmp_path / "runs.txt").read_text().count("run") == 2


def test_a_command_still_running_is_not_started_twice_and_a_new_engine_reads_a_finished_one(tmp_path):
    world, agent, engine = command_engine(tmp_path, "sleep 1; echo x >> $PWD/../runs.txt")
    to_checks(engine)
    assert label(engine_step(engine)) == ("checks", "started")
    assert engine_step(engine).decision == Wait("checks")       # running: waits
    assert finish(engine).result == "passed"                     # a second engine object, same state
    assert (tmp_path / "runs.txt").read_text().count("x") == 1


def test_checks_from_codehost_never_runs_the_command(tmp_path):
    world, agent, engine = command_engine(tmp_path, "touch $PWD/ran", checks_from="codehost")
    world.checks_result = "passed"
    to_checks(engine)
    assert label(engine_step(engine)) == ("checks", "passed") and not (tmp_path / "sp-7" / "ran").exists()


def test_failed_checks_of_the_code_host_tell_the_worker_what_failed(tmp_path):
    script = {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {}), ("go", {})]}
    world, agent, engine = command_engine(tmp_path, "true", checks_from="codehost", script=script)
    engine.host.failed_checks = lambda head: [{"name": "tests", "url": "https://ci/1", "says": [f"FAILED test_x at {head}"]}]
    world.checks_result = "failed"
    for _ in range(7):
        engine_step(engine)
    assert finish(engine).result == "failed"
    assert label(engine_step(engine)) == ("worker", "started")
    assert f"FAILED test_x at {world.remote[world.branch]}" in agent.started[-1]["prompt"] and "https://ci/1" in agent.started[-1]["prompt"]


def test_failed_checks_nobody_can_name_are_still_told_to_the_worker(tmp_path):
    script = {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {}), ("go", {})]}
    world, agent, engine = command_engine(tmp_path, "true", checks_from="codehost", script=script)
    def unreadable(head):
        raise OSError("GET /check-runs: HTTP 502")
    engine.host.failed_checks = unreadable
    world.checks_result = "failed"
    for _ in range(7):
        engine_step(engine)
    assert finish(engine).result == "failed"
    assert label(engine_step(engine)) == ("worker", "started")
    assert "- checks: failed" in agent.started[-1]["prompt"] and "HTTP 502" in agent.started[-1]["prompt"]


def test_both_fails_on_the_code_hosts_failure_and_runs_the_command_otherwise(tmp_path):
    world, agent, engine = command_engine(tmp_path, "touch $PWD/ran", checks_from="both")
    world.checks_result = "failed"
    to_checks(engine)
    assert label(engine_step(engine)) == ("checks", "failed") and not (tmp_path / "sp-7" / "ran").exists()


def test_checks_from_command_with_no_command_records_none(tmp_path):
    world, agent, engine = command_engine(tmp_path, "true")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nchecks_from = "command"\n')
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    to_checks(engine)
    outcome = engine_step(engine)
    assert outcome.result == "none"


def test_a_workflow_reads_its_own_checks_from(tmp_path):
    world, agent, engine = command_engine(tmp_path, "true")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}.workflows.task]\nchecks_from = "command"\n')
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    assert run.checks_from(engine.loaded, REPOSITORY, "task") == "command"
    assert run.checks_from(engine.loaded, REPOSITORY, "pr review") == "codehost"


# ---- the PR body carries the summary, the checks and the review

BODY_SCRIPT = {"worker": [("done", {"summary": "added power()"})],
               "reviewer": [("go", {"findings": [{"severity": "nit", "category": "style", "file": "calc.py", "line": 3,
                                                  "quote": "q", "summary": "rename x", "rule_ref": None,
                                                  "counterexample": None, "failure_scenario": None}]})]}


def test_the_open_pr_body_is_the_template_filled_from_the_journal(tmp_path):
    world, agent, engine = build(tmp_path, BODY_SCRIPT)
    drive(engine, 13)
    assert world.opened[1] == ("added power()\n\n## Checks\npassed\n\n## Review\ngo\n- nit: rename x (calc.py:3)\n\n"
                               "Task: https://t/7\nCloses #7\n")


def test_a_field_with_nothing_to_say_reads_none_and_leaves_no_placeholder():
    from vataga.engine import pr_body
    task = Task(7, "t", "open", "queue", "https://t/7", "")
    body = pr_body.render(LOADED.value("repository_defaults.pr_body"), [], "h", task, "", 20, "/w", "/h", run.flow_of_settings(LOADED, "task"))
    assert body == "none\n\n## Checks\nnone\n\n## Review\nnone\n\nTask: https://t/7\n"
    assert "{" not in body


def test_the_checks_field_carries_the_command_and_only_the_last_lines_of_its_tail():
    from vataga.engine import pr_body
    entries = [{"step": "checks", "result": "failed", "head": "h",
                "data": {"command": "pytest", "exit": 1, "tail": "\n".join(f"line {i}" for i in range(10))}}]
    text = pr_body.checks_of(run.flow_of_settings(LOADED, "task"), entries, "h", 3)
    assert text == "`pytest`: failed (exit 1)\n```\nline 7\nline 8\nline 9\n```"


def test_a_new_head_writes_the_body_once_and_the_same_text_is_not_written_again(tmp_path):
    world, agent, engine = build(tmp_path, {**BODY_SCRIPT, "reviewer": BODY_SCRIPT["reviewer"] * 2})
    drive(engine, 11)
    engine_step(engine)
    assert world.edits == []                                        # the body the PR was opened with is not written again
    world.local = "c9"                                              # a new head: its checks and review are not in yet
    engine_step(engine)
    assert len(world.edits) == 1 and world.edits[0][0] == 12
    assert "## Checks\nnone" in world.edits[0][1] and "## Review\nnone" in world.edits[0][1]
    engine_step(engine)                                             # the same head: the same text
    assert len(world.edits) == 1


def test_a_forbidden_word_in_the_body_refuses_the_write(tmp_path):
    from vataga.engine import guard
    world, agent, engine = build(tmp_path, {"worker": [("done", {"summary": "see secretword"})], "reviewer": [("go", {})]})
    guard.protect(engine, lambda: ["secretword"])
    drive(engine, 13)
    entries = journal(tmp_path).read()
    assert world.opened is None and any(e.get("aborted") == "open PR" for e in entries)


def _body_of(entries):
    from vataga.engine import pr_body
    task = Task(7, "t", "open", "queue", "https://t/7", "")
    return pr_body.render("{summary}|{checks}|{review}", entries, "h", task, "", 20, "/home/u/projects/x-wt/sp-1", "/home/u", run.flow_of_settings(LOADED, "task"))


def test_a_checks_tail_has_the_worktree_path_made_relative():
    tail = "/home/u/projects/x-wt/sp-1/tests/test_a.py::test_b FAILED"
    body = _body_of([{"step": "checks", "result": "failed", "head": "h", "data": {"command": "pytest", "exit": 1, "tail": tail}}])
    assert "./tests/test_a.py::test_b FAILED" in body and "/home/" not in body


def test_a_path_under_home_outside_the_worktree_becomes_tilde():
    tail = "/home/u/projects/other/f.py:3 error; /home/u/projects/x-wt/sp-10/f.py"
    body = _body_of([{"step": "checks", "result": "failed", "head": "h", "data": {"tail": tail}}])
    assert "~/projects/other/f.py:3" in body and "/home/u/projects/x-wt/sp-10" not in body.replace("~/projects/x-wt/sp-10", "")


def test_a_summary_and_a_finding_with_the_worktree_path_get_a_dot():
    entries = [{"step": "worker", "data": {"summary": "edited /home/u/projects/x-wt/sp-1/a.py"}},
               {"step": "reviewer", "head": "h", "result": "go",
                "data": {"findings": [{"severity": "nit", "summary": "see /home/u/projects/x-wt/sp-1/b.py"}]}}]
    body = _body_of(entries)
    assert "edited ./a.py" in body and "see ./b.py" in body and "/home/" not in body


def test_text_without_paths_is_unchanged():
    from vataga.engine import pr_body
    assert pr_body.local_paths_out("added power() in calc.py", "/w", "/home/u") == "added power() in calc.py"


# ---- push is a step of its own (C7)

def flow(*names, per=None, on=None, again_on="", **more):
    """The linear scheme of `names` (tests/engine/schemes.py) as a flow over the live settings of the fakes."""
    return SchemeFlow(schemes.linear("w", names, on=on, per=per, again_when=again_on, **more), settings.SettingsLive(LOADED, REPOSITORY), False)


def with_node(flow, node):
    """`flow` with `node` in place of its node of that id (or beside them): a scheme's nodes are read-only, since a load shares its
    schemes with every other load of the same settings, so a test that needs another node builds its own scheme."""
    return SchemeFlow(replace(flow.scheme, nodes={**flow.scheme.nodes, node.id: node}), flow.live, flow.pinned)


PUSHING = ("take task", "branch", "worker", "push")


def until_worker_done(engine, count=4):
    return [label(engine_step(engine)) for _ in range(count)]


def test_the_worker_records_its_commit_and_pushes_nothing_and_the_step_push_publishes_it(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING, per={"commit": ("push",)}))
    assert until_worker_done(engine) == [("take task", "ok"), ("branch", "ok"), ("worker", "started"), ("worker", "done")]
    worker = [e for e in journal(tmp_path).read() if e.get("step") == "worker"][0]
    assert worker["data"] == {"commit": "c1", "remote": None, "folder": str(tmp_path / "sp-7")}
    assert world.remote.get(world.branch) is None
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "c1"
    pushed = [e for e in journal(tmp_path).read() if e.get("step") == "push"][0]
    assert pushed["head"] == "c1" and pushed["data"] == {"commit": "c1"} and pushed["per"] == {"commit": "c1"}
    assert engine_step(engine).decision == End("done")


def test_a_new_local_commit_after_push_ok_makes_push_run_again(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING, "task status: done", per={"commit": ("push",)}))
    drive(engine, 5)
    world.local = "c5"                          # a commit made by hand in the worktree
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "c5"
    assert label(engine_step(engine)) == ("task status: done", "ok")


def test_a_remote_that_moved_since_the_step_began_is_push_moved(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING, on={"push: moved": "worker"}))
    drive(engine, 4)
    world.remote[world.branch] = "someone-else"
    assert label(engine_step(engine)) == ("push", "moved")
    assert world.remote[world.branch] == "someone-else"
    assert engine_step(engine).decision == Step("worker")


def test_a_push_goes_over_the_remote_head_the_first_changing_step_saw(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow("take task", "branch", "merge base", "worker", "push"))
    world.remote[world.branch] = "r0"
    drive(engine, 5)
    pushes = [e for e in journal(tmp_path).read() if e.get("step") == "merge base"]
    assert pushes[0]["data"]["remote"] == "r0"
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "c1"


def test_merge_base_with_the_base_ahead_merges_and_the_following_push_publishes_it(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow("take task", "branch", "merge base", "worker", "push",
                                                                 "task status: done", per={"commit": ("push",)}))
    drive(engine, 6)
    assert world.remote[world.branch] == "c1"
    world.base_ahead = 1
    engine.git.base_ahead = lambda branch, base=None, *_: world.base_ahead

    def merge_base(folder, base=None, *_):
        world.base_ahead, world.local = 0, "merged"
        return "merged"
    engine.git.merge_base = merge_base
    assert label(engine_step(engine)) == ("merge base", "ok") and world.remote[world.branch] == "c1"     # not pushed by it
    merged = [e for e in journal(tmp_path).read() if e.get("step") == "merge base"][-1]
    assert merged["data"]["commit"] == "merged" and merged["data"]["remote"] == "c1"
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "merged"


def test_a_role_started_by_the_old_code_and_finished_after_the_upgrade_is_pushed_once_by_the_step(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING))
    drive(engine, 3)                            # the worker is started
    entries = journal(tmp_path).read()
    assert "remote" in entries[-1] and world.remote.get(world.branch) is None
    assert label(engine_step(engine)) == ("worker", "done") and world.remote.get(world.branch) is None
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "c1"
    assert engine_step(engine).decision == End("done")


def test_an_old_journal_whose_role_result_was_already_pushed_records_ok_with_no_call(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING))
    world.local = world.remote[world.branch] = "c1"
    pushes = []
    engine.git.push = lambda folder, expected: pushes.append(expected)
    for entry in [{"step": "take task", "result": "ok", "head": None, "source": "engine"},
                  {"step": "branch", "result": "ok", "head": None, "source": "engine"},
                  {"step": "worker", "result": "done", "head": "c1", "source": "role"}]:
        journal(tmp_path).append(entry)
    assert label(engine_step(engine)) == ("push", "ok") and pushes == []


def test_an_old_journal_whose_folder_is_ahead_pushes_over_the_remote_head_read_now_never_forced(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING))
    world.remote[world.branch], world.local = "r1", "c9"
    pushes = []
    engine.git.push = lambda folder, expected: pushes.append(expected)
    for entry in [{"step": "take task", "result": "ok", "head": None, "source": "engine"},
                  {"step": "branch", "result": "ok", "head": None, "source": "engine"},
                  {"step": "worker", "result": "done", "head": "r1", "source": "role"}]:
        journal(tmp_path).append(entry)
    assert label(engine_step(engine)) == ("push", "ok") and pushes == ["r1"]


APPROVED = ("take task", "branch", "worker", "owner yes on push", "push")


def answer(tmp_path, **more):
    journal(tmp_path).append({"step": "owner yes on push", "result": "yes", "head": None, "source": "owner", "payload": more.get("commit"), **more})


def test_a_push_waits_for_the_ask_that_approves_it_and_goes_on_the_commit_it_approved(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*APPROVED))
    drive(engine, 4)
    asked = engine_step(engine)
    assert asked.decision == Wait("owner yes on push")
    question = [e for e in journal(tmp_path).read() if "asked" in e][0]
    assert question["commit"] == "c1" and question["head"] == "c1"
    answer(tmp_path, commit="c1")
    assert label(engine_step(engine)) == ("push", "ok") and world.remote[world.branch] == "c1"


def test_the_folder_moved_after_the_approval_is_push_changed_and_nothing_is_pushed(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*APPROVED, on={"push: changed": "worker"}))
    drive(engine, 5)
    answer(tmp_path, commit="c1")
    world.local = "c2"
    assert label(engine_step(engine)) == ("push", "changed")
    assert world.remote.get(world.branch) is None
    assert engine_step(engine).decision == Step("worker")


def test_without_the_ask_in_the_workflow_the_push_goes_with_no_question(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING))
    drive(engine, 5)
    assert world.remote[world.branch] == "c1" and not any("asked" in e for e in journal(tmp_path).read())


def test_an_earlier_yes_on_another_ask_does_not_approve_the_push(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow("take task", "branch", "worker", "owner yes on reply", "owner yes on push", "push"))
    drive(engine, 4)
    journal(tmp_path).append({"step": "owner yes on reply", "result": "yes", "head": None, "source": "owner", "commit": "c1"})
    assert engine_step(engine).decision == Wait("owner yes on push")
    assert world.remote.get(world.branch) is None


def test_a_workflow_with_no_start_condition_met_makes_no_entry(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, workflow=flow(*PUSHING, starts_when="conflict"))
    assert engine_step(engine).decision == End("nothing to do") and journal(tmp_path).read() == [] and world.cleanups == 0


def test_a_round_ends_with_what_it_worked_on_and_starts_again_when_that_changed(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("done", {}), ("done", {})]},
                                 workflow=flow(*PUSHING, per={"head": ("push",)}, again_on="head"))
    drive(engine, 5)
    assert engine_step(engine).decision == End("done") and world.cleanups == 1
    ended = [e for e in journal(tmp_path).read() if "ended" in e]
    assert [(e["ended"], e["again"]) for e in ended] == [("done", "c1")]
    assert engine_step(engine).decision == End("done") and world.cleanups == 1       # nothing changed: no second round
    world.local = "c9"                                                            # a new head: a new round
    assert engine_step(engine).decision == Step("take task")


# ---- the code host merge: an up-to-date head, and a target that is checked after the host's merge (C4)

def at_merge(tmp_path, toml="", script=SCRIPT):
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n' + toml)
    world, agent, engine = build(tmp_path, script)
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    drive(engine, 19)
    owner_yes(tmp_path, world.remote[world.branch])
    return world, agent, engine


def test_a_merge_with_a_target_the_head_lacks_is_behind_and_the_host_is_not_asked_to_merge(tmp_path):
    world, agent, engine = at_merge(tmp_path, script={"worker": [("done", {})] * 3, "reviewer": [("go", {})] * 3})
    world.contained = False
    assert label(engine_step(engine)) == ("merge", "behind")
    assert world.merges == 0 and world.contains_calls == [("m0", world.remote[world.branch], True)]
    assert label(engine_step(engine)) == ("merge base", "ok")       # the shipped route: the target is taken in again, then the checks run again
    assert label(engine_step(engine)) == ("push", "ok") and world.merges == 0


def test_require_up_to_date_false_merges_a_head_that_lacks_the_target(tmp_path):
    world, agent, engine = at_merge(tmp_path, f"[repositories.{REPOSITORY}]\nrequire_up_to_date = false\n")
    world.contained = False
    assert label(engine_step(engine)) == ("merge", "ok") and world.merges == 1


@pytest.mark.parametrize("method,commits,parents", [("merge", 1, ["m0"]), ("squash", 1, ["m0"]), ("rebase", 2, ["c1", "m0"])])
def test_a_host_merge_with_an_unmoved_target_is_ok_for_each_merge_method(tmp_path, method, commits, parents):
    world, agent, engine = at_merge(tmp_path, f'[repositories.{REPOSITORY}]\nmerge_method = "{method}"\n')
    world.commits_in_pr, world.parents = commits, parents
    assert label(engine_step(engine)) == ("merge", "ok")
    assert world.parent_calls == [("mc", commits)]


def test_a_host_merge_is_verified_through_the_hosts_history_when_nothing_is_fetched(tmp_path):
    world, agent, engine = at_merge(tmp_path, f"[repositories.{REPOSITORY}.workflows.task]\nfetch = false\n")
    assert label(engine_step(engine)) == ("merge", "ok")
    assert world.parent_calls == [("mc", 1)] and world.contains_calls[0][2] is False


@pytest.mark.parametrize("parents", [["other"], ["gone"]])       # the target moved during the merge / was rewound
def test_a_target_that_moved_during_a_host_merge_is_unchecked_and_the_statuses_wait(tmp_path, parents):
    world, agent, engine = at_merge(tmp_path)
    world.parents = parents
    assert label(engine_step(engine)) == ("merge", "unchecked")
    entry = [e for e in journal(tmp_path).read() if e.get("step") == "merge"][-1]
    assert entry["data"]["old"] == "m0" and entry["data"]["merged"] == "mc"
    asked = engine_step(engine)
    assert isinstance(asked.decision, Ask) and asked.decision.step == "merge: unchecked"
    assert world.statuses == ["taken"] and not world.closed


def test_a_crash_after_the_host_merge_is_checked_against_the_target_read_before_it(tmp_path):
    world, agent, engine = at_merge(tmp_path)
    world.crash, world.parents = "merge", ["other"]
    with pytest.raises(Crash):
        engine_step(engine)
    world.crash = None
    assert label(engine_step(engine)) == ("merge", "unchecked") and world.merges == 1


def test_role_entry_records_usage_and_model(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 6)
    worker = [e for e in journal(tmp_path).read() if e.get("step") == "worker"][0]
    assert worker["usage"] == USAGE and worker["model"] == agent.started[0]["model"]
    assert all("usage" not in e for e in journal(tmp_path).read() if e.get("step") != "worker" and e.get("source") != "role")


# ---- stopping: what the journal records (the processes' side is tests/engine/test_agents.py, the daemon's in test_daemon.py)

def test_started_records_runs(tmp_path):
    world, agent, engine = command_engine(tmp_path, "sleep 5")
    to_checks(engine)
    engine_step(engine)
    started = [e for e in journal(tmp_path).read() if "started" in e and e.get("handle")]       # the ones that launch a process
    assert [(e["started"], e["runs"]) for e in started][-3:] == [("worker", "agent"), ("reviewer", "agent"), ("checks", "command")]
    engine.command.stop(started[-1]["handle"], force=True)


def test_old_started_without_runs():
    assert run.runs_of([{"started": "worker", "handle": "h"}], "worker", "h") == "agent"
    assert run.runs_of([{"started": "checks", "handle": "c"}], "checks", "c") == "command"
    assert run.runs_of([{"started": "checks", "handle": "c", "runs": "agent"}], "checks", "c") == "agent"


def test_no_step_while_stopping(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, running=5)
    drive(engine, 4)
    journal(tmp_path).append({"stopping": [{"step": "worker", "handle": journal(tmp_path).read()[-1]["handle"]}], "source": "owner"})
    assert engine_step(engine).decision == Wait("stopping")
    assert len(agent.started) == 1


def test_result_while_stopping_not_recorded(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 4)                                         # the worker is started; it has finished, but the owner pressed Stop
    handle = [e for e in journal(tmp_path).read() if "started" in e][-1]["handle"]
    journal(tmp_path).append({"stopping": [{"step": "worker", "handle": handle}], "source": "owner"})
    assert engine_step(engine).decision == Wait("stopping")
    assert not [e for e in journal(tmp_path).read() if e.get("step") == "worker"]       # no result for it


def test_stop_entry_ends_the_round_and_aborts_its_steps(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, running=5)
    drive(engine, 5)
    handle = [e for e in journal(tmp_path).read() if "started" in e][-1]["handle"]
    journal(tmp_path).append({"stopping": [{"step": "worker", "handle": handle}], "source": "owner"})
    assert ("worker", "") in run.unfinished(journal(tmp_path).read())
    journal(tmp_path).append({"action": "stop", "aborted": ["worker"], "reason": "stopped by the owner", "source": "owner"})
    assert run.unfinished(journal(tmp_path).read()) == {}
    assert run.stopping_of(journal(tmp_path).read()) is None
    assert isinstance(engine_step(engine).decision, End) or label(engine_step(engine))[0] in ("stop", "cleanup", "stopped by the owner")


def test_stop_handles_picks_the_stopper_by_the_handle(tmp_path):
    world, agent, engine = command_engine(tmp_path, "sleep 5")
    seen = []
    engine.agent.stop = lambda handle, force=False: seen.append(("agent", handle)) or "gone"
    engine.command = SimpleNamespace(stop=lambda handle, force=False: seen.append(("command", handle)) or "signalled")
    entries = [{"started": "worker", "handle": "a", "runs": "agent"}, {"started": "checks", "handle": "c", "runs": "command"}]
    stopping = {"stopping": [{"step": "worker", "handle": "a"}, {"step": "checks", "handle": "c"}]}
    assert run.stop_handles(engine, entries, stopping, False) == ["gone", "signalled"] and seen == [("agent", "a"), ("command", "c")]


def test_no_cleanup_while_alive(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, running=50)
    drive(engine, 5)
    handle = [e for e in journal(tmp_path).read() if e.get("handle")][-1]["handle"]
    journal(tmp_path).append({"stopping": [{"step": "worker", "handle": handle}], "source": "owner"})
    drive(engine, 3)
    assert world.cleanups == 0                                     # the process may still run: its worktree stays
    journal(tmp_path).append({"action": "stop", "aborted": ["worker"], "reason": "stopped by the owner", "source": "owner"})
    drive(engine, 4)
    assert world.cleanups == 1


def stop_command(engine, handle, force=False):
    entries = journal_entries = Journal(REPOSITORY, NUMBER, engine.state).read()
    stopping = {"stopping": [{"step": "checks", "handle": handle}]}
    return run.stop_handles(engine, entries, stopping, force), stopping


def test_stop_during_command_checks(tmp_path, own_runs_only):
    world, agent, engine = command_engine(tmp_path, "trap '' TERM; sleep 30 & wait")
    to_checks(engine)
    assert label(engine_step(engine)) == ("checks", "started")
    handle = [e for e in journal(tmp_path).read() if e.get("handle")][-1]["handle"]
    import time
    time.sleep(0.4)
    found, stopping = stop_command(engine, handle)
    assert found == ["signalled"]
    journal(tmp_path).append({**stopping, "source": "owner"})
    assert engine_step(engine).decision == Wait("stopping")
    assert not [e for e in journal(tmp_path).read() if e.get("step") == "checks"]      # no result of the killed run
    found, _ = stop_command(engine, handle, force=True)
    assert found == ["signalled"]
    for _ in range(100):
        if stop_command(engine, handle)[0] == ["gone"]:
            break
        time.sleep(0.05)
    assert stop_command(engine, handle)[0] == ["gone"]
    journal(tmp_path).append({"action": "stop", "aborted": ["checks"], "reason": "stopped by the owner", "source": "owner"})
    assert not [e for e in journal(tmp_path).read() if e.get("step") == "checks"]


def test_stop_during_both_mode_command(tmp_path, own_runs_only):
    world, agent, engine = command_engine(tmp_path, "trap '' TERM; sleep 30 & wait", checks_from="both")
    world.checks_result = "passed"                                 # the host passed: the command runs
    to_checks(engine)
    assert label(engine_step(engine)) == ("checks", "started")
    started = [e for e in journal(tmp_path).read() if e.get("handle")][-1]
    assert started["runs"] == "command"
    import time
    time.sleep(0.4)
    found, stopping = stop_command(engine, started["handle"])
    assert found == ["signalled"]
    journal(tmp_path).append({**stopping, "source": "owner"})
    assert engine_step(engine).decision == Wait("stopping")
    for _ in range(100):
        if stop_command(engine, started["handle"], force=True)[0] == ["gone"]:
            break
        time.sleep(0.05)
    assert stop_command(engine, started["handle"])[0] == ["gone"]


# ---- the step `setup`: a command run in the new worktree before every role

def setup_engine(tmp_path, command, script=None, extra=""):
    from vataga.engine.adapters.command_check import CommandCheck
    setting = f"setup = {json.dumps(command)}\n" if command is not None else ""
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\n{setting}{extra}')
    world, agent, engine = build(tmp_path, script or SCRIPT)
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    engine.command = CommandCheck(state=tmp_path / "commands")
    return world, agent, engine


def sha(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def until_setup_done(engine, limit=200):
    import time
    for _ in range(limit):
        outcome = engine_step(engine)
        if outcome.result in ("ok", "failed") and outcome.decision == Step("setup"):
            return outcome
        time.sleep(0.05)
    raise AssertionError("setup did not end")


def setup_entries(tmp_path):
    return [e for e in journal(tmp_path).read() if e.get("step") == "setup"]


def test_setup_skipped_when_empty(tmp_path):
    world, agent, engine = setup_engine(tmp_path, None)
    assert [label(o) for o in drive(engine, 5)][:4] == [("take task", "ok"), ("branch", "ok"), ("close replaced PR", "none"), ("worker", "started")]
    assert not [e for e in journal(tmp_path).read() if "setup" in (e.get("step"), e.get("started"))]


def test_setup_marker(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    assert [label(o) for o in drive(engine, 3)] == [("take task", "ok"), ("branch", "ok"), ("setup", "started")]
    assert agent.started == []
    assert until_setup_done(engine).result == "ok"
    entry = setup_entries(tmp_path)[-1]
    assert entry["result"] == "ok" and "setup" not in entry.get("per", {})        # the marker file holds the value, the scheme's node has no `per`
    assert adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").read_text() == sha("echo prepared")
    assert label(engine_step(engine)) == ("close replaced PR", "none")
    assert label(engine_step(engine)) == ("worker", "started")


def test_setup_marker_in_state(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    drive(engine, 3)
    until_setup_done(engine)
    marker = adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7")
    assert marker.read_text() == sha("echo prepared") and not (tmp_path / "sp-7" / ".vataga").exists()


def test_setup_replay_through_decide(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    drive(engine, 3)
    until_setup_done(engine)
    assert label(engine_step(engine)) == ("close replaced PR", "none")
    assert label(engine_step(engine)) == ("worker", "started")
    assert label(engine_step(engine)) == ("worker", "done")
    adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").unlink()                  # the worktree was recreated
    assert label(engine_step(engine)) == ("setup", "started")
    assert until_setup_done(engine).result == "ok"
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nsetup = "echo other"\n')
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)      # the command changed
    assert label(engine_step(engine)) == ("setup", "started")


def test_answer_not_stale_on_setup_only(tmp_path):
    from vataga.engine import inbox
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    drive(engine, 3)
    until_setup_done(engine)
    asked = {"asked": "worker", "options": {}, "head": world.local, "commit": world.local, "per": {"setup": sha("echo prepared")}, "source": "role"}
    journal(tmp_path).append(asked)
    adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").unlink()                   # setup is stale now, nothing else changed
    ref = TASK
    assert inbox.stale_fact(engine, ref, asked, journal(tmp_path).read()) is None
    world.local = "c-other"
    assert inbox.stale_fact(engine, ref, asked, journal(tmp_path).read()) == "head"


def test_setup_before_conflict_route(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "echo prepared", script={"worker": [("done", {})] * 3, "reviewer": [("go", {})] * 3})
    drive(engine, 3)
    until_setup_done(engine)
    adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").unlink()
    world.conflict = True                                                   # a base conflict is active and the marker is missing
    assert label(engine_step(engine)) == ("setup", "started")
    assert until_setup_done(engine).result == "ok"
    assert label(engine_step(engine)) == ("worker", "started")              # the worker the conflict routes to


def test_setup_in_linked_worktree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"],
                 ["worktree", "add", "-q", str(tmp_path / "sp-7"), "-b", "feat"]):
        subprocess.run(["git", "-C", str(main), *args], check=True)
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    drive(engine, 3)
    assert until_setup_done(engine).result == "ok"
    assert adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").exists()
    assert subprocess.run(["git", "-C", str(tmp_path / "sp-7"), "status", "--porcelain"], capture_output=True, text=True, check=True).stdout.strip() == ""


def test_setup_survives_daemon_restart(tmp_path):
    from vataga.engine.adapters.command_check import CommandCheck
    world, agent, engine = setup_engine(tmp_path, "sleep 1; echo x >> $PWD/../runs.txt")
    drive(engine, 4)
    assert engine_step(engine).decision == Wait("setup")                    # running
    engine.command = CommandCheck(state=tmp_path / "commands")              # a new daemon: nothing in memory
    assert engine_step(engine).decision == Wait("setup")                    # recovered by its handle, not started again
    assert until_setup_done(engine).result == "ok"
    assert (tmp_path / "runs.txt").read_text().count("x") == 1


def test_setup_in_epic_workflows():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    for name in ("task local", "epic", "epic local"):
        assert loaded.scheme(None, name).nodes["setup"].do == "setup", name
    assert run.ACTIONS["setup"].kind == "command"


def launched(tmp_path, engine, **info):
    """A command run as the engine left it after a crash: its `started` entry journalled and its folder recorded, as `info` says."""
    handle = "crashed"
    journal(tmp_path).append({"step": "take task", "result": "ok", "head": None, "source": "engine"})
    journal(tmp_path).append({"step": "branch", "result": "ok", "head": None, "source": "engine"})
    journal(tmp_path).append({"started": "setup", "head": None, "source": "engine"})
    journal(tmp_path).append({"started": "setup", "handle": handle, "runs": "command", "folder": str(tmp_path / "sp-7"), "head": None, "source": "engine"})
    home = tmp_path / "commands" / handle
    home.mkdir(parents=True)
    (home / "run.json").write_text(json.dumps({"folder": str(tmp_path / "sp-7"), "command": "echo prepared", "run_token": "t", **info}))
    return handle


@pytest.fixture
def unreadable_neighbour(monkeypatch):
    """A young process that is not of the run, on a host where no other process shows its environ (a sandbox)."""
    def environ_of(pid):
        if pid != os.getpid():
            raise PermissionError(pid)
        return real(pid)
    real = processes.environ_of
    monkeypatch.setattr(processes, "environ_of", environ_of)
    neighbour = subprocess.Popen(["sleep", "60"])
    yield
    neighbour.kill()
    neighbour.wait()


def test_setup_crash_between_spawn_and_pid(tmp_path, own_runs_only, unreadable_neighbour):
    import time
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    launched(tmp_path, engine, pid=None, started=None, created=time.time(), launch_wait=30, launch_grace=5)
    assert engine_step(engine).decision == Wait("setup")                    # may still be recorded: waited for, nothing started again
    assert len(list((tmp_path / "commands").iterdir())) == 1
    launched_again = json.loads((tmp_path / "commands" / "crashed" / "run.json").read_text())
    launched_again["created"] = time.time() - 1000                           # past launch_wait + launch_grace: the command never ran
    (tmp_path / "commands" / "crashed" / "run.json").write_text(json.dumps(launched_again))
    assert label(engine_step(engine)) == ("setup", None)                    # lost, not failed
    assert [e["lost"] for e in journal(tmp_path).read() if e.get("aborted") == "setup"] == ["process gone"]
    assert label(engine_step(engine)) == ("setup", "started")               # a retry is safe


def test_setup_lost_process_runs_again(tmp_path, own_runs_only, unreadable_neighbour):
    import time
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    launched(tmp_path, engine, pid=2 ** 22 - 1, pgid=2 ** 22 - 1, started=None, created=time.time(), launch_wait=30, launch_grace=5)
    assert label(engine_step(engine)) == ("setup", None)
    assert [e["lost"] for e in journal(tmp_path).read() if e.get("aborted") == "setup"] == ["process gone"]
    assert label(engine_step(engine)) == ("setup", "started")
    assert until_setup_done(engine).result == "ok"


def test_setup_failure_tail(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "seq 1 100; exit 3")
    drive(engine, 4)
    assert until_setup_done(engine).result == "failed"
    tail = setup_entries(tmp_path)[-1]["data"]["tail"].splitlines()
    assert tail == [str(n) for n in range(81, 101)]                         # `daemon.output_tail_lines` = 20
    assert not adapter_agent.setup_marker_of(state_root(), tmp_path / "sp-7").exists()
    (tmp_path / "again").mkdir()
    world, agent, engine = setup_engine(tmp_path / "again", "seq 1 100; exit 3", extra="")
    (tmp_path / "again" / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[daemon]\noutput_tail_lines = 5\n[repositories.{REPOSITORY}]\nsetup = "seq 1 100; exit 3"\n')
    engine.loaded = settings.load(None, machine_file=tmp_path / "again" / "machine.toml", shipped=shipped.DIR)
    drive(engine, 3)
    until_setup_done(engine)
    assert Journal(REPOSITORY, NUMBER, tmp_path / "again" / "state").read()[-1]["data"]["tail"].splitlines() == ["96", "97", "98", "99", "100"]


def test_no_role_before_setup(tmp_path):
    world, agent, engine = setup_engine(tmp_path, "exit 1")
    drive(engine, 3)
    for _ in range(3):
        until_setup_done(engine)        # steps on to the next failure, whether a command ends before the next step or after it
    assert label(engine_step(engine)) == ("wait for repair", None)          # the third failure: the task waits
    assert agent.started == [] and not [e for e in journal(tmp_path).read() if e.get("step") in ("worker", "merge base")]


def test_setup_timeout(tmp_path, own_runs_only):
    import time
    world, agent, engine = setup_engine(tmp_path, "sleep 30", extra="")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[daemon]\nsetup_timeout = 1\n[repositories.{REPOSITORY}]\nsetup = "sleep 30"\n')
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    drive(engine, 4)
    time.sleep(1.3)
    handle = [e for e in journal(tmp_path).read() if e.get("handle")][-1]["handle"]
    assert until_setup_done(engine).result == "failed"
    assert "timeout" in setup_entries(tmp_path)[-1]["data"]["reason"]
    for _ in range(100):
        if engine.command.stop(handle) == "gone":                          # the group is killed
            break
        time.sleep(0.05)
    assert engine.command.stop(handle) == "gone"


def test_stop_during_setup(tmp_path, own_runs_only):
    import time
    world, agent, engine = setup_engine(tmp_path, "trap '' TERM; sleep 30 & wait")
    drive(engine, 3)
    handle = [e for e in journal(tmp_path).read() if e.get("handle")][-1]["handle"]
    assert [e for e in journal(tmp_path).read() if e.get("handle")][-1]["runs"] == "command"
    time.sleep(0.4)
    entries = journal(tmp_path).read()
    stopping = {"stopping": [{"step": "setup", "handle": handle}]}
    assert run.stop_handles(engine, entries, stopping, False) == ["signalled"]
    journal(tmp_path).append({**stopping, "source": "owner"})
    assert engine_step(engine).decision == Wait("stopping")
    assert not setup_entries(tmp_path)
    assert run.stop_handles(engine, entries, stopping, True) == ["signalled"]
    for _ in range(100):
        if run.stop_handles(engine, entries, stopping, False) == ["gone"]:
            break
        time.sleep(0.05)
    assert run.stop_handles(engine, entries, stopping, False) == ["gone"]


def until_reviewer_result(engine, limit=12):
    """Drives the task to the first result of the reviewer; its outcome."""
    for _ in range(limit):
        outcome = engine_step(engine)
        if label(outcome)[0] == "reviewer" and label(outcome)[1] != "started":
            return outcome
    raise AssertionError("the reviewer gave no result")


def reviewer_data(tmp_path, effect=None, role="reviewer"):
    world, agent, engine = build(tmp_path, SCRIPT)
    if effect:
        agent.effects[role] = effect
    outcome = until_reviewer_result(engine)
    return world, outcome, [e for e in journal(tmp_path).read() if e.get("step") == "reviewer"][-1]


def test_reviewer_commit_is_changed(tmp_path):
    def commit(folder, world):
        world.local = "c-reviewer"
    world, outcome, entry = reviewer_data(tmp_path, commit)
    assert entry["result"] == "changed" and entry["data"] == {"head": "c-reviewer", "paths": []}


def test_untracked_file_is_removed_and_journalled_and_the_result_stands(tmp_path):
    def scribble(folder, world):
        (Path(folder) / "notes.txt").write_text("x\n")
        (Path(folder) / "tests" / "__pycache__").mkdir(parents=True)
        (Path(folder) / "tests" / "__pycache__" / "x.pyc").write_text("x")
        (Path(folder) / ".vataga").mkdir(exist_ok=True)
        (Path(folder) / ".vataga" / "result.json").write_text("{}")
    world, outcome, entry = reviewer_data(tmp_path, scribble)
    assert entry["result"] == "no_go" and entry["data"]["cleaned"] == ["notes.txt", "tests/__pycache__/x.pyc"]
    assert not (tmp_path / "sp-7" / "notes.txt").exists() and (tmp_path / "sp-7" / ".vataga" / "result.json").exists()


def test_a_file_that_was_in_the_worktree_when_the_role_started_stays(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    agent.effects["reviewer"] = lambda folder, world: (Path(folder) / "mine.txt").write_text("x\n")
    while label(engine_step(engine)) != ("worker", "done"):
        pass
    (tmp_path / "sp-7" / "before.txt").write_text("x\n")       # there when the reviewer starts: not its doing
    until_reviewer_result(engine)
    data = [e for e in journal(tmp_path).read() if e.get("step") == "reviewer"][-1]["data"]
    assert (tmp_path / "sp-7" / "before.txt").exists() and data["cleaned"] == ["mine.txt"]


def test_result_file_ignored(tmp_path):
    def result_only(folder, world):
        (Path(folder) / ".vataga").mkdir(exist_ok=True)
        (Path(folder) / ".vataga" / "result.json").write_text("{}")
    world, outcome, entry = reviewer_data(tmp_path, result_only)
    assert entry["result"] == "no_go"


def test_writing_role_not_checked(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    def commits(folder, world):
        (Path(folder) / "code.py").write_text("x\n")
        subprocess.run(["git", "-C", str(folder), "add", "code.py"], check=True)
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "code"], check=True)
    agent.effects["worker"] = commits
    drive(engine, 6)
    entry = [e for e in journal(tmp_path).read() if e.get("step") == "worker"][-1]
    assert entry["result"] == "done" and "paths" not in entry["data"]


def test_changed_is_routed_back_to_the_reviewer_in_shipped_task(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    def stage(folder, world):       # a file git tracks (staged) is a change to the tree, not an untracked file to remove
        (Path(folder) / "notes.txt").write_text("x\n")
        subprocess.run(["git", "-C", str(folder), "add", "notes.txt"], check=True)
    agent.effects["reviewer"] = stage
    assert label(until_reviewer_result(engine)) == ("reviewer", "changed")
    assert label(engine_step(engine)) == ("reviewer", "started")        # a reviewer that changed the worktree is run again, nobody is asked


def test_started_entry_names_the_matched_rules(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT, choose=lambda role, loaded, now, **_: providers.Pick("claude:sonnet", ("night",)))
    drive(engine, 5)
    worker = [e for e in journal(tmp_path).read() if e.get("started") == "worker" and e.get("runs") == "agent"]
    assert worker[0]["rules"] == ["night"]
    assert all("rules" not in e for e in journal(tmp_path).read() if e.get("started") and e.get("runs") != "agent")


def test_started_entry_has_no_rules_key_without_a_match(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 5)
    assert any(e.get("runs") == "agent" for e in journal(tmp_path).read())
    assert all("rules" not in e for e in journal(tmp_path).read() if e.get("started"))


def test_a_started_agent_keeps_its_model_when_rules_change(tmp_path):
    calls, models = [], iter(["claude:sonnet"] * 2 + ["codex:terra"] * 4)     # a start chooses, then confirms under the lock

    def spy(role, loaded, now, **_):
        calls.append(role)
        return providers.Pick(next(models), ("r",))
    world, agent, engine = build(tmp_path, SCRIPT, running=2, choose=spy)
    drive(engine, 4)
    engine_step(engine)                                  # the worker starts
    assert calls == ["worker"] * 2
    engine_step(engine)                                  # still running: no new choice
    assert calls == ["worker"] * 2 and [m["model"] for m in agent.started] == ["claude:sonnet"]
    for _ in range(6):
        engine_step(engine)
    assert agent.started[1]["model"] == "codex:terra"


def test_role_run_passes_run_spec(tmp_path):
    from vataga.agents.protocol import RunSpec
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 20)
    started = next(s for s in agent.started if s["role"] == "worker")
    spec = started["spec"]
    loaded = engine.loaded
    assert isinstance(spec, RunSpec)
    assert (spec.kind, spec.role, spec.model, spec.effort, spec.folder, spec.prompt) == (
        "role", "worker", started["model"], loaded.value("roles.worker.effort"), started["folder"], started["prompt"])
    assert (spec.title, spec.permission, spec.resume, spec.endpoint, spec.mcp_servers) == ("worker", "write", None, None, {})
    assert spec.verdicts == tuple(loaded.value("roles.worker.verdicts"))
    assert spec.tools == () and spec.client == agents.client_of(loaded, spec.model)
    assert spec.tool_env.items() >= test_runs.run_env(loaded, engine.repository).items()
    assert all("{" not in value for value in spec.tool_env.values())        # words formatted, no `{env:}`/`{file:}` left
    assert spec.question_reply == loaded.value("agents.question_reply") and spec.result_retries == loaded.value("agents.result_retries")
    assert spec.prompt.endswith(agents.finish_text(spec.verdicts))
    reviewer = next(s for s in agent.started if s["role"] != "worker")["spec"]
    assert reviewer.permission == "read"


def test_no_engine_file_in_worktree_after_setup(tmp_path):
    """The setup step leaves `git status --ignored` of the worktree as it was."""
    import subprocess
    world, agent, engine = setup_engine(tmp_path, "echo prepared")
    folder = tmp_path / "sp-7"
    drive(engine, 3)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    from tests.engine.worktree_snapshot import snapshot
    status = lambda: snapshot(folder)
    before = status()
    until_setup_done(engine)
    assert status() == before


def test_close_replaced_pr_closes_the_open_pr_of_every_replaced_branch():
    named = lambda name: {"step": "branch", "result": "ok", "data": {"name": name}}
    restart = {"restart": True, "source": "owner"}
    prs = {"a": Pr(41, "open", "h", "master", "a"), "a-r2": None}
    closed = []

    class Host:
        def pr_for_branch(self, name):
            return prs.get(name)

        def close_pr(self, number, note):
            closed.append((number, note))
            return True

    class Flow:
        def tags(self, node):
            return frozenset({"target_journal"} if node == "branch" else ())

    def ctx(entries, branch):
        loaded = SimpleNamespace(repository_value=lambda repository, key: "#{number} moved to {branch}")
        return SimpleNamespace(flow=Flow(), entries=entries, branch=branch, host=Host(), loaded=loaded, engine=SimpleNamespace(repository="r"),
                               subject=SimpleNamespace(number=7))

    twice = [named("a"), restart, named("a-r2"), restart]
    result = run.host_close_replaced_pr(ctx(twice, "a-r3"), None)
    assert (result.result, result.data) == ("ok", {"closed_pr": 41})
    assert closed == [(41, "#7 moved to a-r3")]
    prs["a-r2"] = Pr(42, "open", "h", "master", "a-r2")
    prs["a"] = Pr(41, "open", "h", "master", "a")
    closed.clear()
    result = run.host_close_replaced_pr(ctx(twice, "a-r3"), None)
    assert (result.result, result.data) == ("ok", {"closed_pr": 41, "closed_prs": [41, 42]})
    assert [number for number, _ in closed] == [41, 42]
    prs["a"] = Pr(41, "closed", "h", "master", "a")
    prs["a-r2"] = None
    assert run.host_close_replaced_pr(ctx(twice, "a-r3"), None).result == "none"
    assert run.host_close_replaced_pr(ctx([named("a")], "a"), None).result == "none"


# ---- `push` with `take_in`

def taking_in(tmp_path, script=SCRIPT, nodes=PUSHING):
    """The chain up to a push that takes in what the remote branch has."""
    chain = flow(*nodes, per={"commit": ("push",)})
    chain = with_node(chain, replace(chain.scheme.nodes["push"], args={"take_in": True}))
    world, agent, engine = build(tmp_path, script, workflow=chain)
    pushes = []
    engine.git.push = lambda folder, expected: pushes.append(expected) or world.remote.__setitem__(world.branch, world.local)
    return world, engine, pushes


def test_a_push_that_takes_in_goes_over_the_remote_head_it_read_not_an_earlier_one(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    world.remote[world.branch] = "r9"
    assert label(engine_step(engine)) == ("push", "ok") and pushes == ["r9"] and world.take_ins == [None]


def test_a_branch_gone_from_the_remote_is_pushed_again(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    assert label(engine_step(engine)) == ("push", "ok") and pushes == [None]


def test_a_remote_that_is_ahead_is_taken_in_and_nothing_is_pushed(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    world.remote[world.branch], world.take_in_answer, world.take_in_commit = "r9", "forward", "r9"
    assert label(engine_step(engine)) == ("push", "ok") and pushes == []
    taken = [e for e in journal(tmp_path).read() if e.get("step") == "push"][0]
    assert taken["data"] == {"commit": "r9", "taken": True} and taken["head"] == "r9"


def test_a_merge_of_the_remote_branch_is_pushed_over_the_head_taken_in(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    world.remote[world.branch], world.take_in_answer, world.take_in_commit = "r9", "merged", "m1"
    assert label(engine_step(engine)) == ("push", "ok") and pushes == ["r9"] and world.remote[world.branch] == "m1"


def test_a_merge_the_owner_did_not_say_yes_to_is_changed(tmp_path):
    world, engine, pushes = taking_in(tmp_path, nodes=APPROVED)
    drive(engine, 5)
    answer(tmp_path, commit="c1")
    world.remote[world.branch], world.take_in_answer, world.take_in_commit = "r9", "merged", "m1"
    assert label(engine_step(engine)) == ("push", "changed") and pushes == []


@pytest.mark.parametrize("answer", ["rewritten", "dropped"])
def test_a_branch_taken_out_on_one_side_is_a_result_that_names_both_heads_and_pushes_nothing(tmp_path, answer):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    world.remote[world.branch], world.take_in_answer = "r9", answer
    assert label(engine_step(engine)) == ("push", answer) and pushes == []
    entry = [e for e in journal(tmp_path).read() if e.get("step") == "push"][0]
    assert entry["data"]["remote"] == "r9" and entry["data"]["commit"] == "c1"


def test_a_conflict_with_the_remote_branch_aborts_the_step_and_is_left_open(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    world.remote[world.branch], world.take_in_answer = "r9", "conflict"
    engine_step(engine)
    assert pushes == [] and any(e.get("aborted") == "push" for e in journal(tmp_path).read())


def test_the_head_the_engine_pushed_last_is_the_mark_of_take_in(tmp_path):
    world, engine, pushes = taking_in(tmp_path, nodes=(*PUSHING, "task status: done"))
    drive(engine, 5)
    world.local = "c5"
    assert label(engine_step(engine)) == ("push", "ok")
    assert world.take_ins == [None, "c1"]


def refusing(folder, expected):
    raise PushRefused("the remote refused the push: hook declined")


def test_a_push_that_takes_in_and_is_refused_is_refused_and_a_question(tmp_path):
    world, engine, pushes = taking_in(tmp_path)
    drive(engine, 4)
    engine.git.push = refusing
    assert label(engine_step(engine)) == ("push", "refused")
    assert "hook declined" in journal(tmp_path).read()[-1]["data"]["reason"]
    assert isinstance(engine_step(engine).decision, Ask)


def test_a_refused_push_without_take_in_is_refused_too(tmp_path):
    chain = flow(*PUSHING, per={"commit": ("push",)})
    chain = with_node(chain, replace(chain.scheme.nodes["push"], args={}))
    world, agent, engine = build(tmp_path, SCRIPT, workflow=chain)
    drive(engine, 4)
    engine.git.push = refusing
    assert label(engine_step(engine)) == ("push", "refused")
    assert "hook declined" in journal(tmp_path).read()[-1]["data"]["reason"]


def said(tmp_path, ask, result):
    journal(tmp_path).append({"step": ask, "result": result, "head": None, "source": "owner"})


def test_a_refused_push_of_the_shipped_task_is_a_named_ask_and_never_the_worker(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 13)                                                 # reviewed, checked against the rules, the target taken in
    engine.git.push = refusing
    assert label(engine_step(engine)) == ("push", "refused")
    asked = engine_step(engine)
    assert asked.decision == Ask("push: refused", {"retry": "", "stop": ""})
    started = len(agent.started)
    said(tmp_path, "push: refused", "retry")
    assert label(engine_step(engine)) == ("push", "refused") and len(agent.started) == started
    engine_step(engine)
    said(tmp_path, "push: refused", "stop")
    assert label(engine_step(engine))[0] == "stop" and len(agent.started) == started


def test_a_push_of_the_shipped_task_refused_for_its_content_is_the_workers(tmp_path):
    world, agent, engine = build(tmp_path, {**SCRIPT, "worker": [*SCRIPT["worker"], ("done", {})]})
    drive(engine, 13)

    def refusing_content(folder, expected):
        raise PushContentRefused("the remote refused the push: Push cannot contain secrets")

    engine.git.push = refusing_content
    assert label(engine_step(engine)) == ("push", "content refused")
    assert "cannot contain secrets" in journal(tmp_path).read()[-1]["data"]["reason"]
    assert label(engine_step(engine)) == ("worker", "started")


@pytest.mark.parametrize("workflow, to, limit_of", [("task", "worker", "worker"), ("pr comments", "fixer", "fixer"), ("epic", "push: refused", "")])
def test_every_shipped_push_leads_a_content_refusal_to_who_writes_the_branch(workflow, to, limit_of):
    scheme = LOADED.scheme(REPOSITORY, workflow)
    edges = [edge for edge in scheme.edges if edge.from_ == "push" and "content refused" in edge.when]
    assert [(edge.to, edge.limit_of) for edge in edges] == [(to, limit_of)]


@pytest.mark.parametrize("workflow, node", [("task", "push"), ("epic", "push"), ("pr comments", "push")])
def test_every_shipped_push_leads_a_refusal_to_its_named_ask(workflow, node):
    scheme = LOADED.scheme(REPOSITORY, workflow)
    ask = f"{node}: refused"
    assert [(e.to, e.when) for e in scheme.edges if e.from_ == node and "'refused'" in e.when] == [(ask, "result == 'refused'")]
    assert scheme.nodes[ask].kind == "ask" and list(scheme.nodes[ask].options) == ["retry", "stop"]
    routes = {e.to: e.when for e in scheme.edges if e.from_ == ask}
    assert routes == {"orchestrator": f"role_answers('{ask}') && visits('{ask}') < 2", node: "result == 'retry'",
                      "stop": "result == 'stop'", "@owner": ""}


def test_a_conflict_with_what_somebody_else_pushed_is_resolved_by_the_worker_who_is_told_so(tmp_path):
    world, agent, engine = build(tmp_path, {"worker": [("done", {}), ("done", {})], "reviewer": [("go", {})]})
    drive(engine, 9)                                                  # reviewed and the target taken in; the push is next
    world.remote[world.branch], world.take_in_answer = "r9", "conflict"
    engine_step(replace(engine, commit="c1"))
    assert world.conflict
    [abort] = [e for e in journal(tmp_path).read() if e.get("aborted") == "push"]
    assert abort["conflict"] is True and abort["engine"] == "c1"      # no failure, and the engine it happened on
    assert label(engine_step(engine)) == ("worker", "started")
    assert "merge of the commits somebody else pushed to the branch" in agent.started[-1]["prompt"]
    assert "somebody else" not in agent.started[0]["prompt"]


def test_a_resolution_a_role_writes_into_its_data_is_dropped(tmp_path):
    made = {"commit": "c1", "of": "c0", "base_commit": "b", "fork": "f"}
    world, agent, engine = build(tmp_path, {**SCRIPT, "worker": [("done", {"resolution": made})]}, workflow=flow(*PUSHING))
    drive(engine, 4)
    [entry] = [e for e in journal(tmp_path).read() if e.get("step") == "worker" and "result" in e]
    assert entry["result"] == "done" and "resolution" not in entry["data"]


def test_a_review_given_a_plan_step_still_shows_the_resolution(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    ctx = run.Ctx(engine, TASK, journal(tmp_path), [], WORKS_ON["task"].facts(engine, TASK, []))
    step = SimpleNamespace(number=1, goal="add the power", files=(), green=("test_power",))
    given = (SimpleNamespace(steps=(step,), key="k"), SimpleNamespace(next=step, done=()))
    shown = "\n## The resolution of a merge conflict\nCONFLICT (content): f.py\n+of both\n"
    prompt = run.role_prompt(ctx, "reviewer", "/f", given=given, resolved=shown)
    assert shown in prompt and "step 1 of 1" in prompt
