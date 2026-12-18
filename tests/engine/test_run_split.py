"""`split task` (vataga/engine/run.py): the parts enter the queue in order and the work waiting on the task waits on its parts."""
from types import SimpleNamespace

import pytest

from vataga.engine import run
from tests.engine import claude_client
from tests.engine.test_agents import env, run_agent  # noqa: F401  (fixture)


class Tracker:
    def __init__(self, blocking=(), fail=None):
        self.edges = set()          # (blocked, blocker)
        self.status = {}
        self.closed = {}
        self.dependents = list(blocking)
        self.fail = fail            # a write that raises once: ("add_blocker", (number, blocker)) | ("set_status", number) | ("close", number)
        self.created = []
        self.statuses = {"queue": "Queue", "backlog": "Backlog"}      # event -> the tracker's status name

    def split(self, number, tasks):
        if not self.created:
            self.created = [100 + i for i in range(len(tasks))]
        return list(self.created)

    def _maybe_fail(self, key):
        if self.fail == key:
            self.fail = None
            raise RuntimeError("HTTP 500")

    def add_blocker(self, number, blocker):
        self._maybe_fail(("add_blocker", (number, blocker)))
        new = (number, blocker) not in self.edges
        self.edges.add((number, blocker))
        return new

    def blockers(self, number):
        return sorted(b for n, b in self.edges if n == number)

    def blocking(self, number):
        return list(self.dependents)

    def set_status(self, number, event):
        self._maybe_fail(("set_status", number))
        status = self.statuses[event]
        changed = self.status.get(number) != status
        self.status[number] = status
        return changed

    def close(self, number, reason):
        self._maybe_fail(("close", number))
        self.closed[number] = reason
        return True

    def task(self, number):
        return SimpleNamespace(number=number, status=self.status.get(number), state="closed" if number in self.closed else "open",
                               title=f"task {number}", labels=(), updated="", open_blockers=len(self.blockers(number)),
                               blockers_total=len(self.blockers(number)), subtasks=0)

    def queue(self):
        from vataga.engine.ports import QueueEntry
        return [QueueEntry("task", task=self.task(number)) for number in self.status
                if self.status[number] == self.statuses["queue"] and number not in self.closed]

    def epic_tasks(self, id):
        return []


def ctx_for(tracker, tasks, close_reason="completed"):
    entries = [{"result": "split", "data": {"tasks": tasks}}]
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from vataga import shipped
    from vataga.engine import settings
    directory = TemporaryDirectory()
    machine = Path(directory.name) / "machine.toml"
    (machine.parent / "engine.toml").write_text(f'[repositories.r]\nclose_reason = "{close_reason}"\n')
    loaded = settings.load("r", machine, shipped=shipped.DIR)
    return SimpleNamespace(tracker=tracker, entries=entries, task=SimpleNamespace(number=9), loaded=loaded, engine=SimpleNamespace(repository="r"), directory=directory)


def tasks(*needs):
    return [{"title": f"part {i}", "body": "", **({"needs": list(n)} if n is not None else {})} for i, n in enumerate(needs)]


def test_split_parts_get_needs_edges():
    tracker = Tracker()
    assert run.run_split(ctx_for(tracker, tasks(None, [0], [0, 1])), "split task").result == "ok"
    assert tracker.edges == {(101, 100), (102, 100), (102, 101)}


def test_split_part_is_blocked_by_the_open_task_it_names_after():
    tracker = Tracker()
    parts = tasks(None, [0], None)
    parts[0]["after"], parts[2]["after"] = [5], [5, 6]
    assert run.run_split(ctx_for(tracker, parts), "split task").result == "ok"
    assert tracker.edges == {(101, 100), (100, 5), (102, 5), (102, 6)}


@pytest.mark.parametrize("existing", [False, True])
def test_split_accepts_a_named_blocker_that_has_closed(existing):
    class OpenBlockersTracker(Tracker):
        def blockers(self, number):
            return [b for b in super().blockers(number) if b not in self.closed]

    tracker = OpenBlockersTracker()
    tracker.closed[5] = "completed"
    if existing:
        tracker.edges.add((100, 5))
    parts = tasks(None)
    parts[0]["after"] = [5]
    assert run.run_split(ctx_for(tracker, parts), "split task").result == "ok"
    assert (100, 5) in tracker.edges
    assert 9 in tracker.closed


def test_split_keeps_parent_open_if_open_blocker_is_not_read_back():
    class LostEdgeTracker(Tracker):
        def add_blocker(self, number, blocker):
            return True

    tracker = LostEdgeTracker()
    parts = tasks(None)
    parts[0]["after"] = [5]
    result = run.run_split(ctx_for(tracker, parts), "split task")
    assert result.result == "partial"
    assert 9 not in tracker.closed


def test_split_moves_dependents_to_parts():
    tracker = Tracker(blocking=[40, 41])
    run.run_split(ctx_for(tracker, tasks(None, [0])), "split task")
    assert tracker.edges == {(101, 100), (40, 100), (40, 101), (41, 100), (41, 101)}


def test_split_parts_queued_or_held():
    tracker = Tracker()
    run.run_split(ctx_for(tracker, tasks(None, [0], None)), "split task")
    assert tracker.status == {100: "Queue", 101: "Queue", 102: "Queue"}      # a part held by its needs waits in the queue, not in the backlog the owner unqueues to


def test_split_closes_parent_with_parts():
    tracker = Tracker()
    run.run_split(ctx_for(tracker, tasks(None, [0])), "split task")
    assert tracker.closed == {9: "completed"}


def test_split_partial_is_retried():
    tracker = Tracker(blocking=[40], fail=("add_blocker", (40, 101)))
    ctx = ctx_for(tracker, tasks(None, [0]))
    first = run.run_split(ctx, "split task")
    assert first.result == "partial" and first.data["failed"][0]["reason"] == "HTTP 500"
    assert tracker.closed == {}                 # the parent stays open until every part is written
    assert run.run_split(ctx, "split task").result == "ok"
    assert (40, 101) in tracker.edges and tracker.closed == {9: "completed"}


def test_split_without_needs_runs_parts_in_parallel():
    tracker = Tracker()
    run.run_split(ctx_for(tracker, tasks(None, None, None)), "split task")
    assert tracker.edges == set()
    assert set(tracker.status.values()) == {"Queue"}


def test_split_ignores_needs_that_name_no_part():
    tracker = Tracker()
    run.run_split(ctx_for(tracker, tasks([5], [1], [-1])), "split task")
    assert tracker.edges == set()


def github_sandbox():
    """The real GitHub adapter over a fake HTTP layer. Issue #162 (open) is the recorded answer of api.github.com. The
    fake answers `PATCH /repos/{repo}/issues/{n}` as GitHub does: HTTP 422 for a `state_reason` other than `completed`
    or `not_planned`. That 422 body is the documented GitHub answer, NOT recorded: recording it needs a write to the
    sandbox repository, which this task does not do."""
    from tests.engine.test_github_adapter import REPO, Replay, url
    from vataga.adapters.github.issues_transport import Transport
    from vataga.engine.adapters import github

    def patch(body):
        if body.get("state_reason") not in ("completed", "not_planned"):
            return 422, {"message": "Validation Failed", "errors": [{"resource": "Issue", "code": "invalid", "field": "state_reason"}],
                         "status": "422"}
        return 200, {"number": 162, "state": "closed", "state_reason": body["state_reason"]}

    replay = Replay({("PATCH", url("/issues/162")): (200, patch)})
    return github.GitHubTracker(REPO, Transport(lambda: "t0ken", replay), {}, "status/"), replay


class OnGitHub(Tracker):
    """The split's other calls come from the in-memory tracker; `close` goes through the real GitHub adapter."""

    def __init__(self):
        super().__init__()
        self.github, self.replay = github_sandbox()

    def close(self, number, reason):
        self.github.close(162, reason)
        return super().close(number, reason)


def patches(tracker):
    return [w for w in tracker.replay.writes if w[0] == "PATCH"]       # the call: PATCH /repos/{repo}/issues/162


def test_split_closes_with_the_setting_and_says_the_split_in_the_note():
    tracker = OnGitHub()
    done = run.run_split(ctx_for(tracker, tasks(None, [0])), "split task")
    assert done.result == "ok" and "split into #100, #101" in done.note
    assert [w[2] for w in patches(tracker)] == [{"state": "closed", "state_reason": "completed"}]      # one PATCH, no retry


def test_split_closes_with_the_close_reason_of_the_settings():
    tracker = OnGitHub()
    run.run_split(ctx_for(tracker, tasks(None), close_reason="not_planned"), "split task")
    assert [w[2]["state_reason"] for w in patches(tracker)] == ["not_planned"]


def test_github_refuses_free_text_before_the_request():
    tracker, replay = github_sandbox()
    with pytest.raises(Exception):
        tracker.close(162, "split into #100, #101")
    assert [w for w in replay.writes if w[0] == "PATCH"] == []


def test_a_part_keeps_its_result_as_the_first_body_line():
    entries = [{"result": "split", "source": "role", "step": "splitter", "data": {"tasks": [
        {"title": "a", "body": "Do a.", "result": "a works"}, {"title": "b", "body": "", "result": "b works", "needs": [0]}]}}]
    assert run.split_tasks(entries) == [{"title": "a", "body": "Result: a works\n\nDo a.", "needs": []},
                                        {"title": "b", "body": "Result: b works", "needs": [0]}]


def test_a_part_keeps_the_open_tasks_it_waits_for():
    entries = [{"result": "split", "data": {"tasks": [{"title": "a", "after": [5, True, "x"]}, {"title": "b"}]}}]
    assert run.split_tasks(entries) == [{"title": "a", "body": "", "needs": [], "after": [5]}, {"title": "b", "body": "", "needs": []}]


def test_task_local_still_splits_from_the_workers_list():
    entries = [{"result": "split", "data": {"tasks": ["a", {"title": "b", "body": "B", "needs": [0]}]}}]
    assert run.split_tasks(entries) == [{"title": "a", "body": "", "needs": []}, {"title": "b", "body": "B", "needs": [0]}]


def real_ctx(tmp_path, tracker, order, mode="order"):
    from vataga import shipped
    from vataga.engine import settings
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    engine = tmp_path / "engine.toml"
    engine.write_text(f'[queue]\ntake = "{mode}"\norder = {order!r}\n')
    ctx = ctx_for(tracker, tasks(None, [0]))
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    return ctx, engine, machine


def assert_split_queue_after_close(machine, tracker):
    from vataga import shipped
    from vataga.engine import queue_tree, settings, take

    current = settings.load("r", machine, shipped=shipped.DIR)
    if take.mode(current, "r") == take.ORDER:
        entries, _ = take.named(current, "r", tracker)
    else:
        entries = tracker.queue()
    assert {entry.task.number for entry in entries} == {40, 100, 101}
    assert tracker.closed == {9: "completed"}
    tree = queue_tree.build(entries, {}, None, 0)
    for number in queue_tree.blockers_due(tree):
        tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
    assert queue_tree.ordered(tree)[0] == [100, 101, 40]
    assert queue_tree.free(tree, 100)
    assert not queue_tree.free(tree, 101)
    assert not queue_tree.free(tree, 40)
    assert tracker.blockers(40) == [100, 101]


def test_status_split_keeps_source_open_when_queue_listing_omits_part(tmp_path):
    tracker = Tracker()
    ctx, _, _ = real_ctx(tmp_path, tracker, [], "status")
    queue = tracker.queue
    tracker.queue = lambda: [entry for entry in queue() if entry.task.number != 101]
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


@pytest.mark.parametrize("subtasks", [1, None])
def test_order_split_keeps_source_open_when_part_is_an_epic(tmp_path, subtasks):
    tracker = Tracker()
    ctx, _, _ = real_ctx(tmp_path, tracker, ["r#9", "r#100", "r#101"])
    task = tracker.task

    def with_subtasks(number):
        row = task(number)
        if number == 101:
            row.subtasks = subtasks
        return row

    tracker.task = with_subtasks
    tracker.epic_tasks = lambda id: [200] if id == "101" else []
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert not tracker.closed


def test_order_split_admits_parts_before_closing(tmp_path):
    from vataga.engine import settings, take
    from vataga import shipped
    tracker = Tracker(blocking=[40])
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["other#100", "r#9", "r#101", "r#20"])
    assert run.run_split(ctx, "split task").result == "ok"
    current = settings.load("r", machine, shipped=shipped.DIR)
    assert current.value("queue.order") == ["other#100", "r#9", "r#100", "r#101", "r#20"]
    entries, _ = take.named(current, "r", tracker)
    assert [entry.task.number for entry in entries] == [100, 101, 20]
    assert tracker.blockers(101) == [100]
    assert tracker.blockers(40) == [100, 101]


def test_order_split_without_anchor_stays_open(tmp_path):
    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#20"])
    result = run.run_split(ctx, "split task")
    assert result.result == "partial" and result.data["tasks"] == [100, 101]
    assert not tracker.closed
    assert "r#100" not in engine.read_text()


def test_split_uses_current_mode_not_context_snapshot(tmp_path):
    tracker = Tracker(blocking=[40])
    tracker.status[40] = "Queue"
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9", "r#40"], "status")
    engine.write_text('[queue]\ntake = "order"\norder = ["r#9", "r#40"]\n')
    assert run.run_split(ctx, "split task").result == "ok"
    assert 'r#100' in engine.read_text()
    assert_split_queue_after_close(machine, tracker)


def test_order_retry_after_failed_close_does_not_duplicate_parts(tmp_path):
    tracker = Tracker(fail=("close", 9))
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9"])
    assert run.run_split(ctx, "split task").result == "partial"
    assert run.run_split(ctx, "split task").result == "ok"
    from vataga import shipped
    from vataga.engine import settings
    assert settings.load("r", machine, shipped=shipped.DIR).value("queue.order") == ["r#9", "r#100", "r#101"]


def test_split_status_mode_keeps_machine_file_unchanged(tmp_path):
    tracker = Tracker(blocking=[40])
    tracker.status[40] = "Queue"
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9"], "order")
    engine.write_text('[queue]\ntake = "status"\norder = ["r#9"]\n')
    before = engine.read_bytes()
    assert run.run_split(ctx, "split task").result == "ok"
    assert engine.read_bytes() == before
    assert_split_queue_after_close(machine, tracker)


def test_split_retries_fresh_order_when_machine_file_changes(tmp_path, monkeypatch):
    from vataga.engine import machine_file
    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9"])
    transaction = machine_file.transaction
    def concurrent(path, digest, build, after=None):
        monkeypatch.setattr(machine_file, "transaction", transaction)
        engine.write_text('[queue]\ntake = "order"\norder = ["r#20", "r#9"]\n')
        return transaction(path, digest, build, after)
    monkeypatch.setattr(machine_file, "transaction", concurrent)
    assert run.run_split(ctx, "split task").result == "ok"
    from vataga import shipped
    from vataga.engine import settings
    assert settings.load("r", machine, shipped=shipped.DIR).value("queue.order") == ["r#20", "r#9", "r#100", "r#101"]


def test_split_does_not_close_if_anchor_disappears_after_write(tmp_path, monkeypatch):
    from vataga.engine import machine_file
    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9"])
    transaction = machine_file.transaction
    def concurrent(path, digest, build, after=None):
        result = transaction(path, digest, build, after)
        engine.write_text('[queue]\ntake = "order"\norder = ["r#100", "r#101"]\n')
        return result
    monkeypatch.setattr(machine_file, "transaction", concurrent)
    assert run.run_split(ctx, "split task").result == "partial"
    assert not tracker.closed


@pytest.mark.parametrize("remaining", [[], ["r#100"], ["r#101"]])
def test_split_keeps_source_open_if_part_references_disappear_under_parent(tmp_path, monkeypatch, remaining):
    from vataga.engine import machine_file

    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id="50", state="open") if str(id) == "50" else None
    tracker.epic_members = lambda id: [tracker.task(number) for number in (9, 100, 101)]
    ctx, engine, _ = real_ctx(tmp_path, tracker, ["r#epic-50"])
    transaction = machine_file.transaction

    def concurrent(path, digest, build, after=None):
        result = transaction(path, digest, build, after)
        engine.write_text(f'[queue]\ntake = "order"\norder = {["r#epic-50", *remaining]!r}\n')
        return result

    monkeypatch.setattr(machine_file, "transaction", concurrent)
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


def test_split_respects_project_override_from_config_repo(tmp_path):
    from vataga import shipped
    from vataga.engine import settings
    tracker = Tracker(blocking=[40])
    tracker.status[40] = "Queue"
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9", "r#40"], "status")
    repo = tmp_path / "config"
    (repo / "engine").mkdir(parents=True)
    (repo / "engine" / "r.toml").write_text('[repositories.r]\nqueue_take = "order"\n')
    machine.write_text(f'config_repo = "{repo}"\n')
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    assert run.run_split(ctx, "split task").result == "ok"
    assert 'r#100' in engine.read_text()
    assert_split_queue_after_close(machine, tracker)


def test_split_uses_direct_open_parent_as_anchor(tmp_path):
    from vataga import shipped
    from vataga.engine import settings, take
    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id="50", state="open", title="epic", updated="") if str(id) == "50" else None
    tracker.epic_members = lambda id: [tracker.task(9)]
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#epic-50"])
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    assert run.run_split(ctx, "split task").result == "ok"
    current = settings.load("r", machine, shipped=shipped.DIR)
    assert current.value("queue.order") == ["r#epic-50", "r#100", "r#101"]
    entries, unresolved = take.named(current, "r", tracker)
    assert [entry.kind for entry in entries] == ["epic", "task", "task"]
    assert not unresolved
    from vataga.engine import queue_tree
    tree = queue_tree.build(entries, {"50": tracker.epic_members("50")}, None, 0)
    for number in queue_tree.blockers_due(tree):
        tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
    assert queue_tree.ordered(tree)[0] == [100, 101]
    assert queue_tree.free(tree, 100) and not queue_tree.free(tree, 101)


def test_split_rejects_parent_that_does_not_directly_contain_source(tmp_path):
    from vataga import shipped
    from vataga.engine import settings
    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id="50", state="open")
    tracker.epic_members = lambda id: [tracker.task(8)]
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#epic-50"])
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    assert run.run_split(ctx, "split task").result == "partial"
    assert not tracker.closed


def test_runner_refuses_order_write(tmp_path):
    from vataga import shipped
    from vataga.engine import settings
    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, [], "status")
    engine.write_text('[hub]\nurl = "https://hub.example"\n')
    (tmp_path / "fleet.toml").write_text('[queue]\ntake = "order"\norder = ["r#9"]\n')
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    before = engine.read_bytes()
    assert run.run_split(ctx, "split task").result == "partial"
    assert not tracker.closed and engine.read_bytes() == before


def test_admitted_parts_are_in_the_queue_tree_and_hold_dependents(tmp_path):
    from vataga import shipped
    from vataga.engine import queue_tree, settings, take
    tracker = Tracker(blocking=[40])
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9", "r#40"])
    assert run.run_split(ctx, "split task").result == "ok"
    loaded = settings.load("r", machine, shipped=shipped.DIR)
    entries, _ = take.named(loaded, "r", tracker)
    tree = queue_tree.build(entries, {}, None, 0)
    for number in queue_tree.blockers_due(tree):
        tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
    assert queue_tree.ordered(tree)[0] == [100, 101, 40]
    assert queue_tree.free(tree, 100)
    assert not queue_tree.free(tree, 101)
    assert not queue_tree.free(tree, 40)


def test_split_accepts_an_epic_named_by_its_plain_reference(tmp_path):
    tracker = Tracker()
    task = tracker.task
    tracker.task = lambda number: None if number == 50 else task(number)
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id="50", state="open") if str(id) == "50" else None
    tracker.epic_members = lambda id: [task(9)]
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#50"])
    assert run.run_split(ctx, "split task").result == "ok"
    assert 'r#100' in engine.read_text()


def test_status_split_keeps_source_open_if_a_part_leaves_the_queue(tmp_path, monkeypatch):
    from vataga.engine import machine_file
    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, ["r#9"], "status")
    read = machine_file.read
    calls = 0

    def changed(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            tracker.status[101] = "Backlog"
        return read(path)

    monkeypatch.setattr(machine_file, "read", changed)
    assert run.run_split(ctx, "split task").result == "partial"
    assert not tracker.closed


def test_split_accepts_plain_parent_also_exposed_as_task(tmp_path):
    from vataga import shipped
    from vataga.engine import queue_tree, settings, take

    tracker = Tracker()
    task = tracker.task

    def task_with_parent(number):
        row = task(number)
        if number == 50:
            row.subtasks = 1
        return row

    tracker.task = task_with_parent
    tracker.epic_of = lambda number: "50"
    tracker.epic_members = lambda id: [tracker.task(9)]
    ctx, _, machine = real_ctx(tmp_path, tracker, ["r#50"])
    assert run.run_split(ctx, "split task").result == "ok"
    loaded = settings.load("r", machine, shipped=shipped.DIR)
    assert loaded.value("queue.order") == ["r#50", "r#100", "r#101"]
    entries, _ = take.named(loaded, "r", tracker)
    tree = queue_tree.build(entries[1:], {}, None, 0)
    for number in queue_tree.blockers_due(tree):
        tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
    assert queue_tree.ordered(tree)[0] == [100, 101]
    assert not queue_tree.free(tree, 101)


def test_status_split_does_not_count_parts_only_under_source_epic(tmp_path):
    from vataga.engine.ports import QueueEntry

    tracker = Tracker()
    queue = tracker.queue
    tracker.queue = lambda: [QueueEntry("epic", epic=SimpleNamespace(id="9", state="open"))] + [
        entry for entry in queue() if entry.task.number != 101]
    tracker.epic_members = lambda id: [tracker.task(100), tracker.task(101)]
    ctx, _, _ = real_ctx(tmp_path, tracker, [], "status")
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


def test_split_inserts_task_reference_before_colliding_epic_reference(tmp_path):
    from vataga import shipped
    from vataga.engine import settings, take

    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id=str(id), state="open") if str(id) in ("50", "100") else None
    tracker.epic_members = lambda id: [tracker.task(number) for number in (9, 100, 101)] if str(id) == "50" else []
    ctx, _, machine = real_ctx(tmp_path, tracker, ["r#epic-50", "r#epic-100", "r#101"])
    assert run.run_split(ctx, "split task").result == "ok"
    current = settings.load("r", machine, shipped=shipped.DIR)
    assert current.value("queue.order") == ["r#epic-50", "r#100", "r#epic-100", "r#101"]
    entries, _ = take.named(current, "r", tracker)
    assert [(entry.kind, entry.task.number if entry.kind == "task" else entry.epic.id) for entry in entries] == [
        ("epic", "50"), ("task", 100), ("task", 101)]


def test_split_rejects_epic_reference_replacing_part_on_final_read(tmp_path, monkeypatch):
    from vataga.engine import machine_file

    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id=str(id), state="open") if str(id) == "50" else None
    tracker.epic_members = lambda id: [tracker.task(number) for number in (9, 100, 101)] if str(id) == "50" else []
    ctx, engine, _ = real_ctx(tmp_path, tracker, ["r#epic-50"])
    transaction = machine_file.transaction

    def concurrent(path, digest, build, after=None):
        result = transaction(path, digest, build, after)
        engine.write_text('[queue]\ntake = "order"\norder = ["r#epic-50", "r#epic-100", "r#101"]\n')
        return result

    monkeypatch.setattr(machine_file, "transaction", concurrent)
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


def test_split_rejects_earlier_epic_shadowing_part_reference(tmp_path):
    tracker = Tracker()
    tracker.epic_of = lambda number: "50"
    tracker.epic = lambda id: SimpleNamespace(id=str(id), state="open") if str(id) == "50" else None
    tracker.epic_members = lambda id: [tracker.task(number) for number in (9, 100, 101)] if str(id) == "50" else []
    ctx, _, _ = real_ctx(tmp_path, tracker, ["r#epic-100", "r#epic-50", "r#101"])
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert not tracker.closed


def test_status_split_rejects_queue_authority_change(tmp_path, monkeypatch):
    from vataga.engine import machine_file

    tracker = Tracker()
    ctx, engine, _ = real_ctx(tmp_path, tracker, [], "status")
    (tmp_path / "fleet.toml").write_text('[queue]\ntake = "status"\norder = []\n')
    read = machine_file.read
    calls = 0

    def changed(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            engine.write_text('[hub]\nurl = "https://hub.example"\n')
        return read(path)

    monkeypatch.setattr(machine_file, "read", changed)
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


@pytest.mark.parametrize("mode", ["status", "order"])
def test_split_rejects_change_between_hub_urls(tmp_path, monkeypatch, mode):
    from vataga import shipped
    from vataga.engine import machine_file, settings

    tracker = Tracker()
    ctx, engine, machine = real_ctx(tmp_path, tracker, [], mode)
    engine.write_text('[hub]\nurl = "https://first.example"\n')
    (tmp_path / "fleet.toml").write_text(
        f'[queue]\ntake = "{mode}"\norder = ["r#9", "r#100", "r#101"]\n')
    ctx.loaded = settings.load("r", machine, shipped=shipped.DIR)
    read = machine_file.read
    calls = 0

    def changed(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            engine.write_text('[hub]\nurl = "https://second.example"\n')
        return read(path)

    monkeypatch.setattr(machine_file, "read", changed)
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


def test_order_split_rejects_anchor_closed_during_final_selection(tmp_path, monkeypatch):
    from vataga.engine import machine_file

    tracker = Tracker()
    ctx, _, _ = real_ctx(tmp_path, tracker, ["r#9", "r#100", "r#101"])
    read = machine_file.read
    task = tracker.task
    final = False
    source_row = task(9)

    def snapshot(path):
        nonlocal final
        text = read(path)
        if final is False and tracker.status.get(101) == "Queue":
            snapshot.calls += 1
            final = snapshot.calls == 2
        return text

    snapshot.calls = 0

    def changing_task(number):
        if number == 9:
            return source_row
        if final and number == 100:
            source_row.state = "closed"
        return task(number)

    monkeypatch.setattr(machine_file, "read", snapshot)
    tracker.task = changing_task
    result = run.run_split(ctx, "split task")
    assert result.result == "partial"
    assert result.data["tasks"] == [100, 101]
    assert not tracker.closed


def test_splitter_session_label_is_splitter(env, monkeypatch):
    tmp_path, folder = env
    (tmp_path / "client.toml").write_text(claude_client.install(tmp_path, monkeypatch, {"verdict": "refuse", "data": {}}))
    _, argv = run_agent(tmp_path, folder, "", "splitter", "claude:sonnet")
    assert argv[argv.index("--name") + 1] == "splitter"


class LabelTracker(Tracker):
    """A tracker whose `split` takes `labels` and raises `MissingLabels` for the ones in `lacks`."""

    def __init__(self, lacks=(), **kwargs):
        super().__init__(**kwargs)
        self.lacks, self.calls = set(lacks), []

    def split(self, number, tasks):
        from vataga.engine.ports import MissingLabels
        self.calls.append(tasks)
        if absent := sorted({name for task in tasks for name in task.get("labels", []) if name in self.lacks}):
            raise MissingLabels(absent)
        return super().split(number, tasks)


def sized(*sizes):
    return [{"title": f"part {i}", "body": "", **({"size": size} if size else {})} for i, size in enumerate(sizes)]


def test_split_part_gets_size_label():
    tracker = LabelTracker()
    assert run.run_split(ctx_for(tracker, sized("s", "l", None)), "split task").result == "ok"
    assert [task.get("labels") for task in tracker.calls[0]] == [["size/s"], ["size/l"], None]


def test_split_without_size_unchanged():
    tracker = LabelTracker()
    run.run_split(ctx_for(tracker, tasks(None, [0])), "split task")
    assert all("labels" not in task for task in tracker.calls[0])


def test_missing_labels_part_made_without_and_notice(monkeypatch):
    tracker = LabelTracker(lacks={"size/l"})
    said = []
    monkeypatch.setattr(run, "notice", lambda ctx, text: said.append(text))
    ctx = ctx_for(tracker, sized("s", "l"))
    result = run.run_split(ctx, "split task")
    assert result.result == "ok" and result.data["unlabelled"] == ["part 1"]
    assert said == ["size labels missing in r: size/l"]
    assert [task.get("labels") for task in tracker.calls[-1]] == [["size/s"], None]


def test_split_unknown_size_key_is_made_without_labels():
    tracker = LabelTracker()
    run.run_split(ctx_for(tracker, sized("xxl")), "split task")
    assert "labels" not in tracker.calls[0][0]


def test_size_label_that_is_not_a_non_empty_string_is_not_sent():
    sizes = {"s": "", "m": 5, "l": "size/l"}
    ctx = SimpleNamespace(
        loaded=SimpleNamespace(repository_value=lambda repository, key: sizes),
        engine=SimpleNamespace(repository="demo"), task=SimpleNamespace(number=1),
        tracker=SimpleNamespace(split=lambda number, tasks: tasks))
    sent, _ = run.split_with_sizes(ctx, [{"title": "a", "size": "s"}, {"title": "b", "size": "m"}, {"title": "c", "size": "l"}])
    assert [one.get("labels") for one in sent] == [None, None, ["size/l"]]
