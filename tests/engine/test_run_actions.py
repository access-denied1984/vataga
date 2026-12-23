"""The action registry `ACTIONS` (vataga/engine/run.py)."""
import ast
from pathlib import Path
from types import SimpleNamespace

from vataga.engine import providers, run
from tests.engine import test_live_check as live_check, test_run as base

ASK_ONLY = {"yes"}      # `pass_owner_yes` records an ask step's yes by setting: an ask is no action of the registry


def test_every_done_literal_is_a_declared_result():
    tree = ast.parse(Path(run.__file__).read_text())
    literals = {node.args[0].value for node in ast.walk(tree)
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Done" and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)}
    declared = set().union(*(action.results for action in run.ACTIONS.values())) | ASK_ONLY
    assert literals - declared == set()
    assert run.KEPT in run.ACTIONS["cleanup"].results


class Works:
    def __init__(self):
        self.written = []

    def set_status(self, engine, facts, status):
        self.written.append(("status", status))

    def close(self, engine, facts, reason):
        self.written.append(("close", reason))


def test_set_status_reads_its_status_from_args():
    calls = []
    tracker = SimpleNamespace(set_status=lambda number, status: calls.append((number, status)))
    works = SimpleNamespace(set_status=lambda engine, facts, status: tracker.set_status(7, status))
    ctx = SimpleNamespace(works=works, engine=None, facts=None, args={"status": "taken"})
    assert run.run_set_status(ctx, "set status") == run.Done("ok")
    ctx.args = {"status": "done"}
    run.run_set_status(ctx, "set status")
    assert calls == [(7, "taken"), (7, "done")]


class Epic:
    def __init__(self):
        self.tasks = {n: SimpleNamespace(state="open", status="todo") for n in (1, 2)}
        self.wrote = []

    def task(self, number):
        return self.tasks[number]

    def set_status(self, number, status):
        self.tasks[number].status = status
        self.wrote.append(("status", number, status))

    def close(self, number, reason):
        self.tasks[number].state = "closed"
        self.wrote.append(("close", number))


def test_members_reads_what_from_args(monkeypatch):
    monkeypatch.setattr(run, "epic_members", lambda ctx: (1, 2))
    loaded = SimpleNamespace(repository_value=lambda repository, key: "done")
    tracker = Epic()
    ctx = SimpleNamespace(tracker=tracker, loaded=loaded, engine=SimpleNamespace(repository="demo"), args={"what": "done"})
    assert run.run_members(ctx, "members") == run.Done("ok")
    assert tracker.wrote == [("status", 1, "done"), ("status", 2, "done")]
    tracker = ctx.tracker = Epic()
    ctx.args = {"what": "closed"}
    run.run_members(ctx, "members")
    assert tracker.wrote == [("close", 1), ("close", 2)]


def test_git_branch_journals_the_target_only_when_asked_by_args(monkeypatch):
    made = []
    monkeypatch.setattr(run, "workspace", lambda ctx, base=None: made.append(base))
    facts = SimpleNamespace(epic=None, target="main", wanted=None)
    ctx = SimpleNamespace(task=object(), branch="feat/sp-1/x", facts=facts, args={}, do="branch", entries=[])
    assert run.git_branch(ctx, "branch") == run.Done("ok", {"target": "main", "name": "feat/sp-1/x", "base": "main"})
    assert run.git_pr_branch(ctx, "pr branch") == run.Done("ok")
    ctx.args = {"journal_target": True}
    assert run.git_pr_branch(ctx, "pr branch") == run.Done("ok", {"target": "main", "name": "feat/sp-1/x", "base": "main"})
    ctx.args = {"journal_target": False}
    assert run.git_branch(ctx, "branch") == run.Done("ok")
    assert run.ACTIONS["branch"].run is run.git_branch and run.ACTIONS["pr branch"].run is run.git_pr_branch
    assert made == ["main", None, "main", None]


# ---- `checkout target`: a detached worktree at the head of the target of a run (an epic with no branch of its own)
import pytest   # noqa: E402

from vataga.engine import works_on   # noqa: E402
from tests.engine.test_epic_workflow import EPIC_LOCAL, EPIC_REMOTE, NO_BRANCH_EPIC, EpicHarness, WideHost   # noqa: E402
from tests.engine.test_epic_branch import LOCAL_FLOW, PR_FLOW   # noqa: E402
from tests.engine.test_git_adapter import commit, run as sh, world   # noqa: E402,F401  (fixture)

CHECK = (("[repositories.demo]", '[repositories.demo]\ncheck = "true"'),)
COMMAND_EPIC = NO_BRANCH_EPIC[0][0], '[workflows.epic]\nneeds_epic_branch = false\nchecks_from = "command"\n'
LOCAL_NO_BRANCH = (("{more}", '[workflows."epic local"]\nneeds_epic_branch = false\n'),)


def remote_epic(tmp_path, monkeypatch, world, replace=NO_BRANCH_EPIC):   # noqa: F811
    return EpicHarness(tmp_path, monkeypatch, world, EPIC_REMOTE, PR_FLOW, host=WideHost, text_replace=replace)


def local_epic(tmp_path, monkeypatch, world):   # noqa: F811
    return EpicHarness(tmp_path, monkeypatch, world, EPIC_LOCAL, LOCAL_FLOW, host=WideHost, text_replace=LOCAL_NO_BRANCH)


def epic_ctx(h):
    journal = h.epic_journal()
    run.journal_target(h.engine, h.epic_ref, journal, journal.read())
    entries = journal.read()
    return run.Ctx(h.engine, h.epic_ref, journal, entries, works_on.WORKS_ON["epic"].facts(h.engine, h.epic_ref, entries))


def checkout(h):
    """`checkout target` run and journalled as the engine does; the `Done` and a fresh context."""
    ctx = epic_ctx(h)
    ctx.do = "checkout target"
    done = run.ACTIONS["checkout target"].run(ctx, "checkout target")
    run.record(ctx, "checkout target", done)
    return done, epic_ctx(h)


def test_checkout_target_is_a_git_action():
    assert run.ACTIONS["checkout target"].kind == "git"
    assert run.ACTIONS["checkout target"].results == {"ok", "no target"}


def test_detached_at_remote_target_head(tmp_path, monkeypatch, world):   # noqa: F811
    repo, origin, _ = world
    h = remote_epic(tmp_path, monkeypatch, world)
    commit(repo, "ahead.txt")        # local only: the remote target does not have it
    done, _ = checkout(h)
    folder = done.data["folder"]
    assert done.result == "ok"
    assert sh(folder, "rev-parse", "HEAD") == sh(origin, "rev-parse", "refs/heads/master") != sh(repo, "rev-parse", "master")
    assert sh(folder, "branch", "--show-current") == ""


def test_local_base_from_uses_local_head(tmp_path, monkeypatch, world):   # noqa: F811
    repo, _, _ = world
    h = local_epic(tmp_path, monkeypatch, world)
    commit(repo, "ahead.txt")
    done, _ = checkout(h)
    assert done.data["head"] == sh(repo, "rev-parse", "master")
    assert sh(done.data["folder"], "rev-parse", "HEAD") == done.data["head"]


def test_no_target_result(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world)
    ctx = run.Ctx(h.engine, h.epic_ref, h.epic_journal(), [], works_on.WORKS_ON["epic"].facts(h.engine, h.epic_ref, []))
    done = run.ACTIONS["checkout target"].run(ctx, "checkout target")      # nothing journalled: no target
    assert done.result == "no target"


def test_recorded_head_and_folder(tmp_path, monkeypatch, world):   # noqa: F811
    _, origin, _ = world
    h = remote_epic(tmp_path, monkeypatch, world)
    done, _ = checkout(h)
    entry = [e for e in h.entries() if e.get("step") == "checkout target"][-1]
    assert entry["result"] == "ok"
    assert entry["data"] == {"head": sh(origin, "rev-parse", "refs/heads/master"), "folder": done.data["folder"]}


def test_later_role_runs_in_it(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world)
    done, ctx = checkout(h)
    assert run.workspace(ctx) == done.data["folder"]


def test_command_check_runs_in_it(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world, NO_BRANCH_EPIC[:0] + CHECK + (COMMAND_EPIC,))
    done, ctx = checkout(h)
    ctx.do = "checks"
    pending = run.ACTIONS["checks"].run(ctx, "checks")
    started = [e for e in ctx.journal.read() if e.get("started") == "checks"]
    assert started[-1]["folder"] == done.data["folder"]
    assert started[-1]["head"] == started[-1]["commit"] == done.data["head"]
    assert getattr(pending, "started", False)


def test_cleanup_removes_it(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world)
    done, ctx = checkout(h)
    ctx.do = "cleanup"
    run.ACTIONS["cleanup"].run(ctx, "cleanup")      # the epic is not delivered: its own folder is kept, the checkout goes
    assert not Path(done.data["folder"]).exists()
    assert str(done.data["folder"]) not in sh(h.repo, "worktree", "list", "--porcelain")


def test_checkout_head_is_run_head(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world, CHECK + (COMMAND_EPIC,))
    before = epic_ctx(h).facts
    assert before.head is None and before.commit is None
    done, ctx = checkout(h)
    assert ctx.facts.head == ctx.facts.commit == done.data["head"]
    ctx.do = "checks"
    assert isinstance(run.ACTIONS["checks"].run(ctx, "checks"), run.Pending)      # an enabled command check runs instead of `none`
    entry = [e for e in ctx.journal.read() if e.get("started") == "checks"][-1]
    assert entry["head"] == done.data["head"]


def test_qa_part_shows_the_check_of_the_checkout_head(tmp_path, monkeypatch, world):   # noqa: F811
    from vataga.engine.walk.scenarios import Selection
    h = remote_epic(tmp_path, monkeypatch, world, CHECK + (COMMAND_EPIC,))
    done, ctx = checkout(h)
    ctx.do = "checks"
    run.ACTIONS["checks"].run(ctx, "checks")
    run.record(ctx, "checks", run.Done("passed", {"command": "true", "tail": "all fine"}, head=done.data["head"]))
    text = run.check_text(epic_ctx(h), "qa", Selection())
    assert "Checks of this head: passed" in text and "Command: true" in text and "all fine" in text


def test_checkout_refuses_an_epic_with_a_branch_pair(tmp_path, monkeypatch, world):   # noqa: F811
    h = remote_epic(tmp_path, monkeypatch, world)
    h.epic_journal().append({"epic_branch": "epic/own", "target": "master"})
    ctx = epic_ctx(h)
    ctx.do = "checkout target"
    assert run.ACTIONS["checkout target"].run(ctx, "checkout target").result == "no target"


# ---- a reference with no subject, no branch and no PR

def detached_ctx(calls):
    git = SimpleNamespace(checkout_detached=lambda start, folder, fetch: (calls.append(("detached", start, folder, fetch)) or ("/wt/" + folder, "c0")),
                          remove=lambda branch, folder: calls.append(("remove", branch, folder)))
    loaded = SimpleNamespace(repository_value=lambda repository, key: "origin")
    return SimpleNamespace(entries=[], engine=SimpleNamespace(repository="r"), subject=None, branch=None, facts=SimpleNamespace(pr=None, base="main"), git=git, loaded=loaded,
                           source=lambda: ("remote", True), folder_name=lambda: "remainder-abc")


def test_a_reference_without_subject_branch_or_pr_works_in_a_detached_worktree_at_the_base():
    calls = []
    assert run.workspace(detached_ctx(calls)) == "/wt/remainder-abc"
    assert calls == [("detached", "origin/main", "remainder-abc", True)]


def test_cleanup_removes_that_worktree():
    calls = []
    assert run.git_cleanup(detached_ctx(calls), "cleanup") == run.Done("ok")
    assert calls == [("remove", None, "remainder-abc")]


def test_start_entry_records_model_and_effort(tmp_path):
    world = base.World(tmp_path)
    agent = live_check.EnvAgent(world, base.SCRIPT)
    engine = run.Engine(live_check.machine(tmp_path, '[roles.worker]\neffort = "high"\n'), base.REPOSITORY, base.Tracker(world),
                        base.Host(world), base.Git(world), agent, state=tmp_path / "state",
                        choose=lambda role, loaded, now, lacks=None, demote=(): providers.Pick("claude:sonnet"))
    live_check.until_started(engine, "worker")
    entry = next(e for e in base.journal(tmp_path).read() if e.get("started") == "worker" and e.get("runs") == "agent")
    assert (entry["model"], entry["effort"]) == ("claude:sonnet", "high")
    assert agent.started[0]["effort"] == "high" and entry["tier"] == "standard"


# ---- a gated write runs only on the owner's approval (`run.held_write`)
from vataga import shipped as shipped_dir   # noqa: E402
from vataga.engine import scheme as scheme_module, settings   # noqa: E402
from vataga.engine.journal import Journal   # noqa: E402
from vataga.engine.replay import valid_under   # noqa: E402
from vataga.engine.scheme_flow import SchemeFlow   # noqa: E402

HEAD_A, HEAD_B = "a" * 40, "b" * 40


class GateJournal(list):
    def read(self):
        return list(self)


def gate_ctx(tmp_path, do, ask="", requires="", setting="", entries=()):
    """A context of a two-node scheme: the action `write` (`do`) and, with `ask`, the ask node of that name."""
    nodes = {"write": {"kind": "action", "do": do, **({"requires": requires} if requires else {})}}
    if ask:
        nodes[ask] = {"kind": "ask", "options": ["yes", "no"]}
    scheme = scheme_module.parse("task", {"start": "write", "nodes": nodes})
    (tmp_path / "engine.toml").write_text(f"[repositories.demo]\n{setting}\n")
    loaded = settings.load("demo", tmp_path / "machine.toml", shipped=shipped_dir.DIR)
    live = settings.SettingsLive(loaded, "demo")
    facts = SimpleNamespace(head=HEAD_A, commit=HEAD_A, wanted=None, target="master", pr=7)
    git = SimpleNamespace(commit=lambda branch: facts.commit, branch_head=lambda target, where: facts.head)
    journal = GateJournal(entries)
    return SimpleNamespace(flow=SchemeFlow(scheme, live, False), entries=journal, journal=journal, round=journal, loaded=loaded,
                           engine=SimpleNamespace(repository="demo", git=git), facts=facts, git=git, branch="feat/x", begun=lambda: True, token="", via="", args={}, do="")


def asked(ctx):
    return [e["asked"] for e in ctx.journal if "asked" in e]


def said_yes(ctx, step="write", source="owner", **more):
    """The answer to the latest question, as the inbox records it."""
    question = next((e for e in reversed(ctx.journal) if "asked" in e), {})
    entry = {"step": question.get("asked", step), "result": "yes", "source": source, "head": ctx.facts.head, "commit": ctx.facts.commit,
             **({"payload": question["payload"]} if "payload" in question else {}), **more}
    ctx.journal.append(entry)


@pytest.mark.parametrize("do, ask", [("merge", "owner yes on merge"), ("merge locally", "owner yes on merge"), ("split task", "worker: split"),
                                     ("push", "owner yes on push"), ("reply in threads", "owner yes on reply")],
                         ids=["merge", "merge_locally", "split_task", "push_after_owner_ask", "reply_publication"])
def test_role_yes_does_not_authorize(tmp_path, do, ask):
    ctx = gate_ctx(tmp_path, do, ask)
    ctx.journal.append({"step": ask, "result": "yes", "source": "reviewer", "head": HEAD_A, "commit": HEAD_A})
    held = run.held_write(ctx, "write")
    assert held.decision.step == "write: approval" and asked(ctx) == ["write: approval"]


def test_owner_yes_for_same_head_authorizes(tmp_path):
    ctx = gate_ctx(tmp_path, "merge", "owner yes on merge")
    run.question(ctx, "owner yes on merge", ["yes", "no"])
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None
    assert run.approval(ctx, "write")["source"] == "owner"


def test_owner_yes_for_other_head_does_not(tmp_path):
    ctx = gate_ctx(tmp_path, "merge", "owner yes on merge")
    run.question(ctx, "owner yes on merge", ["yes", "no"])
    said_yes(ctx)
    ctx.facts.head = ctx.facts.commit = HEAD_B
    assert run.approval(ctx, "write") is None
    assert run.held_write(ctx, "write") is not None and asked(ctx)[-1] == "write: approval"


@pytest.mark.parametrize("do, setting, key", [("merge", "merge_without_owner = true", "merge_without_owner"),
                                              ("merge locally", "merge_without_owner = true", "merge_without_owner"),
                                              ("split task", 'cards.confirm = "none"', "cards.confirm")])
def test_standing_merge_without_owner_authorizes(tmp_path, do, setting, key):
    ctx = gate_ctx(tmp_path, do, setting=setting)
    assert run.held_write(ctx, "write") is None and asked(ctx) == []
    assert run.approval(ctx, "write") == {"standing": key}


def test_requires_names_the_ask_of_the_node(tmp_path):
    ctx = gate_ctx(tmp_path, "push", "go ahead", requires="go ahead")
    assert ctx.flow.approver_of("write") == "go ahead"
    assert run.held_write(ctx, "write") is not None
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None


def test_an_empty_requires_leaves_the_pinned_body_as_before():
    nodes = {"write": {"kind": "action", "do": "push"}}
    assert "requires" not in scheme_module.body(scheme_module.parse("task", {"start": "write", "nodes": nodes}))["nodes"]["write"]


def test_task_push_stays_ungated_pr_comments_push_gated(tmp_path):
    ctx = gate_ctx(tmp_path, "push")
    live = settings.SettingsLive(ctx.loaded, "demo")
    task, comments = (SchemeFlow(ctx.loaded.scheme("demo", name), live, False) for name in ("task", "pr comments"))
    assert task.approver_of("push") == "" and comments.approver_of("push") == "owner yes on push"
    assert run.held_write(ctx, "write") is None
    for do in ("open PR", "add tasks"):
        assert run.held_write(gate_ctx(tmp_path, do), "write") is None


def replying(tmp_path, text="done"):
    ctx = gate_ctx(tmp_path, "reply in threads", "owner yes on reply",
                   entries=[{"step": "fixer", "role": "fixer", "result": "done", "source": "fixer", "data": {"replies": {"t1": text}}}])
    run.question(ctx, "owner yes on reply", ["yes", "no"])
    return ctx


def test_owner_yes_cannot_publish_replacement_draft_same_head(tmp_path):
    ctx = replying(tmp_path)
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None
    ctx.journal.append({"step": "fixer", "role": "fixer", "result": "done", "source": "fixer", "data": {"replies": {"t1": "other"}}})
    assert run.held_write(ctx, "write") is not None
    assert "other" in ctx.journal[-1]["shows"]


def test_pre_release_answer_without_payload_asks_again_once(tmp_path):
    ctx = replying(tmp_path)
    ctx.journal.append({"step": "owner yes on reply", "result": "yes", "source": "owner", "head": HEAD_A, "commit": HEAD_A})
    assert run.held_write(ctx, "write") is not None and run.held_write(ctx, "write") is not None
    assert asked(ctx) == ["owner yes on reply", "write: approval"]
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None


def test_the_approval_of_a_target_push_records_the_target_head(tmp_path):
    ctx = gate_ctx(tmp_path, "push target")
    ctx.facts.commit = HEAD_B          # the task's own commit: the target's head is HEAD_A
    assert run.held_write(ctx, "write") is not None
    assert (ctx.journal[-1]["commit"], ctx.journal[-1]["payload"]) == (HEAD_A, HEAD_A)


def test_an_answered_approval_keeps_the_recorded_path_valid(tmp_path):
    ctx = gate_ctx(tmp_path, "merge")
    assert valid_under(ctx.flow.scheme, [{"asked": "write: approval"}, {"step": "write: approval", "result": "yes", "source": "owner"}]) is None


@pytest.mark.parametrize("do, ask", [("push target", ""), ("push", "owner yes on push")])
def test_a_stale_approval_yes_of_a_push_asks_again(tmp_path, do, ask):
    ctx = gate_ctx(tmp_path, do, ask)
    assert run.held_write(ctx, "write") is not None
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None
    ctx.facts.head = ctx.facts.commit = HEAD_B
    assert run.held_write(ctx, "write") is not None and asked(ctx) == ["write: approval"] * 2
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None


@pytest.mark.parametrize("do, ask, data", [("reply in threads", "", {"replies": {"t1": "done"}}), ("resolve threads", "", {"replies": {"t1": "done"}}),
                                           ("post review", "owner yes on review", {"draft": {"event": "APPROVE", "body": "ok"}})])
def test_an_approval_yes_does_not_survive_a_moved_head(tmp_path, do, ask, data):
    ctx = gate_ctx(tmp_path, do, ask, entries=[{"step": "fixer", "role": "fixer", "result": "done", "source": "fixer", "data": data}])
    assert run.held_write(ctx, "write") is not None
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None
    ctx.facts.head = HEAD_B          # the same texts over another head
    assert run.approval(ctx, "write") is None
    assert run.held_write(ctx, "write") is None and asked(ctx) == ["write: approval"]      # the write runs once, to say `stale`
    ctx.journal.append({"step": "write", "result": "stale", "head": HEAD_B})
    assert run.held_write(ctx, "write") is not None and asked(ctx) == ["write: approval"] * 2
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None


def test_owner_yes_cannot_split_replacement_parts_same_head(tmp_path):
    split = lambda *titles: {"step": "splitter", "role": "splitter", "result": "split", "source": "splitter",
                             "data": {"tasks": [{"title": title} for title in titles]}}
    ctx = gate_ctx(tmp_path, "split task", "worker: split", entries=[split("one")])
    run.question(ctx, "worker: split", ["yes", "no"])
    said_yes(ctx)
    assert run.held_write(ctx, "write") is None
    ctx.journal.append(split("one", "two"))
    assert run.held_write(ctx, "write") is not None and asked(ctx)[-1] == "write: approval"
    assert "two" in ctx.journal[-1]["shows"]
