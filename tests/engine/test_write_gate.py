"""The write gate (C9-C11, T10, T11): `vataga/engine/writes/gate.py`, `context.py` and their use by `run.py` and `api.py`."""
import ast
import hashlib
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine import test_finding_workflow as findings_flow
from tests.engine import test_run as base
from vataga import shipped
from vataga.engine import agents, api, guard, ports, run, settings, trackers
from vataga.engine.adapters import git as git_adapter
from vataga.engine.decisions import Wait
from vataga.engine.writes import context, gate, ledger, scopes

PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
ENGINE = Path(run.__file__).parent
PR = ports.Pr(4, "open", "h1", "main", "topic", "https://pr", body="Closes #3", requested=("a",))


class Unsure(Exception):
    write = "unknown"


class Writer:
    """Grants everything; holds what it was asked and told."""

    def __init__(self, answer=None):
        self.ops, self.settled, self.answer = [], [], answer

    def admit(self, op, reference):
        self.ops.append((op, reference))
        return self.answer or ledger.Granted(op.id)

    def settle(self, repository, id, outcome, result):
        json.dumps(result)          # a ledger line holds it
        self.settled.append((id, outcome, result))


class Port:
    """Any method of a port: records the call, returns or raises what `results` holds for it."""

    def __init__(self, calls, results):
        self.calls, self.results = calls, results

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            found = self.results.get(name)
            if isinstance(found, BaseException):
                raise found
            return found
        return call


def wrapped(writer, **results):
    calls = []
    results = {"pr": PR, "closing_reference": "Closes #3", **results}
    engine = SimpleNamespace(repository="owner/app", tracker=Port(calls, results), host=Port(calls, results), git=Port(calls, results))
    return gate.protect(engine, writer), calls


def arguments(port, method):
    given = {"tasks": [{"title": "a part", "body": "its text"}], "publish": True, "pr": 4, "number": 3, "labels": ("x",)}
    names = [n for n in inspect.signature(getattr(PORTS[port], method)).parameters if n != "self"]
    return {name: given.get(name, f"<{name}>") for name in names}


def posted(calls, name):
    return [args for called, args, _ in calls if called == name]


# ---- the gate

def test_every_outside_write_is_admitted_and_settled():
    writer = Writer()
    engine, calls = wrapped(writer)
    for port, method in scopes.WRITES:
        getattr(getattr(engine, port), method)(**arguments(port, method))
        assert posted(calls, method) or [c for c in calls if c[0] == method], method
    assert [(op.port, op.method) for op, _ in writer.ops] == list(scopes.WRITES)
    assert [(id, outcome) for id, outcome, _ in writer.settled] == [(op.id, "done") for op, _ in writer.ops]


def test_reads_and_a_local_branch_are_not_admitted():
    writer = Writer()
    engine, calls = wrapped(writer)
    engine.tracker.task(3)
    engine.git.ensure_branch("epic", "main", False)
    assert writer.ops == [] and [c[0] for c in calls] == ["task", "ensure_branch"]


@pytest.mark.parametrize("port, method, argument", [(p, m, spec.body) for (p, m), spec in scopes.WRITES.items() if spec.body])
def test_the_marker_is_posted_in_the_body_and_is_not_in_the_digest(port, method, argument):
    writer = Writer()
    engine, calls = wrapped(writer)
    given = arguments(port, method)
    getattr(getattr(engine, port), method)(*given.values())
    op = writer.ops[0][0]
    marker = f"\n\n<!-- vataga-op:{op.id} -->"
    sent = dict(zip(given, posted(calls, method)[0]))
    if argument == "tasks":
        assert [task["body"] for task in sent["tasks"]] == ["its text" + marker]
        assert given["tasks"][0]["body"] == "its text"          # the caller's list is as it was
    else:
        assert sent[argument] == given[argument] + marker
    assert op.digest == hashlib.sha256(json.dumps(given, sort_keys=True, default=str).encode()).hexdigest()


def test_the_scopes_of_a_merge_name_the_issues_its_body_closes():
    writer = Writer()
    engine, _ = wrapped(writer, pr=ports.Pr(4, "open", "h1", "main", "topic", body="x\ncloses #3\nCloses #31 and see #9"))
    engine.tracker.inner.closing_reference = lambda number: f"Closes #{number}"
    engine.host.merge(4, "h1")
    assert writer.ops[0][0].scopes == ("pr:4", "branch:topic", "branch:main", "merges", "issue:3", "issue:31")


def test_a_merge_of_a_pr_whose_body_the_host_does_not_give_overlaps_everything():
    writer = Writer()
    engine, _ = wrapped(writer, pr=ports.Pr(4, "open", "h1", "main", "topic"))
    engine.host.merge(4, "h1")
    assert writer.ops[0][0].scopes == (scopes.REPOSITORY,)


def test_the_process_adapter_contract_declares_every_field_of_pr():
    """The gate reads the PR's body for the issues a merge closes; a field the contract does not declare, a plugin host has
    no reason to send, and every merge of its PRs then overlaps every write of the repository."""
    from vataga.engine import bridge
    declared = bridge.contracts()[0]["Pr"]["properties"]
    assert set(ports.Pr.__dataclass_fields__) <= set(declared)


@pytest.mark.parametrize("error", [ports.StaleHead("moved"), guard.Forbidden("word"), ValueError("draft"),
                                   ports.RemoteMoved("moved"), ports.PushRefused("no")])
def test_a_confirmed_failure_is_settled_failed_and_raised(error):
    writer = Writer()
    engine, _ = wrapped(writer, comment=error)
    with pytest.raises(type(error)):
        engine.tracker.comment(3, "hello")
    assert writer.settled == [(writer.ops[0][0].id, "failed", None)]


class Moved(ports.RemoteMoved):
    write = None


@pytest.mark.parametrize("error", [Unsure("lost"), RuntimeError("lost"), Moved("lost")])
def test_an_unknown_outcome_leaves_the_operation_open(error):
    writer = Writer()
    engine, _ = wrapped(writer, comment=error)
    with pytest.raises(type(error)):
        engine.tracker.comment(3, "hello")
    assert len(writer.ops) == 1 and writer.settled == []


def test_a_done_operation_returns_its_result_without_a_call(tmp_path):
    writer = gate.LocalWriter(tmp_path)
    engine, calls = wrapped(writer, comment=17, open_pr=PR)
    with context.using("owner/app#3", (0, "", 0), "s::0"):
        first = engine.tracker.comment(3, "hello"), engine.host.open_pr("topic", "main", "title", "body")
    with context.using("owner/app#3", (0, "", 0), "s::0"):
        again = engine.tracker.comment(3, "hello"), engine.host.open_pr("topic", "main", "title", "body")
    assert first == again == (17, PR)
    assert len(posted(calls, "comment")) == len(posted(calls, "open_pr")) == 1


def test_a_merge_of_a_stale_head_goes_through_at_the_new_head_in_the_same_visit(tmp_path):
    engine, calls = wrapped(gate.LocalWriter(tmp_path), merge=ports.StaleHead("moved"))
    with context.using("owner/app#3", (0, "", 0), "merge::0"):
        with pytest.raises(ports.StaleHead):
            engine.host.merge(4, "h1")
    engine.host.inner.results["merge"] = None
    with context.using("owner/app#3", (0, "", 0), "merge::0"):
        engine.host.merge(4, "h2")
    assert [args for args in posted(calls, "merge")] == [(4, "h1"), (4, "h2")]
    assert ledger.open_ops(tmp_path, "owner/app") == []


@pytest.mark.parametrize("answer, error", [(ledger.Held("x is open", ("a",)), gate.WriteHeld), (ledger.Refused("superseded"), gate.WriteRefused)])
def test_a_held_or_refused_write_is_not_called(answer, error):
    engine, calls = wrapped(Writer(answer))
    with pytest.raises(error) as raised:
        engine.tracker.comment(3, "hello")
    assert raised.value.reason == answer.reason and posted(calls, "comment") == []


# ---- the context

def test_outside_using_every_write_is_a_new_taskless_one():
    first, second = context.current(), context.current()
    assert first[:2] == second[:2] == (None, (0, "", 0)) and first[2] != second[2] and len(first[2]) == 32


def test_inside_using_the_ordinals_count_up_and_the_previous_context_comes_back():
    with context.using("r#1", (1, "m", 2), "a::0"):
        assert [context.next_ordinal(), context.next_ordinal()] == [0, 1]
        with context.using("r#2", (0, "", 0), "b::0"):
            assert context.next_ordinal() == 0
        assert context.current() == ("r#1", (1, "m", 2), "a::0") and context.next_ordinal() == 2
    assert context.current()[0] is None


def test_the_generation_source_is_settable_and_none_restores_the_constant():
    context.set_generation_source(lambda reference: (3, reference, 1))
    try:
        assert context.generation_of("r#1") == (3, "r#1", 1)
    finally:
        context.set_generation_source(None)
    assert context.generation_of("r#1") == (0, "", 0)


def test_the_step_of_a_decision_counts_only_the_results_of_its_node_and_token():
    entries = [{"step": "a", "result": "ok"}, {"note": "n"}, {"started": "a"}, {"aborted": "a"}, {"step": "a", "result": "ok", "token": "t"},
               {"step": "b", "result": "ok"}, {"waiting": "a"}]
    assert run.write_step("a", "", entries) == "a::1" and run.write_step("a", "t", entries) == "a:t:1"


def test_the_same_comment_in_two_visits_is_two_operations_both_posted(tmp_path):
    engine, calls = wrapped(gate.LocalWriter(tmp_path), comment=1)
    for entries in ([], [{"step": "say", "result": "ok"}]):
        with context.using("owner/app#3", (0, "", 0), run.write_step("say", "", entries)):
            engine.tracker.comment(3, "hello")
    markers = [args[1] for args in posted(calls, "comment")]
    assert len(markers) == 2 and markers[0] != markers[1]


# ---- run.step

BUILD = base.build


def gated(tmp_path, script=None, writer=None):
    world, agent, engine = BUILD(tmp_path, script or base.SCRIPT)
    # settings of its own: another test of the same process edits a scheme of the ones `test_run` shares
    engine.loaded = settings.load(None, machine_file=base.no_skills_machine(), shipped=shipped.DIR)
    gate.protect(engine, writer or gate.LocalWriter(engine.state))
    return world, agent, engine


def open_ops(engine):
    return ledger.open_ops(engine.state, engine.repository)


def test_a_task_goes_to_done_through_the_gate_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "build", lambda path, script=None, **more: gated(path, script))
    base.test_a_task_goes_from_take_to_done_through_a_no_go_review(tmp_path)
    assert ledger.open_ops(tmp_path / "state", base.REPOSITORY) == []
    assert list((tmp_path / "state" / "writes").glob("*.jsonl"))


def breaks_once(monkeypatch, cls, method, calls):
    real = getattr(cls, method)

    def call(self, *args):
        calls.append(args)
        if len(calls) == 1:
            raise Unsure("the answer was lost")
        return real(self, *args)
    monkeypatch.setattr(cls, method, call)


@pytest.mark.parametrize("cls, method, steps", [(base.Tracker, "set_status", 0), (base.Git, "push", 13)])
def test_a_replayed_write_of_unknown_outcome_waits_and_is_not_sent_again(tmp_path, monkeypatch, cls, method, steps):
    world, agent, engine = gated(tmp_path)
    base.drive(engine, steps)
    calls = []
    breaks_once(monkeypatch, cls, method, calls)
    with pytest.raises(Unsure):
        base.engine_step(engine)
    [op] = [found.op for found in open_ops(engine)]
    base.journal(tmp_path).append({"note": "something else happened", "source": "engine"})
    for _ in range(2):
        outcome = base.engine_step(engine)
        assert outcome.decision == Wait(f"write held: outcome of {op.id} unknown")
    assert len(calls) == 1 and [found.op.id for found in open_ops(engine)] == [op.id]


def test_a_held_write_makes_the_step_wait_with_a_note_the_daemon_retries_on(tmp_path, monkeypatch):
    """The daemon retries a task only while its wait carries a note; a held write leaves one, so the step is tried again at
    the next poll, until the open write of the other task settles: the held task's own facts do not change while it waits."""
    world, agent, engine = gated(tmp_path)
    base.drive(engine, 0)
    calls = []
    breaks_once(monkeypatch, base.Tracker, "set_status", calls)
    with pytest.raises(Unsure):
        base.engine_step(engine)
    [op] = [found.op for found in open_ops(engine)]
    outcome = base.engine_step(engine)
    assert outcome.decision == Wait(f"write held: outcome of {op.id} unknown")
    assert outcome.note == f"write held: outcome of {op.id} unknown"
    assert len(calls) == 1


def test_a_refused_write_makes_the_step_wait_with_one_note_per_reason(tmp_path):
    writer = Writer(ledger.Refused("writer moved to other"))
    world, agent, engine = gated(tmp_path, writer=writer)
    for _ in range(3):
        assert base.engine_step(engine).decision == Wait("write refused: writer moved to other")
    notes = [e["note"] for e in base.journal(tmp_path).read() if "note" in e]
    assert notes == ["write refused: writer moved to other"] and world.statuses == []


def test_a_write_refused_for_a_moved_writer_is_asked_again_and_reaches_the_new_one(tmp_path):
    """A wait with a note is what the daemon retries at its next poll: without one the task rests until the safety pass."""
    writer = Writer(ledger.Refused("writer moved to other"))
    world, agent, engine = gated(tmp_path, writer=writer)
    outcome = base.engine_step(engine)
    assert outcome.note == "write refused: writer moved to other" and outcome.retry
    writer.answer = None                                        # the writer of the updated table grants
    base.engine_step(engine)
    assert world.statuses


def test_a_superseded_write_is_not_asked_again(tmp_path):
    world, agent, engine = gated(tmp_path, writer=Writer(ledger.Refused("superseded by (2, 'alpha', 1)")))
    assert base.engine_step(engine).note == ""


def test_a_step_writes_under_its_reference_and_decision(tmp_path):
    writer = Writer()
    world, agent, engine = gated(tmp_path, writer=writer)
    base.engine_step(engine)
    op, reference = writer.ops[0]
    assert reference == base.TASK.text()
    expected = [reference, [0, "", 0], "take task::0", 0, "tracker", "set_status"]
    assert op.id == hashlib.sha256(json.dumps([base.REPOSITORY, *expected]).encode()).hexdigest()[:32]


def test_writing_the_members_again_keeps_the_ids_of_the_writes_already_made(tmp_path, monkeypatch):
    """A replay skips the members already written: the later ones keep their ordinals."""
    done, broken = set(), {2}

    class Tracker:
        def task(self, number):
            return SimpleNamespace(state="open", status="done" if number in done else "taken")

        def set_status(self, number, event):
            if number in broken:
                broken.discard(number)
                raise gate.WriteHeld("x", ())
            done.add(number)

    writer = Writer()
    engine = gate.protect(SimpleNamespace(repository="r", tracker=Tracker(), host=None, git=None), writer)
    monkeypatch.setattr(run, "epic_members", lambda ctx: (1, 2))
    ctx = SimpleNamespace(tracker=engine.tracker)
    with context.using("r#9", (0, "", 0), "m::0"):
        with pytest.raises(gate.WriteHeld):
            run.write_members(ctx, "done")
    with context.using("r#9", (0, "", 0), "m::0"):
        assert run.write_members(ctx, "done").result == "ok"
    first, second, again = [op.id for op, _ in writer.ops]
    assert first != second == again


class Stopped(gate.WriteHeld):
    """Ends an attempt at a write that wrote nothing, so the replay may send it."""
    write = "none"


class Flaky:
    """A tracker for a replayed step: `fail` holds the calls that raise once, `(method, first argument)`."""

    statuses = {"queue": "Queue"}

    def __init__(self, *fail):
        self.fail, self.state, self.made, self.dependents = list(fail), {}, [], [8, 9]

    def _break(self, method, first):
        for error in self.fail:
            if error[:2] == (method, first):
                self.fail.remove(error)
                raise error[2] if len(error) == 3 else RuntimeError("unread")

    def task(self, number):
        self._break("task", number)
        return SimpleNamespace(state="open", status=self.state.get(number, "taken"))

    def set_status(self, number, event):
        self._break("set_status", number)
        self.state[number] = self.statuses.get(event, event)

    def find_marked(self, marker):
        self._break("find_marked", marker)
        return []

    def create_task(self, title, body, labels):
        self.made.append(title)
        return 100 + len(self.made)

    def split(self, number, tasks):
        return [11, 12]

    def blocking(self, number):
        return list(self.dependents)

    def blockers(self, number):
        return self.state.get(("blockers", number), [])

    def add_blocker(self, number, blocker):
        self._break("add_blocker", number)
        self.state.setdefault(("blockers", number), []).append(blocker)


def attempts(tmp_path, tracker, run_node, between=lambda: None):
    """The node runs twice in the same visit, against the real ledger: the first run is stopped by a held write."""
    engine = gate.protect(SimpleNamespace(repository="r", tracker=tracker, host=None, git=None), gate.LocalWriter(tmp_path))
    ctx = SimpleNamespace(tracker=engine.tracker)
    with context.using("r#9", (0, "", 0), "m::0"):
        with pytest.raises(gate.WriteHeld):
            run_node(ctx)
    between()
    with context.using("r#9", (0, "", 0), "m::0"):
        return run_node(ctx)


def test_a_member_whose_read_failed_does_not_move_the_ids_of_the_later_ones(tmp_path, monkeypatch):
    tracker = Flaky(("task", 1), ("set_status", 3, Stopped("x")))
    monkeypatch.setattr(run, "epic_members", lambda ctx: (1, 2, 3))
    assert attempts(tmp_path, tracker, lambda ctx: run.write_members(ctx, "done")).result == "ok"
    assert [tracker.state[n] for n in (1, 2, 3)] == ["done"] * 3


def test_a_finding_whose_read_failed_does_not_move_the_ids_of_the_later_ones(tmp_path, monkeypatch):
    first = run.ADD_MARKER.format(subject="finding-x", generation=1, index=0)
    tracker = Flaky(("find_marked", first), ("set_status", 102, Stopped("x")))
    monkeypatch.setattr(run, "role_findings", lambda *a: (1, [{"title": "a"}, {"title": "b"}, {"title": "c"}]))

    def node(ctx):
        ctx.args, ctx.subject, ctx.ref = {"from": "triage", "parent": "none"}, None, SimpleNamespace(name=lambda: "finding-x")
        return run.run_add_tasks(ctx, "add")

    done = attempts(tmp_path, tracker, node)
    assert done.result == "ok" and len(tracker.made) == 3


def test_a_split_whose_dependents_changed_keeps_the_ids_of_the_other_writes(tmp_path, monkeypatch):
    tracker = Flaky(("set_status", 12, Stopped("x")))
    monkeypatch.setattr(run, "split_tasks", lambda entries: [{"needs": []}, {"needs": []}])
    monkeypatch.setattr(run.take, "admit_split", lambda *a: None)

    def node(ctx):
        ctx.entries, ctx.task = [], SimpleNamespace(number=5)
        ctx.loaded = SimpleNamespace(repository_value=lambda *a: "done")
        ctx.engine = SimpleNamespace(repository="r")
        return run.run_split(ctx, "split")

    closed = []
    tracker.close = lambda number, reason: closed.append(number)
    tracker.task = lambda number: SimpleNamespace(state="closed" if number in closed else "open", status=tracker.state.get(number))
    attempts(tmp_path, tracker, node, between=lambda: tracker.dependents.remove(8))
    assert tracker.state[12] == "Queue" and closed == [5]


def test_a_replayed_comment_of_unknown_outcome_waits_and_is_not_sent_again(tmp_path):
    tracker = findings_flow.Tracker()
    tracker.tasks[41] = SimpleNamespace(number=41, status="Queue", state="open")
    script = {"orchestrator": [findings_flow.investigate("comment on task", task=41)], "triage": [("confirmed", findings_flow.TRIAGE)]}
    engine, _ = findings_flow.world_of(tmp_path, script, tracker=tracker)
    gate.protect(engine, gate.LocalWriter(engine.state))
    calls = []

    def lost(number, text):
        calls.append(number)
        raise Unsure("the answer was lost")
    tracker.comment = lost
    ref = findings_flow.enter(engine, task=7)
    with pytest.raises(Unsure):
        findings_flow.settle(engine, ref)
    [op] = [found.op for found in open_ops(engine)]
    for _ in range(2):
        assert run.step(engine, ref).decision == Wait(f"write held: outcome of {op.id} unknown")
    assert calls == [41]


# ---- connect and the api

@pytest.mark.parametrize("public", [False, True])
def test_connect_puts_the_gate_on_every_engine_and_the_guard_outside_it(monkeypatch, public):
    tracker, host, git = object(), object(), object()
    monkeypatch.setattr(settings, "require_handed_over", lambda *a: None)
    monkeypatch.setattr(trackers, "connect", lambda *a: (tracker, host))
    monkeypatch.setattr(git_adapter, "connect", lambda *a: git)
    monkeypatch.setattr(agents, "connect", lambda loaded, state=None, repository=None: None)
    engine = run.connect(SimpleNamespace(value=lambda *a: public), "r")
    ports_of = (engine.tracker, engine.host, engine.git)
    if public:
        assert all(isinstance(port, guard.Wrapped) for port in ports_of)
        ports_of = tuple(port.inner for port in ports_of)
    assert all(isinstance(port, gate.Gated) for port in ports_of)
    assert tuple(port.inner for port in ports_of) == (tracker, host, git)


def test_a_held_queue_write_of_the_api_is_answered_409_and_is_taskless():
    writer = Writer(ledger.Held("set_status of no task (abc) is open", ("abc",)))
    engine, _ = wrapped(writer)
    engine.loaded = SimpleNamespace(workflow_value=lambda *a: "task")
    server = SimpleNamespace(daemon=SimpleNamespace(engines=lambda: {"owner/app": engine}))
    ref = base.Ref("owner/app", "task", "3", "")
    status, body = api.set_queue_status(server, {}, {}, ref, "queue")
    assert status == 409 and body == {"error": "write held: set_status of no task (abc) is open"}
    assert writer.ops[0][1] is None


# ---- no broad handler swallows a held or refused write

READ_ONLY = {       # `except Exception` whose `try` surrounds no write, or only calls that answer a held one themselves
    "run.py": {"host_failures"},        # reads what failed on the code host
    "works_on.py": {"_blockers", "task_branches"},
    "epics.py": set(),
    "api.py": {"post_answer_tap",       # an owner's answer: the journal, and `run.step`, which catches both
               "get_settings", "guarded", "version_of", "handle_request"},
}


def names(node):
    if node is None:
        return set()
    if isinstance(node, ast.Tuple):
        return set().union(*(names(one) for one in node.elts))
    return {node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")}


@pytest.mark.parametrize("name", sorted(READ_ONLY))
def test_every_broad_handler_around_a_write_lets_held_and_refused_through(name):
    tree = ast.parse((ENGINE / name).read_text())
    found = []

    def visit(node, function):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node, ast.Try):
            before = set()
            for handler in node.handlers:
                reraises = isinstance(handler.body[-1], ast.Raise) and handler.body[-1].exc is None
                if {"Exception", "BaseException"} & names(handler.type) and function not in READ_ONLY[name] and not reraises \
                        and not {"WriteHeld", "WriteRefused"} <= before:
                    found.append(f"{name}:{handler.lineno} in {function}")
                if isinstance(handler.body[-1], (ast.Raise, ast.Return)):
                    before |= names(handler.type)
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, "")
    assert found == []
