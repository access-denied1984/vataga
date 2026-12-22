"""The table of outside writes (C9, T11): `vataga/engine/writes/scopes.py`."""
import hashlib
import inspect
import json

import pytest

from vataga.engine import ports
from vataga.engine.writes import ledger, scopes

PORTS = {"tracker": ports.Tracker, "host": ports.CodeHost, "git": ports.Git}
GENERATION = (1, "alpha", 2)


class Resolve:
    """The reads an operation's scopes need, over fixed values; `asked` holds every call."""

    def __init__(self, closes=(7, 8), failing=()):
        self.closed, self.failing, self.asked = list(closes), set(failing), []

    def _answer(self, name, argument, value):
        self.asked.append((name, argument))
        if name in self.failing:
            raise RuntimeError(f"{name} failed")
        return value

    def branch_of(self, folder):
        return self._answer("branch_of", folder, "topic")

    def head_of(self, folder):
        return self._answer("head_of", folder, "sha-head")

    def commit_of(self, ref):
        return self._answer("commit_of", ref, f"commit-of-{ref}")

    def pr_branches(self, pr):
        return self._answer("pr_branches", pr, ("topic", "main"))

    def closes(self, pr):
        return self._answer("closes", pr, self.closed)

    def last_event(self, number):
        return self._answer("last_event", number, f"event-{number}")


def op(port, method, args, resolve=None, repository="owner/app", reference="owner/app#1", step="build:t:1", ordinal=0,
       generation=GENERATION):
    return scopes.op_of(repository, reference, step, ordinal, port, method, args, generation, resolve or Resolve())


DRAFT = {"verdict": "approve", "body": "the review text", "comments": []}
TASKS = [{"title": "a part", "body": "its text"}]
MARK = "<mark>"     # stands for the marker of the operation's own id

# (port, method, args, scopes, detail, the argument that carries the marker)
ROWS = [
    ("tracker", "set_status", {"number": 3, "event": "ready"}, ("issue:3",), {"number": 3, "before_event": "event-3"}, None),
    ("tracker", "close", {"number": 3, "reason": "completed"}, ("issue:3",), {"number": 3, "before_event": "event-3"}, None),
    ("tracker", "set_epic_status", {"id": "5", "event": "ready"}, ("epic:5", "issue:5"), {"id": "5"}, None),
    ("tracker", "close_epic", {"id": "5", "reason": "completed"}, ("epic:5", "issue:5"), {"id": "5"}, None),
    ("tracker", "comment", {"number": 3, "text": "hello"}, ("issue:3",), {"number": 3, "marker": MARK}, "text"),
    ("tracker", "add_blocker", {"number": 3, "blocker": 4}, ("issue:3", "issue:4"), {"number": 3, "before_event": "event-3"}, None),
    ("tracker", "attach", {"parent": "5", "child": 4}, ("issue:5", "issue:4"), {"child": 4, "before_event": "event-4"}, None),
    ("tracker", "split", {"number": 3, "tasks": TASKS}, ("issue:3", "new-issues"), {"number": 3, "marker": MARK, "parts": [0]}, "tasks"),
    ("tracker", "create_task", {"title": "a title", "body": "a text", "labels": ("bug",)}, ("new-issues",), {"marker": MARK}, "body"),
    ("host", "open_pr", {"branch": "topic", "base": "main", "title": "a title", "body": "a text"}, ("branch:topic",),
     {"branch": "topic", "marker": MARK}, "body"),
    ("host", "edit_pr", {"pr": 9, "body": "a text"}, ("pr:9",), {"pr": 9, "marker": MARK}, "body"),
    ("host", "close_pr", {"pr": 9, "note": "a text"}, ("pr:9",), {"pr": 9}, None),
    ("host", "retarget", {"pr": 9, "base": "next"}, ("pr:9", "branch:main", "branch:next"), {"pr": 9}, None),
    ("host", "post_review", {"pr": 9, "head": "sha-head", "draft": DRAFT, "marker": "own"}, ("pr:9",), {"pr": 9, "marker": "own"}, None),
    ("host", "reply", {"pr": 9, "thread_id": "th", "body": "a text", "marker": "own"}, ("pr:9",),
     {"pr": 9, "thread": "th", "marker": "own"}, None),
    ("host", "resolve", {"pr": 9, "thread_id": "th"}, ("pr:9",), {"pr": 9, "thread": "th"}, None),
    ("host", "merge", {"pr": 9, "head": "sha-head"}, ("pr:9", "branch:topic", "branch:main", "merges", "issue:7", "issue:8"),
     {"pr": 9, "head": "sha-head"}, None),
    ("git", "push", {"folder": "/w", "expected_remote_head": None}, ("branch:topic",), {"branch": "topic", "sha": "sha-head"}, None),
    ("git", "push_branch", {"name": "epic-5", "source": "sha-s", "expected": None}, ("branch:epic-5",),
     {"branch": "epic-5", "sha": "sha-s"}, None),
    ("git", "ensure_branch", {"name": "epic-5", "start": "sha-s", "publish": True}, ("branch:epic-5",),
     {"branch": "epic-5", "sha": "commit-of-sha-s"}, None),
    ("git", "push_merge", {"target": "main", "expected": "sha-o", "new": "sha-n"}, ("branch:main", "merges"),
     {"branch": "main", "sha": "sha-n"}, None),
]


def public(protocol):
    return {name for name, value in vars(protocol).items() if not name.startswith("_") and callable(value)}


def test_every_port_method_is_read_or_write():
    reads = {(port, method) for port, methods in scopes.READS.items() for method in methods}
    writes = set(scopes.WRITES)
    assert not reads & writes
    assert reads | writes == {(port, method) for port, protocol in PORTS.items() for method in public(protocol)}


def test_the_rows_below_cover_every_write():
    assert sorted((row[0], row[1]) for row in ROWS) == sorted(scopes.WRITES)


@pytest.mark.parametrize("port, method, args, tokens, detail, body", ROWS, ids=[f"{r[0]}.{r[1]}" for r in ROWS])
def test_row(port, method, args, tokens, detail, body):
    assert list(args) == list(inspect.signature(getattr(PORTS[port], method)).parameters)[1:]
    made = op(port, method, args)
    assert (made.port, made.method, made.repository, made.generation) == (port, method, "owner/app", GENERATION)
    assert made.scopes == tokens
    assert made.detail == {key: f"vataga-op:{made.id}" if value == MARK else value for key, value in detail.items()}
    assert scopes.WRITES[(port, method)].body == body


@pytest.mark.parametrize("port, method, args", [(r[0], r[1], r[2]) for r in ROWS], ids=[f"{r[0]}.{r[1]}" for r in ROWS])
def test_detail_holds_no_text(port, method, args):
    detail = op(port, method, args).detail
    assert not set(detail) & {"body", "text", "title", "draft"}
    for text in ("hello", "a text", "its text", "a title", "a part", "the review text"):
        assert text not in json.dumps(detail)


def test_the_parts_of_a_split_with_a_repeated_title_name_the_same_issue():
    tasks = [{"title": title, "body": ""} for title in ("a", "b", "a", "c")]
    assert op("tracker", "split", {"number": 3, "tasks": tasks}).detail["parts"] == [0, 1, 0, 2]


def test_attach_reads_the_childs_last_event():
    resolve = Resolve()
    op("tracker", "attach", {"parent": 5, "child": 4}, resolve)
    assert resolve.asked == [("last_event", 4)]


def test_a_tracker_without_an_event_read_leaves_before_event_none():
    class Silent(Resolve):
        def last_event(self, number):
            return None

    assert op("tracker", "close", {"number": 3, "reason": "completed"}, Silent()).detail == {"number": 3, "before_event": None}


def test_a_start_that_cannot_be_resolved_stays_as_given_and_narrows_nothing():
    found = op("git", "ensure_branch", {"name": "epic-5", "start": "origin/main", "publish": True}, Resolve(failing=("commit_of",)))
    assert (found.scopes, found.detail) == (("branch:epic-5",), {"branch": "epic-5", "sha": "origin/main"})


def test_retarget_onto_the_base_it_has_names_the_branch_once():
    assert op("host", "retarget", {"pr": 9, "base": "main"}).scopes == ("pr:9", "branch:main")


def test_a_local_epic_branch_is_no_outside_write():
    resolve = Resolve()
    assert op("git", "ensure_branch", {"name": "epic-5", "start": "sha-s", "publish": False}, resolve) is None
    assert not resolve.asked


def test_a_read_is_no_outside_write():
    for port, methods in scopes.READS.items():
        for method in methods:
            assert op(port, method, {}) is None


def test_an_unknown_method_is_an_error_not_a_read():
    with pytest.raises(KeyError):
        op("host", "delete_branch", {})


@pytest.mark.parametrize("failing, port, method, args", [
    ("pr_branches", "host", "retarget", {"pr": 9, "base": "next"}),
    ("pr_branches", "host", "merge", {"pr": 9, "head": "sha-head"}),
    ("closes", "host", "merge", {"pr": 9, "head": "sha-head"}),
    ("branch_of", "git", "push", {"folder": "/w", "expected_remote_head": None}),
    ("head_of", "git", "push", {"folder": "/w", "expected_remote_head": None}),
])
def test_a_resolve_that_raises_holds_the_whole_repository(failing, port, method, args):
    made = op(port, method, args, Resolve(failing={failing}))
    assert made.scopes == ("repo",) and made.detail == {}
    assert made.id == op(port, method, args).id and made.digest == op(port, method, args).digest
    assert scopes.overlaps(made.scopes, ("issue:99",))


@pytest.mark.parametrize("method, args", [
    ("set_status", {"number": 3, "event": "ready"}),
    ("close", {"number": 3, "reason": "completed"}),
    ("add_blocker", {"number": 3, "blocker": 4}),
    ("attach", {"parent": "5", "child": 4}),
])
def test_a_last_event_that_cannot_be_read_does_not_widen_the_scopes(method, args):
    made = op("tracker", method, args, Resolve(failing={"last_event"}))
    assert made.scopes == op("tracker", method, args).scopes and made.detail["before_event"] is None


def test_a_missing_argument_is_an_error_not_a_wider_scope():
    with pytest.raises(KeyError):
        op("tracker", "comment", {"text": "hello"})


def merge(pr=9, resolve=None):
    return op("host", "merge", {"pr": pr, "head": "sha-head"}, resolve)


@pytest.mark.parametrize("first, second", [
    (lambda: op("git", "push", {"folder": "/w", "expected_remote_head": None}), merge),
    (lambda: op("git", "push_merge", {"target": "main", "expected": "sha-o", "new": "sha-n"}), merge),
    (lambda: op("tracker", "set_status", {"number": 7, "event": "ready"}), merge),
    (lambda: op("host", "retarget", {"pr": 9, "base": "next"}), merge),
], ids=["push-merge", "push_merge-merge", "set_status-merge", "retarget-merge"])
def test_different_methods_that_must_overlap(first, second):
    a, b = first().scopes, second().scopes
    assert scopes.overlaps(a, b) and scopes.overlaps(b, a)


@pytest.mark.parametrize("method, epic_method, args", [
    ("close", "close_epic", {"reason": "completed"}),
    ("set_status", "set_epic_status", {"event": "ready"}),
])
def test_an_open_issue_write_holds_the_epic_write_of_the_same_issue(tmp_path, method, epic_method, args):
    """The event proof rests on this: both make the same event on the issue."""
    first = op("tracker", method, {"number": 7, **args})
    second = op("tracker", epic_method, {"id": "7", **args}, ordinal=1)
    assert ledger.admit(tmp_path, first, "owner/app#1") == ledger.Granted(first.id)
    held = ledger.admit(tmp_path, second, "owner/app#1")
    assert isinstance(held, ledger.Held) and held.blocking == (first.id,)


def test_overlaps():
    assert not scopes.overlaps(("issue:1",), ("issue:11",))
    assert not scopes.overlaps(("issue:1",), ("pr:1", "epic:1"))
    assert scopes.overlaps(("repo",), ("issue:1",)) and scopes.overlaps(("issue:1",), ("repo",))


def test_the_id_and_the_digest_are_the_named_hashes():
    args = {"number": 3, "text": "hello"}
    made = op("tracker", "comment", args)
    named = ["owner/app", "owner/app#1", list(GENERATION), "build:t:1", 0, "tracker", "comment"]
    assert made.id == hashlib.sha256(json.dumps(named).encode()).hexdigest()[:32]
    assert made.digest == hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()


def test_the_id_names_the_action_not_its_arguments():
    args = {"number": 3, "text": "hello"}
    one = op("tracker", "comment", args)
    other = op("tracker", "comment", {"number": 4, "text": "another"})
    assert one.id == other.id and one.digest != other.digest
    assert op("tracker", "comment", {"number": 3, "text": "another"}).digest != one.digest
    ids = {one.id, op("tracker", "comment", args, step="build:t:2").id, op("tracker", "comment", args, ordinal=1).id,
           op("tracker", "comment", args, generation=(2, "alpha", 2)).id,
           op("tracker", "comment", args, reference="owner/app#2").id, op("tracker", "comment", args, reference=None).id,
           op("tracker", "comment", args, repository="owner/other").id}
    assert len(ids) == 7
