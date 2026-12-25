"""Settling an open operation by a read that excludes a late execution (T7): `vataga/engine/writes/verify.py`, the daemon's recheck
and `engine writes`.

The reads replay `fixtures/github/write_verify.json`, answers of real `api.github.com` calls on the sandbox repository; a marker
of a test is a text a recorded body holds."""
import copy
import json
import urllib.parse
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine import test_daemon as machine_tests
from vataga import cli
from vataga.engine import settings, trackers
from vataga.engine.adapters import forgejo, github
from vataga.engine.writes import context, gate, ledger, scopes, verify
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
                                  ("host", "edit_pr"), ("host", "close_pr"), ("tracker", "create_task"), ("tracker", "split"), ("tracker", "comment"),
                                  ("tracker", "set_status"), ("tracker", "close"), ("tracker", "add_blocker"), ("tracker", "attach")}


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


@pytest.mark.parametrize("state, found", [("closed", (True, True)), ("open", (False, None))])
def test_a_closed_pr_proves_the_close(state, found):
    engine = SimpleNamespace(host=SimpleNamespace(pr=lambda number: SimpleNamespace(state=state)))
    assert verify.VERIFY[("host", "close_pr")](engine, SimpleNamespace(detail={"pr": 21}), None) == found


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


# ---- tracker writes found again: a comment by its marker, the rest by the issue's events

EVENTS = {name: json.loads((Path(__file__).parent / "fixtures" / name / "write_events.json").read_text())
          for name in ("github", "forgejo")}
MARK = "vataga-op:" + "c" * 32


class Recorded:
    """`fetch` over the recorded timelines and comments of one tracker; `rows` of a path may be replaced. Nothing is written.
    Forgejo's timeline pages by `page` without a `Link` header and ends with `null`; its comments come all at once."""

    def __init__(self, name):
        self.rows = {call["url"].partition("harness-sandbox")[2] or "/user": call["body"] for call in copy.deepcopy(EVENTS[name]["calls"])}
        self.page_size, self.seen = None, []

    def __call__(self, method, url, headers, body):
        assert method == "GET", f"a write: {method} {url}"
        self.seen.append(url)
        split = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(split.query))
        path = split.path.partition("harness-sandbox")[2] or "/user"
        if path not in self.rows:
            return 404, {}, b"{}"
        rows, headers = self.rows[path], {}
        if self.page_size and isinstance(rows, list):
            page = int(query.get("page", 1))
            rows, more = rows[(page - 1) * self.page_size:page * self.page_size], page * self.page_size < len(rows)
            if "api.github.com" in url:
                headers = {"link": f'<{API}{split.path}?page={page + 1}>; rel="next"'} if more else {}
            else:
                rows = rows or None
        elif "forgejo" in url and path.endswith("/timeline") and int(query.get("page", 1)) > 1:
            rows = None
        return 200, headers, json.dumps(rows).encode()


class Tracked:
    def __init__(self, name):
        self.name, self.recorded, data = name, Recorded(name), EVENTS[name]
        self.numbers, self.comment = data["numbers"], data["comment"]
        if name == "github":
            self.tracker = github.GitHubTracker(data["repository"], Transport(lambda: "t0ken", self.recorded), {}, "status/")
        else:
            http = forgejo.Transport(lambda: "t0ken", self.recorded, "https://forgejo.example/api/v1")
            self.tracker = forgejo.ForgejoTracker(data["repository"], http, {}, "status/", "Part of #{number}")
        self.engine = SimpleNamespace(tracker=self.tracker, host=None)

    def timeline(self, subject):
        return self.recorded.rows[f"/issues/{self.numbers[subject]}/timeline"]

    def detail(self, method, before):
        key = "child" if method == "attach" else "number"
        return {key: self.numbers["child" if method == "attach" else "subject"], "before_event": before}


@pytest.fixture(params=["github", "forgejo"])
def tracked(request):
    return Tracked(request.param)


def kind_of(row):
    return row.get("event") or {"label": "labeled" if row.get("body") == "1" else "unlabeled"}.get(row["type"], row["type"])


# the recorded event each method makes, on each tracker
MADE = {"set_status": ("subject", {"github": "labeled", "forgejo": "labeled"}),
        "close": ("subject", {"github": "closed", "forgejo": "close"}),
        "add_blocker": ("subject", {"github": "blocked_by_added", "forgejo": "add_dependency"}),
        "attach": ("child", {"github": "parent_issue_added", "forgejo": "add_dependency"})}


def before_the_event(tracked, method):
    """The id of the event before the last one of the method's kind; for `attach`, whose child had none, an added one."""
    subject, kinds = MADE[method]
    rows = tracked.timeline(subject)
    if method == "attach":
        first = dict(rows[0], id=1, **({"event": "renamed"} if tracked.name == "github" else {"type": "change_title"}))
        rows.insert(0, first)
    rows = [row for row in rows if (row.get("event") or row.get("type")) not in ("commented", "comment")]
    at = max(index for index, row in enumerate(rows) if kind_of(row) == kinds[tracked.name])
    assert at, "the recording has an event before it"
    return str(rows[at - 1]["id"])


def test_the_event_kinds_are_those_the_recorded_answers_show():
    for method, (subject, kinds) in MADE.items():
        assert verify.EVENT_KINDS[method] == frozenset(kinds.values()), method
        for name, kind in kinds.items():
            assert kind in {kind_of(row) for row in Tracked(name).timeline(subject)}, (method, name)


@pytest.mark.parametrize("method", list(MADE))
def test_my_event_after_the_one_before_the_call_proves_it(tracked, method):
    detail = tracked.detail(method, before_the_event(tracked, method))
    assert check(tracked.engine, "tracker", method, detail) == (True, True)


@pytest.mark.parametrize("method", list(MADE))
def test_an_event_before_the_one_read_before_the_call_is_ignored(tracked, method):
    before_the_event(tracked, method)
    last = tracked.tracker.last_event(tracked.numbers[MADE[method][0]])
    assert check(tracked.engine, "tracker", method, tracked.detail(method, last)) == (False, None)


@pytest.mark.parametrize("method", list(MADE))
def test_another_accounts_event_is_ignored(tracked, method):
    detail = tracked.detail(method, before_the_event(tracked, method))
    for row in tracked.timeline(MADE[method][0]):
        (row.get("actor") or row["user"])["login"] = "someone-else"
    assert check(tracked.engine, "tracker", method, detail) == (False, None)


@pytest.mark.parametrize("method", list(MADE))
def test_no_event_read_before_the_call_proves_nothing(tracked, method):
    detail = tracked.detail(method, None)
    assert check(tracked.engine, "tracker", method, detail) == (False, None)
    assert not verify.verifiable(op("tracker", method, detail))


def test_an_event_that_is_gone_from_the_timeline_proves_nothing(tracked):
    assert tracked.tracker.events_after(tracked.numbers["subject"], "999999999999") == []


def test_the_events_are_read_oldest_first_without_comments(tracked):
    found = tracked.tracker.events_after(tracked.numbers["subject"], None)
    rows = [row for row in tracked.timeline("subject") if (row.get("event") or row.get("type")) not in ("commented", "comment")]
    assert [event["id"] for event in found] == [str(row["id"]) for row in rows]
    assert [event["kind"] for event in found] == [kind_of(row) for row in rows]
    assert {event["actor"] for event in found} == {tracked.tracker.me()}
    assert tracked.tracker.last_event(tracked.numbers["subject"]) == found[-1]["id"]
    assert tracked.tracker.events_after(tracked.numbers["subject"], found[1]["id"]) == found[2:]


def test_the_events_and_the_comment_are_found_on_a_later_page(tracked):
    whole = tracked.tracker.events_after(tracked.numbers["subject"], None)
    path = f"/issues/{tracked.numbers['subject']}/comments"
    tracked.recorded.rows[path] = [dict(tracked.recorded.rows[path][0], id=5, body="other"), *tracked.recorded.rows[path]]
    if tracked.name == "github":
        tracked.recorded.page_size = 1
    else:
        tracked.recorded.page_size = 2
    assert tracked.tracker.events_after(tracked.numbers["subject"], None) == whole
    if tracked.name == "github":                # Forgejo's comments are not paged
        assert tracked.tracker.find_comment(tracked.numbers["subject"], MARK) == tracked.comment


def test_events_without_an_id_are_skipped_on_every_page():
    tracked = Tracked("github")
    rows = tracked.timeline("subject")
    whole = tracked.tracker.events_after(tracked.numbers["subject"], None)
    rows[1:1] = [{"event": "cross-referenced", "created_at": "a", "actor": {"login": "x"}}]
    rows.append({"event": "cross-referenced", "created_at": "b", "actor": {"login": "x"}})
    tracked.recorded.page_size = 1
    assert tracked.tracker.events_after(tracked.numbers["subject"], None) == whole


def test_my_comment_with_the_marker(tracked):
    detail = {"number": tracked.numbers["subject"], "marker": MARK}
    assert check(tracked.engine, "tracker", "comment", detail) == (True, tracked.comment)
    assert check(tracked.engine, "tracker", "comment", detail, str(tracked.comment)) == (True, tracked.comment)
    assert check(tracked.engine, "tracker", "comment", detail, "4") == (False, None)
    assert check(tracked.engine, "tracker", "comment", {**detail, "marker": OTHER}) == (False, None)


def test_another_accounts_comment_is_ignored(tracked):
    for row in tracked.recorded.rows[f"/issues/{tracked.numbers['subject']}/comments"]:
        row["user"]["login"] = "someone-else"
    assert tracked.tracker.find_comment(tracked.numbers["subject"], MARK) is None


class Plain:
    """A plugin's tracker without the optional methods."""


@pytest.mark.parametrize("method,detail", [
    ("comment", {"number": 3, "marker": MARK}),
    *((method, {"child" if method == "attach" else "number": 3, "before_event": "1"}) for method in MADE),
])
def test_a_tracker_without_the_reads_proves_nothing(method, detail):
    assert check(SimpleNamespace(tracker=Plain(), host=None), "tracker", method, detail) == (False, None)


def test_a_plugin_without_me_is_matched_by_the_code_hosts_account():
    events = [{"id": "2", "kind": "closed", "actor": "bot"}]
    plugin = SimpleNamespace(events_after=lambda number, after: events)
    engine = SimpleNamespace(tracker=plugin, host=SimpleNamespace(me=lambda: "bot"))
    assert check(engine, "tracker", "close", {"number": 3, "before_event": "1"}) == (True, True)


def test_a_plugin_without_the_reads_loads(monkeypatch):
    plugin = SimpleNamespace(**{method: lambda *args: None for method in trackers.METHODS})
    entry = SimpleNamespace(name="plain", load=lambda: lambda settings, repository: plugin)
    monkeypatch.setattr(trackers, "entry_points_of", lambda: [entry])
    configured = SimpleNamespace(repository_value=lambda repository, name: "plain:x")
    assert trackers.connect_tracker(configured, "a/b") is plugin
    assert not any(hasattr(plugin, name) for name in trackers.OPTIONAL)


@pytest.mark.parametrize("events, last", [([{"id": "4"}, {"id": "9"}], "9"), ([], None)])
def test_the_last_event_of_a_plugin_is_built_on_events_after(events, last):
    asked = []
    plugin = SimpleNamespace(events_after=lambda number, after: asked.append((number, after)) or events)
    engine = SimpleNamespace(tracker=plugin, host=None, git=None)
    assert gate._Resolve(engine).last_event(3) == last
    assert asked == [(3, None)]


def test_a_tracker_with_no_event_read_has_no_last_event():
    assert gate._Resolve(SimpleNamespace(tracker=Plain(), host=None, git=None)).last_event(3) is None


# ---- recheck

def admit(state, one, reference="a/b#1"):
    assert ledger.admit(state, one, reference) == ledger.Granted(one.id)


def settled(state, repository, id):
    path = next((Path(state) / "writes").glob("*.jsonl"))
    return next(line for line in map(json.loads, path.read_text().splitlines()) if line.get("t") == "settle" and line["id"] == id)


def test_recheck_settles_the_proven_and_keeps_the_rest(engine, tmp_path):
    merged = op("host", "merge", {"pr": 20, "head": "h"}, ("pr:20",), "1" * 32)
    open_still = op("host", "merge", {"pr": 21, "head": "h"}, ("pr:21",), "2" * 32)
    no_verifier = op("tracker", "set_epic_status", {"id": "3"}, ("epic:3",), "3" * 32)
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
    found = machine.core()
    for after, calls in ((0, 0), (99, 0), (150, 1), (249, 1), (250, 2)):
        machine.time = at + after
        found.tick()
        assert len(seen) == calls, after
    assert seen == [(repository, [one.id])] * 2


def test_the_daemon_with_nothing_open_rechecks_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path)
    monkeypatch.setattr(verify, "recheck", lambda *args, **kwargs: pytest.fail("nothing is open"))
    looked, real = [], ledger.open_ops
    monkeypatch.setattr(ledger, "open_ops", lambda *args: looked.append(args) or real(*args))
    machine.core().tick()
    assert looked, "the core did look at the open writes"


def test_recheck_after_has_a_floor_and_a_shipped_value(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path)
    assert machine.core().value("writes.recheck_after") == 600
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


# ---- what the gate leaves for the event and comment reads

class Issue:
    """A tracker whose issue gets the events `events`; `calls` are the writes that reached it."""

    def __init__(self):
        self.events, self.calls = ["1"], []

    def last_event(self, number):
        if isinstance(self.events, Exception):
            raise self.events
        return self.events[-1]

    def close(self, number, reason):
        self.calls.append(("close", number))

    def comment(self, number, text):
        self.calls.append(("comment", number))
        raise ConnectionError("the answer was lost")


class Meanwhile(gate.LocalWriter):
    """The writer of this machine; `before` runs once, between the reads of a write and its grant."""

    def __init__(self, state, before):
        super().__init__(state)
        self.before = before

    def admit(self, op, reference):
        before, self.before = self.before, lambda: None
        before()
        return super().admit(op, reference)


def behind_the_gate(state, tracker, before=lambda: None):
    engine = SimpleNamespace(repository="a/b", tracker=tracker, host=None, git=None)
    return gate.protect(engine, Meanwhile(state, before))


def test_an_event_made_between_the_read_and_the_grant_stops_the_write(tmp_path):
    """It would pass for this write's own if the answer of the call were lost."""
    tracker = Issue()
    engine = behind_the_gate(tmp_path, tracker, lambda: tracker.events.append("2"))
    with context.using("a/b#1", (0, "", 0), "node::0"):
        with pytest.raises(gate.WriteHeld):
            engine.tracker.close(3, "completed")
    assert tracker.calls == [] and ledger.open_ops(tmp_path, "a/b") == []
    with context.using("a/b#1", (0, "", 0), "node::0"):     # asked again: the same id, and it goes through
        engine.tracker.close(3, "completed")
    assert tracker.calls == [("close", 3)] and ledger.open_ops(tmp_path, "a/b") == []


def test_a_second_read_that_fails_sends_nothing_and_holds_nothing(tmp_path):
    tracker = Issue()
    engine = behind_the_gate(tmp_path, tracker, lambda: setattr(tracker, "events", ConnectionError("down")))
    with pytest.raises(ConnectionError):
        engine.tracker.close(3, "completed")
    assert tracker.calls == [] and ledger.open_ops(tmp_path, "a/b") == []


def test_a_first_read_that_fails_leaves_the_write_on_its_issue_and_unprovable(tmp_path):
    tracker = Issue()
    tracker.events = ConnectionError("down")
    tracker.close = lambda number, reason: (_ for _ in ()).throw(ConnectionError("lost"))
    engine = behind_the_gate(tmp_path, tracker)
    with pytest.raises(ConnectionError):
        engine.tracker.close(3, "completed")
    [found] = ledger.open_ops(tmp_path, "a/b")
    assert found.op.scopes == ("issue:3",) and found.op.detail == {"number": 3, "before_event": None}
    assert not verify.verifiable(found.op)


@pytest.mark.parametrize("finds", [True, False])
def test_an_open_comment_is_verifiable_only_with_a_tracker_that_finds_comments(tmp_path, finds):
    tracker = Issue()
    if finds:
        tracker.find_comment = lambda number, marker: None
    engine = behind_the_gate(tmp_path, tracker)
    with pytest.raises(ConnectionError):
        engine.tracker.comment(3, "hello")
    [found] = ledger.open_ops(tmp_path, "a/b")
    assert found.op.scopes == ("issue:3",) and verify.verifiable(found.op) is finds
