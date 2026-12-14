"""Settling an open operation by a read that excludes a late execution (T7): `vataga/engine/writes/verify.py`, the daemon's recheck
and `engine writes`.

The reads replay `fixtures/github/write_verify.json`, answers of real `api.github.com` calls on the sandbox repository; a marker
of a test is a text a recorded body holds."""
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine import test_daemon as machine_tests
from vataga import cli
from vataga.engine import settings
from vataga.engine.adapters import github
from vataga.engine.writes import ledger, scopes, verify
from vataga.adapters.github.issues_transport import Transport

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "github" / "write_verify.json").read_text())
SANDBOX = RECORDED["repository"]
API = "https://api.github.com"

MAIN = "0b197f0e79ca8fd8b790f7008f8f094eca04bac1"
PROBE = "sp-229/threads-probe"
REVIEW, REVIEW_MARK = "6203979021", "recorded for SP-231 (fixture review_post)"
THREAD, REPLY, REPLY_MARK = "PRRT_kwDOV0xIv87AHO09", "4811598993", "<!-- singlepane probe review 1 1 -->"
PR_MARK = "Recorded fixtures for SP-229."
ISSUE, ISSUE_MARK = 133, "sp525-find-marked-1796742151"
OTHER = "vataga-op:ffffffffffffffffffffffffffffffff"
PARENT, PARTS, PARTS_MARK = 37, [38, 39, 40], "scripted"          # the sandbox issue with three sub-issues


class Replay:
    """`fetch(method, url, headers, body)` over the recorded answers; `seen` keeps every request, none may write."""

    def __init__(self):
        self.answers = {}
        for call in RECORDED["calls"]:
            if call["method"] != "PUT":
                sent = json.dumps(call.get("sent"), sort_keys=True)
                self.answers[(call["method"], call["url"], sent)] = (call["status"], call["body"])
        self.seen = []

    def __call__(self, method, url, headers, body):
        self.seen.append((method, url))
        sent = json.loads(body) if body else None
        assert method == "GET" or url == f"{API}/graphql" and sent["query"].lstrip().startswith("query"), f"a write: {method} {url}"
        key = (method, url, json.dumps(sent and sent["variables"], sort_keys=True))
        status, payload = self.answers.get(key) or (404, {"message": f"not recorded: {method} {url}"})
        following = next((c["url"] for c in RECORDED["calls"] if "/issues?creator=" in url and c["url"].endswith("&page=2")), None)
        return status, {"link": f'<{following}>; rel="next"'} if following and following != url else {}, json.dumps(payload).encode()


@pytest.fixture
def engine():
    http = Transport(lambda: "t0ken", Replay())
    return SimpleNamespace(tracker=github.GitHubTracker(SANDBOX, http, {}, "status/"),
                           host=github.GitHubCodeHost(SANDBOX, http, "merge"))


def op(port, method, detail, scope=("repo",), id="a" * 32):
    return scopes.Op(id, SANDBOX, port, method, scope, (0, "", 0), "digest", detail)


def check(engine, port, method, detail, evidence=None):
    return verify.VERIFY[(port, method)](engine, op(port, method, detail), evidence)


def test_the_entries_are_the_methods_with_a_named_guarantee():
    assert set(verify.VERIFY) == {("host", "merge"), ("git", "push"), ("git", "push_branch"), ("git", "ensure_branch"),
                                  ("git", "push_merge"), ("host", "post_review"), ("host", "reply"), ("host", "open_pr"),
                                  ("host", "edit_pr"), ("tracker", "create_task"), ("tracker", "split")}


# ---- merge and pushes

def test_a_merged_pr_proves_the_merge_and_an_open_one_does_not(engine):
    assert check(engine, "host", "merge", {"pr": 20, "head": "h"}) == (True, True)
    assert check(engine, "host", "merge", {"pr": 21, "head": "h"}) == (False, None)


def test_the_recorded_merge_of_a_merged_pr_wrote_nothing():
    """The merge guarantee: GitHub answers the request with the merge commit of the first merge."""
    calls = {(c["method"], c["url"].partition(f"/repos/{SANDBOX}")[2]): c["body"] for c in RECORDED["calls"]}
    assert calls[("PUT", "/pulls/20/merge")]["sha"] == calls[("GET", "/pulls/20")]["merge_commit_sha"]


@pytest.mark.parametrize("method", ["push", "push_branch", "ensure_branch", "push_merge"])
def test_a_branch_at_the_pushed_commit_proves_the_push(engine, method):
    assert check(engine, "git", method, {"branch": "main", "sha": MAIN}) == (True, True)
    assert check(engine, "git", method, {"branch": "main", "sha": "0" * 40}) == (False, None)
    assert check(engine, "git", method, {"branch": "no-such-branch", "sha": MAIN}) == (False, None)


# ---- the marker reads

def test_my_review_with_the_marker(engine):
    assert check(engine, "host", "post_review", {"pr": 21, "marker": REVIEW_MARK}) == (True, REVIEW)
    assert check(engine, "host", "post_review", {"pr": 21, "marker": REVIEW_MARK}, REVIEW) == (True, REVIEW)
    assert check(engine, "host", "post_review", {"pr": 21, "marker": OTHER}) == (False, None)


def test_my_comment_with_the_marker_in_the_thread(engine):
    detail = {"pr": 21, "thread": THREAD, "marker": REPLY_MARK}
    assert check(engine, "host", "reply", detail) == (True, REPLY)
    assert check(engine, "host", "reply", detail, REPLY) == (True, REPLY)
    assert check(engine, "host", "reply", {**detail, "thread": "conversation"}) == (False, None)
    assert check(engine, "host", "reply", {**detail, "marker": OTHER}) == (False, None)


def test_the_pr_of_the_branch_with_the_marker_in_its_body(engine):
    proven, result = check(engine, "host", "open_pr", {"branch": PROBE, "marker": PR_MARK})
    assert proven and result["number"] == 21 and result["branch"] == PROBE
    json.dumps(result)                                          # the ledger holds it
    proven, named = check(engine, "host", "open_pr", {"branch": PROBE, "marker": PR_MARK}, "21")
    assert proven and named["number"] == 21
    assert check(engine, "host", "open_pr", {"branch": PROBE, "marker": OTHER}) == (False, None)


def test_the_body_of_the_edited_pr(engine):
    assert check(engine, "host", "edit_pr", {"pr": 21, "marker": PR_MARK}) == (True, True)
    assert check(engine, "host", "edit_pr", {"pr": 21, "marker": PR_MARK}, "21") == (True, True)
    assert check(engine, "host", "edit_pr", {"pr": 21, "marker": OTHER}) == (False, None)


def test_the_marked_issue_of_a_created_task(engine):
    assert check(engine, "tracker", "create_task", {"marker": ISSUE_MARK}) == (True, ISSUE)
    assert check(engine, "tracker", "create_task", {"marker": ISSUE_MARK}, str(ISSUE)) == (True, ISSUE)
    assert check(engine, "tracker", "create_task", {"marker": OTHER}) == (False, None)


def split(**changes):
    return {"number": PARENT, "marker": PARTS_MARK, "parts": [0, 1, 2], **changes}


def test_a_split_is_proven_when_every_part_is_there_and_attached(engine):
    assert check(engine, "tracker", "split", split()) == (True, PARTS)
    assert check(engine, "tracker", "split", split(), "39") == (True, PARTS)
    assert check(engine, "tracker", "split", split(parts=[0, 1, 2, 3])) == (False, None)
    assert check(engine, "tracker", "split", split(marker=OTHER)) == (False, None)


def test_a_split_whose_last_part_is_not_attached_is_not_proven(engine):
    """All issues exist, the last `POST sub_issues` has not been made (or is still under way)."""
    engine.tracker.epic_tasks = lambda id: PARTS[:-1]
    assert check(engine, "tracker", "split", split()) == (False, None)
    assert check(engine, "tracker", "split", split(), "39") == (False, None)


def test_a_marked_issue_attached_elsewhere_is_no_part(engine):
    assert check(engine, "tracker", "split", {"number": PARENT, "marker": ISSUE_MARK, "parts": [0]}) == (False, None)


def test_the_result_of_a_split_with_a_repeated_title_has_a_number_per_task(engine):
    """Tasks of one title are one issue (both adapters), and `split` answers its number for each of them."""
    assert check(engine, "tracker", "split", split(parts=[0, 1, 0, 2])) == (True, [38, 39, 38, 40])


def test_a_tracker_with_its_own_read_of_the_linked_parts_is_asked_it(engine):
    asked = []
    engine.tracker.linked_parts = lambda number: asked.append(number) or PARTS[:-1]
    assert check(engine, "tracker", "split", split()) == (False, None)
    assert asked == [PARENT]


@pytest.mark.parametrize("port,method,detail,evidence", [
    ("host", "post_review", {"pr": 21, "marker": REVIEW_MARK}, "6203682986"),          # a review without it
    ("host", "reply", {"pr": 21, "thread": THREAD, "marker": REPLY_MARK}, "4811483217"),
    ("host", "open_pr", {"branch": PROBE, "marker": OTHER}, "21"),                     # the branch's own PR
    ("host", "edit_pr", {"pr": 21, "marker": OTHER}, "21"),
    ("tracker", "create_task", {"marker": ISSUE_MARK}, "143"),
    ("tracker", "split", {"number": PARENT, "marker": PARTS_MARK, "parts": [0, 1, 2]}, "143"),
])
def test_evidence_that_does_not_hold_the_marker_is_refused(engine, port, method, detail, evidence):
    if method == "create_task" or method == "split":
        issue = next(row for call in RECORDED["calls"] if "issues?creator=" in call["url"] for row in call["body"] if row["number"] == 143)
        engine.tracker.task = lambda number: SimpleNamespace(number=number, body=issue["body"])
        assert ISSUE_MARK not in issue["body"] and PARTS_MARK not in issue["body"]
    assert check(engine, port, method, detail, evidence) == (False, None)


def test_evidence_of_a_reply_by_another_account_is_refused(engine):
    engine.host.me = lambda: "someone-else"
    assert check(engine, "host", "reply", {"pr": 21, "thread": THREAD, "marker": REPLY_MARK}, REPLY) == (False, None)


# ---- recheck

def admit(state, one, reference="a/b#1"):
    assert ledger.admit(state, one, reference) == ledger.Granted(one.id)


def settled(state, repository, id):
    path = next((Path(state) / "writes").glob("*.jsonl"))
    return next(line for line in map(json.loads, path.read_text().splitlines()) if line.get("t") == "settle" and line["id"] == id)


def test_recheck_settles_the_proven_and_keeps_the_rest(engine, tmp_path):
    merged = op("host", "merge", {"pr": 20, "head": "h"}, ("pr:20",), "1" * 32)
    open_still = op("host", "merge", {"pr": 21, "head": "h"}, ("pr:21",), "2" * 32)
    no_verifier = op("tracker", "comment", {"number": 3, "marker": ISSUE_MARK}, ("issue:3",), "3" * 32)
    legacy = op("run", "merge", {"pr": 20}, ("pr:99",), "4" * 32)
    unread = op("host", "merge", {}, ("pr:98",), "5" * 32)              # its scope reads failed: nothing to verify by
    for one in (merged, open_still, no_verifier, legacy, unread):
        admit(tmp_path, one)
    assert verify.recheck(engine, tmp_path, SANDBOX) == {merged.id: True, open_still.id: False, no_verifier.id: False,
                                                         legacy.id: False, unread.id: False}
    assert [o.op.id for o in ledger.open_ops(tmp_path, SANDBOX)] == [open_still.id, no_verifier.id, legacy.id, unread.id]
    line = settled(tmp_path, SANDBOX, merged.id)
    assert (line["outcome"], line["by"], line["result"]) == ("done", "verify", True)


def test_recheck_of_named_ids_and_with_evidence(engine, tmp_path):
    first = op("host", "merge", {"pr": 20, "head": "h"}, ("pr:20",), "1" * 32)
    second = op("host", "post_review", {"pr": 21, "marker": REVIEW_MARK}, ("pr:21",), "2" * 32)
    admit(tmp_path, first)
    admit(tmp_path, second)
    assert verify.recheck(engine, tmp_path, SANDBOX, [second.id], evidence=REVIEW) == {second.id: True}
    assert [o.op.id for o in ledger.open_ops(tmp_path, SANDBOX)] == [first.id]


def test_a_read_that_fails_closes_nothing_and_stops_nothing(engine, tmp_path):
    broken = op("host", "merge", {"pr": 404, "head": "h"}, ("pr:404",), "1" * 32)
    merged = op("host", "merge", {"pr": 20, "head": "h"}, ("pr:20",), "2" * 32)
    admit(tmp_path, broken)
    admit(tmp_path, merged)
    said = []
    assert verify.recheck(engine, tmp_path, SANDBOX, log=said.append) == {broken.id: False, merged.id: True}
    assert len(said) == 1 and broken.id in said[0]


# ---- the daemon

def test_the_daemon_rechecks_old_open_operations_once_per_interval(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path, "[writes]\nrecheck_after = 100\n")
    repository = machine_tests.REPOSITORY
    one = scopes.Op("1" * 32, repository, "host", "merge", ("pr:1",), (0, "", 0), "d", {"pr": 1, "head": "h"})
    admit(machine.state, one)
    at = datetime.fromisoformat(ledger.open_ops(machine.state, repository)[0].at).timestamp()
    seen = []
    monkeypatch.setattr(verify, "recheck", lambda engine, state, repository, ids=None, evidence=None, log=None:
                        seen.append((repository, ids)) or {})
    found = machine.daemon()
    for after, calls in ((0, 0), (99, 0), (150, 1), (249, 1), (250, 2)):
        machine.time = at + after
        found.tick()
        assert len(seen) == calls, after
    assert seen == [(repository, [one.id])] * 2


def test_the_daemon_with_nothing_open_rechecks_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path)
    monkeypatch.setattr(verify, "recheck", lambda *args, **kwargs: pytest.fail("nothing is open"))
    machine.daemon().tick()


def test_recheck_after_has_a_floor_and_a_shipped_value(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path)
    assert machine.daemon().value("writes.recheck_after") == 600
    with pytest.raises(settings.SettingsError):
        settings.validate(machine.machine, "[writes]\nrecheck_after = 59\n")


# ---- the command line

@pytest.fixture
def command(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    machine = machine_tests.Machine(tmp_path)
    return machine, tmp_path / "xdg" / "vataga", lambda *args: cli.run(["--config", str(machine.machine), "engine", "writes", *args])


def test_writes_lists_an_open_operation_without_any_argument_value(command, capsys):
    machine, state, run = command
    repository = machine_tests.REPOSITORY
    one = scopes.Op("1" * 32, repository, "git", "push", ("branch:topic",), (0, "", 0), "digest-value",
                    {"branch": "topic", "sha": "detail-sha-value"})
    admit(state, one, "a/b#7")
    admit(state, scopes.Op("2" * 32, repository, "run", "merge", ("pr:9",), (0, "", 0), "", {"pr": 9}))
    assert run() == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    for part in ("1" * 32, "git.push", "a/b#7", "branch:topic", "age=", "legacy=no", "verifiable=yes"):
        assert part in lines[0]
    assert "legacy=yes" in lines[1] and "verifiable=no" in lines[1]
    assert not any(value in "\n".join(lines) for value in ("detail-sha-value", "digest-value"))


def test_writes_with_nothing_open_and_of_one_repository(command, capsys):
    machine, state, run = command
    assert run("--repository", machine_tests.REPOSITORY) == 0
    assert capsys.readouterr().out == "no open operations\n"


def test_writes_recheck_reports_what_it_settled_before_a_later_repository_fails(command, capsys, monkeypatch, engine):
    machine, state, run = command
    repository, second = machine_tests.REPOSITORY, "owner/second"
    admit(state, scopes.Op("1" * 32, repository, "host", "merge", ("pr:20",), (0, "", 0), "d", {"pr": 20, "head": "h"}))
    admit(state, scopes.Op("2" * 32, second, "host", "merge", ("pr:20",), (0, "", 0), "d", {"pr": 20, "head": "h"}))
    engine.state = None
    load = settings.load
    monkeypatch.setattr(settings, "load", lambda name, *args, **kwargs: Both(load(None, *args, **kwargs)) if name is None else None)

    def connect(loaded, name):
        if name == second:
            raise ValueError("no token")
        return engine
    monkeypatch.setattr("vataga.engine.run.connect", connect)
    assert run("recheck") == 1
    out = capsys.readouterr()
    assert out.out.splitlines() == ["1" * 32 + ": settled done"]
    assert "no token" in out.err


class Both:
    """Loaded settings that name two repositories."""

    def __init__(self, loaded):
        self.loaded = loaded

    def names(self, table):
        return [machine_tests.REPOSITORY, "owner/second"]


def test_writes_recheck_settles_by_the_owners_command(command, capsys, monkeypatch, engine):
    machine, state, run = command
    repository = machine_tests.REPOSITORY
    merged = scopes.Op("1" * 32, repository, "host", "merge", ("pr:20",), (0, "", 0), "d", {"pr": 20, "head": "h"})
    kept = scopes.Op("2" * 32, repository, "host", "merge", ("pr:21",), (0, "", 0), "d", {"pr": 21, "head": "h"})
    admit(state, merged)
    admit(state, kept)
    engine.state = None
    monkeypatch.setattr("vataga.engine.run.connect", lambda loaded, name: engine)
    assert run("recheck") == 0
    assert capsys.readouterr().out.splitlines() == [f"{merged.id}: settled done", f"{kept.id}: still open"]
    assert run("recheck", "--id", kept.id) == 0
    assert capsys.readouterr().out.splitlines() == [f"{kept.id}: still open"]
    assert run("recheck", "--id", merged.id) == 1
    assert "not an open operation" in capsys.readouterr().err
