"""The store of problems, `<state>/problems.json`: one row for each key, with the tasks that wait for it."""
import fcntl
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga.dispatch.application import problems as cases
from vataga.dispatch.domain import problems as rules
from vataga import cli, shipped
from vataga.engine import holds, inbox, problems, settings
from vataga.engine.journal import state_root
from vataga.engine.decisions import Wait
from vataga.engine.run import Outcome

NOON = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
GITHUB = "service:github"


def at(seconds):
    return NOON + timedelta(seconds=seconds)


def wait(state, ref, seconds=0, key=GITHUB, kind="service", reason="502", settle=600):
    return problems.wait(state, key, kind, "github", reason, ref, at(seconds), settle)


def stored(state):
    return json.loads((state / "problems.json").read_text())


def test_tasks_that_wait_for_one_key_are_one_problem(tmp_path):
    for number, ref in enumerate(("sp-1", "sp-2", "sp-3", "sp-4")):
        wait(tmp_path, ref, number)
    wait(tmp_path, "sp-1", 5, reason="timeout")

    [found] = problems.open_problems(tmp_path)

    assert found.waiting == ("sp-1", "sp-2", "sp-3", "sp-4")
    assert (found.since, found.reason) == (NOON, "timeout")
    assert stored(tmp_path) == {GITHUB: {"key": GITHUB, "kind": "service", "name": "github", "reason": "timeout", "since": NOON.isoformat(),
                                         "answered_at": None, "waiting": ["sp-1", "sp-2", "sp-3", "sp-4"], "repair": None, "shown": {}}}


def test_each_key_has_its_own_problem(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-1", key="service:tracko")

    assert [found.key for found in problems.open_problems(tmp_path)] == [GITHUB, "service:tracko"]


def test_a_problem_nobody_waits_for_is_closed(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-2")

    problems.leave(tmp_path, "sp-1", at(10))
    assert [found.waiting for found in problems.open_problems(tmp_path)] == [("sp-2",)]

    problems.leave(tmp_path, "sp-2", at(20))
    assert problems.open_problems(tmp_path) == []
    assert stored(tmp_path)[GITHUB]["answered_at"] == at(20).isoformat()


def test_a_task_that_goes_leaves_every_problem_it_waited_for(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-1", key="service:tracko")

    problems.leave(tmp_path, "sp-1", at(10))

    assert problems.open_problems(tmp_path) == []


def test_a_service_that_answers_closes_its_problem_whoever_waits(tmp_path):
    wait(tmp_path, "sp-1")
    wait(tmp_path, "sp-2")

    problems.answered(tmp_path, GITHUB, at(10))
    problems.answered(tmp_path, GITHUB, at(500))        # already closed: the time it answered stays

    assert problems.open_problems(tmp_path) == []
    assert stored(tmp_path)[GITHUB]["waiting"] == []
    assert stored(tmp_path)[GITHUB]["answered_at"] == at(10).isoformat()


@pytest.mark.parametrize("kind", ["settings", "machine"])
def test_a_problem_of_settings_or_of_the_machine_stays_open_with_no_task(tmp_path, kind):
    wait(tmp_path, None, key=kind, kind=kind)
    wait(tmp_path, "sp-1", key=kind, kind=kind)

    problems.leave(tmp_path, "sp-1", at(10))

    assert [(found.key, found.waiting) for found in problems.open_problems(tmp_path)] == [(kind, ())]
    problems.answered(tmp_path, kind, at(20))
    assert problems.open_problems(tmp_path) == []


@pytest.mark.parametrize("after, since", [(599, 0), (600, 700)])
def test_a_failure_within_settle_is_the_same_problem(tmp_path, after, since):
    wait(tmp_path, "sp-1")
    rows = stored(tmp_path)
    rows[GITHUB]["shown"] = {"telegram": at(50).isoformat()}
    (tmp_path / "problems.json").write_text(json.dumps(rows))
    problems.answered(tmp_path, GITHUB, at(100))

    found = wait(tmp_path, "sp-2", 100 + after)

    assert found.since == at(since)
    assert found.answered_at is None
    assert found.waiting == ("sp-2",)
    assert found.shown == ({"telegram": at(50).isoformat()} if since == 0 else {})


def test_nothing_is_written_when_nothing_changes(tmp_path):
    problems.leave(tmp_path, "sp-1", NOON)
    problems.answered(tmp_path, GITHUB, NOON)

    assert problems.open_problems(tmp_path) == []
    assert not (tmp_path / "problems.json").exists()


def test_a_file_that_cannot_be_read_holds_no_problem(tmp_path):
    (tmp_path / "problems.json").write_text("{cut")

    assert problems.open_problems(tmp_path) == []
    assert wait(tmp_path, "sp-1").waiting == ("sp-1",)


def test_the_store_is_changed_under_its_lock(tmp_path):
    with problems.File(tmp_path).changing():
        with open(tmp_path / "problems.json.lock") as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("waits", ["busy", "stopping", "write held: outcome of x unknown", "write refused: x is open", "branch busy: demo#3"])
def test_a_step_that_called_nothing_says_nothing_of_the_service(tmp_path, waits):
    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")

    problems.stepped(SimpleNamespace(state=tmp_path), None, "demo#1", Outcome(Wait(waits)), at(10))

    assert [found.waiting for found in problems.open_problems(tmp_path)] == [("demo#1", "demo#2")]


# ---- where a problem is shown

SHOW = {"queue": 0, "inbox": 600, "telegram": 3600}


def show(state, seconds, table=SHOW):
    return problems.show(state, lambda problem: table, at(seconds))


def places(state):
    return sorted(problems.open_problems(state)[0].shown)


def test_a_place_is_marked_once_its_seconds_have_passed(tmp_path):
    wait(tmp_path, "sp-1")

    assert show(tmp_path, 0) and places(tmp_path) == ["queue"]
    assert not show(tmp_path, 599)
    assert show(tmp_path, 600) and places(tmp_path) == ["inbox", "queue"]
    assert show(tmp_path, 3600) and places(tmp_path) == ["inbox", "queue", "telegram"]
    assert problems.open_problems(tmp_path)[0].shown["inbox"] == at(600).isoformat()


def test_a_place_left_out_of_the_table_is_not_used(tmp_path):
    wait(tmp_path, "sp-1")

    show(tmp_path, 7200, {"queue": 0})

    assert places(tmp_path) == ["queue"]


def test_an_answered_problem_is_not_marked(tmp_path):
    wait(tmp_path, "sp-1")
    problems.leave(tmp_path, "sp-1", at(1))

    assert not show(tmp_path, 7200)


def test_what_was_seen_is_put_away_until_a_new_problem(tmp_path):
    wait(tmp_path, "sp-1")
    show(tmp_path, 600)
    assert [p.key for p in problems.visible(tmp_path, "inbox")] == [GITHUB]

    problems.seen(tmp_path, GITHUB, NOON, at(601))

    assert problems.visible(tmp_path, "inbox") == []
    assert [p.key for p in problems.visible(tmp_path, "queue")] == [GITHUB]


def test_seen_of_an_earlier_problem_puts_nothing_away(tmp_path):
    wait(tmp_path, "sp-1", 10)
    show(tmp_path, 700)

    problems.seen(tmp_path, GITHUB, NOON, at(701))

    assert [p.key for p in problems.visible(tmp_path, "inbox")] == [GITHUB]


@pytest.mark.parametrize("error, start", [("login", "the login is refused"), ("rate_limited", "rate limited"), ("transient", "does not answer")])
def test_the_reason_of_a_problem_says_what_is_wrong(error, start):
    assert problems.reason_of(error, "HTTP 401\nmore") == f"{start}: HTTP 401"


@pytest.mark.parametrize("text", ["queue = -1", "phone = 0", 'inbox = "soon"'])
def test_a_show_table_names_places_and_seconds(tmp_path, text):
    from vataga import shipped
    from vataga.engine import settings

    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(f"[sources.github]\nshow = {{ {text} }}\n")

    with pytest.raises(settings.SettingsError, match="sources.github.show"):
        settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def test_the_shipped_places(tmp_path):
    from vataga import shipped
    from vataga.engine import settings

    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text("[sources.github]\nshow = { queue = 5 }\n")
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)

    assert loaded.source_value("forgejo", "show") == SHOW
    assert loaded.source_value("github", "show") == {"queue": 5}        # replaces the shipped table whole
    assert loaded.source_value("github", "show_login") == {"queue": 0, "inbox": 0, "telegram": 0}
    assert loaded.source_value("github", "settle") == 600


# ---- what a task waits for

@pytest.mark.parametrize("text", ["queue = -1", "phone = 0"])
def test_the_show_table_of_a_cause_tasks_wait_for_names_places_and_seconds(tmp_path, text):
    from vataga import shipped
    from vataga.engine import settings

    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(f"[repairs]\nshow = {{ {text} }}\n")

    with pytest.raises(settings.SettingsError, match="repairs.show"):
        settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def intake(busy_until):
    """An intake whose accounts are refused until `busy_until`, None: none is."""
    from types import SimpleNamespace

    found = None if busy_until is None else SimpleNamespace(until=busy_until.timestamp())
    return SimpleNamespace(store=SimpleNamespace(busy=lambda account: found))


def engine_at(state):
    from vataga import shipped
    from vataga.engine import run, settings

    (state / "machine.toml").write_text("")
    (state / "engine.toml").write_text('[repositories.demo]\n')
    loaded = settings.load(None, state / "machine.toml", shipped=shipped.DIR)
    return run.Engine(loaded, "demo", None, None, None, None, state=state)


def outcome(wait_for):
    from vataga.engine import run
    from vataga.engine.decisions import Wait

    return run.Outcome(Wait(wait_for), None, "")


def test_the_git_remote_is_the_code_hosts_service(tmp_path):
    engine = engine_at(tmp_path)

    assert problems.service_of(engine, "git") == problems.service_of(engine, "github") == ("service:github:api.github.com:gh", "github")


def test_a_refused_account_opens_a_problem_and_a_full_window_of_our_own_does_not(tmp_path):
    engine = engine_at(tmp_path)

    problems.stepped(engine, intake(None), "demo#1", outcome("source github busy until 14:05"), NOON)
    assert problems.open_problems(tmp_path) == []

    problems.stepped(engine, intake(at(60)), "demo#1", outcome("source github busy until 14:05"), NOON)
    [found] = problems.open_problems(tmp_path)
    assert (found.name, found.waiting) == ("github", ("demo#1",))


@pytest.mark.parametrize("step, waits", [("waits for facts: github", True), ("github does not answer", True), ("checks pending", False)])
def test_only_a_step_that_got_past_the_service_stops_waiting_for_it(tmp_path, step, waits):
    wait(tmp_path, "demo#1")

    problems.stepped(engine_at(tmp_path), None, "demo#1", outcome(step), at(1))

    assert bool(problems.open_problems(tmp_path)) == waits


def test_a_step_that_gets_through_answers_the_service_for_every_task_that_waits(tmp_path):
    engine = engine_at(tmp_path)
    for ref in ("demo#1", "demo#2", "demo#3"):
        wait(tmp_path, ref)
    show(tmp_path, 0)
    shown = stored(tmp_path)[GITHUB]["shown"]

    problems.stepped(engine, None, "demo#1", outcome("checks pending"), at(10))

    assert problems.open_problems(tmp_path) == []
    wait(tmp_path, "demo#2", seconds=20)
    [found] = problems.open_problems(tmp_path)
    assert (found.since, found.shown, found.waiting) == (NOON, shown, ("demo#2",))


def test_a_pass_that_meets_a_failure_opens_the_problem_for_the_tasks_that_wait_for_its_keys(tmp_path):
    from types import SimpleNamespace

    from vataga.adapters.github.issues_transport import GitHubError
    from vataga.dispatch.adapters.serve import Core

    engine = engine_at(tmp_path)
    keys = [(SimpleNamespace(port="host"), "demo#1"), (SimpleNamespace(port="tracker"), "other#2"), (SimpleNamespace(port="git"), "demo#3")]
    core = SimpleNamespace(engine=lambda repository: engine, intake=SimpleNamespace(store=SimpleNamespace(wanted=lambda: keys)))

    Core.waits_for_sources(core, "demo", NOON.timestamp(), GitHubError("GitHub: 502", reason="transient"))

    [found] = problems.open_problems(tmp_path)
    assert (found.waiting, found.reason) == (("demo#1",), "does not answer: GitHub: 502")


def test_seen_answers_the_row_and_the_question_stays_open_for_the_phone(tmp_path):
    from types import SimpleNamespace

    from vataga.engine import inbox

    wait(tmp_path, "demo#1")
    show(tmp_path, 3600)
    [item] = inbox.problem_items(tmp_path, "inbox")
    daemon = SimpleNamespace(state=tmp_path, inbox_changed=False)

    inbox.answerer_of(item.qid)(daemon, item.qid, "seen", None)

    assert inbox.problem_items(tmp_path, "inbox") == [] and daemon.inbox_changed
    assert inbox.is_open(tmp_path, item.qid)
    problems.leave(tmp_path, "demo#1", at(3601))
    assert not inbox.is_open(tmp_path, item.qid)


def test_the_api_answers_the_problems_the_queue_shows(tmp_path):
    from types import SimpleNamespace

    from tests.engine.conftest import validator
    from vataga.engine import api

    wait(tmp_path, "demo#1")
    server = SimpleNamespace(daemon=SimpleNamespace(state=tmp_path))
    get = api.ROUTES[("GET", "/api/problems")]
    assert get(server, {}, {}, b"") == (200, [])

    show(tmp_path, 0)
    status, found = get(server, {}, {}, b"")

    validator("routes", "GET /api/problems", "200").validate(found)
    assert found == [{"key": GITHUB, "kind": "service", "name": "github", "reason": "502", "since": NOON.isoformat(),
                      "waiting": ["demo#1"], "repair": None}]


# ---- a workflow that does not load

BROKEN = '[repositories.alpha.workflows.task.edges."broken"]\nfrom = "worker"\nto = "nowhere"\n'


def machine(tmp_path, extra=""):
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text('[repositories.alpha]\nengine = "new"\ntracker = "fake:alpha"\n' + extra)
    return tmp_path / "machine.toml"


def daemon_at(tmp_path):
    from types import SimpleNamespace

    from vataga.engine import daemon

    return daemon.Daemon(tmp_path / "machine.toml", state=tmp_path / "state", log=lambda _: None,
                         connect=lambda loaded, repository: SimpleNamespace(loaded=loaded), clock=NOON.timestamp)


def rows(found, place):
    from vataga.engine import inbox

    return inbox.problem_items(found.state, place)


def test_settings_that_do_not_load_are_a_problem_until_they_load(tmp_path):
    from vataga.engine.journal import Journal

    machine(tmp_path, BROKEN)
    found = daemon_at(tmp_path)
    assert found.engine("alpha") is None and found.inbox_changed

    [problem] = problems.open_problems(found.state)     # shown at once in every place, with no task waiting
    assert (problem.key, problem.kind, problem.name, problem.waiting) == ("settings:alpha", "settings", "alpha", ())
    assert "nowhere" in problem.reason and sorted(problem.shown) == ["inbox", "queue", "telegram"]
    for place in ("inbox", "telegram"):
        [row] = rows(found, place)
        assert (row.reference, row.step) == ("alpha#0", "settings do not load") and "nowhere" in row.output
    assert Journal("alpha", 0, found.state).read() == []        # no notice beside it

    assert found.answer_tap(rows(found, "inbox")[0].qid, "seen", "owner") == "ok"
    found.engine("alpha")
    assert rows(found, "inbox") == [] and problems.open_problems(found.state)[0].since == problem.since

    machine(tmp_path)
    found.reload(force=True)
    assert found.engine("alpha") is not None
    assert problems.open_problems(found.state) == []

    machine(tmp_path, BROKEN)       # no `settle` for settings: broken again is a new problem, told again
    found.reload(force=True)
    found.engine("alpha")
    assert len(rows(found, "inbox")) == 1


def test_the_problem_of_a_repository_no_longer_served_is_closed(tmp_path):
    machine(tmp_path, BROKEN)
    found = daemon_at(tmp_path)
    found.engine("alpha")

    (tmp_path / "engine.toml").write_text("")
    found.reload(force=True)
    found.show_problems()

    assert problems.open_problems(found.state) == []


@pytest.mark.parametrize("broken", [True, False])
def test_the_notice_an_earlier_engine_left_is_closed(tmp_path, broken):
    from vataga.engine import daemon, inbox
    from vataga.engine.journal import Journal

    machine(tmp_path, BROKEN if broken else "")
    state = tmp_path / "state"
    Journal("alpha", 0, state).append({"asked": daemon.UNLOADED, "token": daemon.UNLOADED_TOKEN, "options": {}, "head": None,
                                       "reason": "nowhere", "source": "daemon"})

    daemon_at(tmp_path).engine("alpha")

    assert inbox.open_ask_of(Journal("alpha", 0, state).read(), daemon.UNLOADED_TOKEN, daemon.UNLOADED) is None


def test_the_cli_answers_a_problem_by_its_id(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from vataga import cli

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    wait(None, None, key="settings:alpha", kind="settings")
    problems.show(None, lambda problem: SHOW, at(3600))
    qid = f"problem:settings:alpha@{NOON.isoformat()}"
    args = SimpleNamespace(reference=qid, config=machine(tmp_path), option="seen", text=None, words=None)

    assert cli.run_engine_answer(args) == 0
    assert problems.visible(None, "inbox") == []
    assert cli.run_engine_answer(SimpleNamespace(**{**vars(args), "option": None})) == 2


# ---- one call at a time for a service that is down

@pytest.mark.parametrize("ref, asking, may", [
    ("demo#2", set(), True),                  # nobody asks: it is the one call
    ("demo#2", {"demo#1"}, False),            # another task that waits for the account is asking
    ("demo#1", {"demo#1"}, True),             # its own step does not hold it back
    ("demo#9", {"demo#1"}, True),             # it waits for no problem
    ("demo#2", {"demo#9"}, True),             # who asks waits for no problem of this account
])
def test_a_service_that_is_down_is_asked_by_one_task_at_a_time(tmp_path, ref, asking, may):
    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")

    assert cases.may_ask(problems.open_problems(tmp_path), ref, asking) == may


def test_the_next_task_asks_once_the_call_has_ended_and_an_answered_service_holds_nobody(tmp_path):
    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")
    assert cases.may_ask(problems.open_problems(tmp_path), "demo#2", set())

    problems.answered(tmp_path, GITHUB, at(1))

    assert cases.may_ask(problems.open_problems(tmp_path), "demo#2", {"demo#1"})


@pytest.mark.parametrize("kind", ["settings", "machine"])
def test_only_a_service_limits_the_calls(tmp_path, kind):
    wait(tmp_path, "demo#1", key=f"{kind}:x", kind=kind)
    wait(tmp_path, "demo#2", key=f"{kind}:x", kind=kind)

    assert cases.may_ask(problems.open_problems(tmp_path), "demo#2", {"demo#1"})


def test_the_core_takes_one_of_the_tasks_that_wait_for_a_service(tmp_path):
    from vataga.dispatch.adapters.store import Store
    from vataga.dispatch.application import leases, ready
    from vataga.dispatch.domain.lease import Executor

    store = Store(tmp_path / "core.db", 60)
    for reference in ("demo#1", "demo#2", "demo#3"):
        ready.record_event(store, "changed", "demo", reference, {}, 100.0)
    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")
    found = problems.open_problems(tmp_path)

    taken = leases.take_ready(store, Executor("m", "e"), {"demo": 3}, 200.0,
                              may=lambda reference, before: cases.may_ask(found, reference, before))

    assert sorted(lease.reference for lease in taken) == ["demo#1", "demo#3"]
    assert [item.reference for item in store.ready(200.0)] == ["demo#2"]      # it stays ready and waits
    store.close()


def test_the_daemon_leaves_a_task_woken_while_another_asks_its_service(tmp_path):
    from types import SimpleNamespace

    from vataga.engine.daemon import Daemon

    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")
    daemon = SimpleNamespace(state=tmp_path, busy={"demo#1": None})

    assert Daemon.another_asks(daemon, problems.open_problems(tmp_path), "demo#2")
    daemon.busy.clear()
    assert not Daemon.another_asks(daemon, problems.open_problems(tmp_path), "demo#2")


# ---- a held write of a service that is down

def held_op(port, written):
    from vataga.engine.writes import ledger
    from vataga.engine.writes.scopes import Op

    return ledger.OpenOp(Op("op-1", "demo", port, "push", ("branch:x",), (0, "", 0), "d", {}), "demo#1", written.isoformat(), False)


@pytest.mark.parametrize("port", ["git", "host"])
def test_a_write_of_a_down_service_has_no_notice_and_counts_from_the_answer(tmp_path, monkeypatch, port):
    from vataga.engine.writes import held, ledger

    engine = engine_at(tmp_path)
    monkeypatch.setattr(ledger, "open_ops", lambda state, repository: [held_op(port, NOON)])
    key, _ = problems.service_of(engine, "github")
    wait(tmp_path, "demo#1", key=key)
    sync = lambda seconds: held.sync(tmp_path, "demo", 600, at(seconds).timestamp(), problems.writes_count_from(engine))

    assert not sync(7200)                        # the service is down
    problems.answered(tmp_path, key, at(7200))
    assert not sync(7800)                        # 600 seconds after the answer: not longer than them
    assert sync(7801)


def test_a_write_of_another_service_is_noticed_as_ever(tmp_path, monkeypatch):
    from vataga.engine.writes import held, ledger

    engine = engine_at(tmp_path)
    monkeypatch.setattr(ledger, "open_ops", lambda state, repository: [held_op("git", NOON)])
    wait(tmp_path, "demo#1", key="service:tracko:x")

    assert held.sync(tmp_path, "demo", 600, at(601).timestamp(), problems.writes_count_from(engine))


@pytest.mark.parametrize("answered, counted", [(None, None), (-5, 0), (50, 50)])      # None: the service is still down
def test_the_time_of_a_held_write_counts_from_the_later_of_the_write_and_the_answer(tmp_path, answered, counted):
    wait(tmp_path, "demo#1")
    if answered is not None:
        problems.answered(tmp_path, GITHUB, at(answered))

    assert cases.counts_from(problems.File(tmp_path), GITHUB, NOON) == (None if counted is None else at(counted))


def test_a_write_counts_from_when_it_was_made_where_no_problem_is_known(tmp_path):
    assert cases.counts_from(problems.File(tmp_path), GITHUB, NOON) == NOON


def test_a_task_of_a_repository_no_longer_served_waits_for_no_service(tmp_path):
    wait(tmp_path, "gone#1")
    wait(tmp_path, "demo#1")

    problems.keep_served(tmp_path, {"demo"}, at(10))
    assert [found.waiting for found in problems.open_problems(tmp_path)] == [("demo#1",)]

    problems.keep_served(tmp_path, set(), at(20))
    assert problems.open_problems(tmp_path) == []


def test_a_step_cut_off_by_a_service_opens_its_problem_though_the_repository_has_no_engine_any_more(tmp_path):
    from types import SimpleNamespace

    from vataga.adapters.github.issues_transport import GitHubError
    from vataga.dispatch.adapters.serve import Core, Flight

    error = GitHubError("GitHub: 502", reason="transient")
    error.failed_step = ("push", None)
    ref = SimpleNamespace(repository="demo", name=lambda: "1")
    flight = Flight(SimpleNamespace(reference="demo#1"), ref, engine_at(tmp_path), None, 0)
    core = SimpleNamespace(state=tmp_path, log=lambda line: None, value=lambda key: 60, engine=lambda repository: None)

    Core.failed(core, flight, error, NOON.timestamp())

    [found] = problems.open_problems(tmp_path)
    assert (found.name, found.waiting) == ("github", ("demo#1",))


@pytest.mark.parametrize("gave_up, decision", [(True, "ask"), (False, "step")])
def test_a_runner_reports_a_step_that_raised_of_its_task_as_the_tasks_own_failure(tmp_path, gave_up, decision):
    """Without the mark the hub takes the report for a step that got through, and answers the service's problem."""
    from types import SimpleNamespace

    from vataga.dispatch.adapters.serve import Core, Flight

    error = RuntimeError("boom")
    error.failed_step = ("push", None)
    ref = SimpleNamespace(repository="demo", name=lambda: "1")
    lease = SimpleNamespace(reference="demo#1", generation=(1, 1))
    core = SimpleNamespace(state=tmp_path, log=lambda line: None, value=lambda key: 60, started_at=None,
                           give_up=lambda *args: gave_up, remote=object(), unreported={}, send_reports=lambda: None)

    outcome = Core.failed(core, Flight(lease, ref, engine_at(tmp_path), None, 0), error, NOON.timestamp())
    Core.applied(core, lease, outcome, NOON.timestamp())

    report = core.unreported["demo#1"]["outcome"]
    assert (report["decision"], report["own_failure"]) == (decision, True)


def test_the_row_of_a_problem_one_task_waits_for_says_so_of_one_task(tmp_path):
    from vataga.engine import inbox

    wait(tmp_path, "demo#1")
    show(tmp_path, 0, {"inbox": 0})

    [item] = inbox.problem_items(tmp_path, "inbox")
    assert "github: 1 task waits" in repr(item)


# ---- a problem's row is answered on a hub that relays the questions of its runners

def shown_problem(state):
    from vataga.engine import inbox

    wait(state, "demo#1")
    show(state, 3600)
    [item] = inbox.problem_items(state, "inbox")
    return item.qid


def test_a_tap_of_seen_answers_the_problem(tmp_path):
    from vataga.engine import inbox
    from vataga.engine.daemon import Daemon

    daemon = SimpleNamespace(state=tmp_path, inbox_changed=False)

    assert Daemon.answer_tap(daemon, shown_problem(tmp_path), "e:seen", "owner") == "ok"
    assert inbox.problem_items(tmp_path, "inbox") == []


def test_the_apis_answer_of_seen_answers_the_problem(tmp_path):
    from vataga.engine import api, inbox

    server = SimpleNamespace(daemon=SimpleNamespace(state=tmp_path, inbox_changed=False))
    body = json.dumps({"qid": shown_problem(tmp_path), "option": "seen"}).encode()

    assert api.post_answer(server, {}, {}, body) == (200, {"ok": True})
    assert inbox.problem_items(tmp_path, "inbox") == []


def test_a_runner_steps_one_of_its_held_tasks_that_wait_for_a_service(tmp_path):
    from vataga.dispatch.adapters.serve import Core
    from vataga.dispatch.adapters.store import Store
    from vataga.dispatch.application import ready
    from vataga.dispatch.domain.lease import Executor, Lease

    store = Store(tmp_path / "core.db", 60)
    executor = Executor("m", 1)
    for reference in ("demo#1", "demo#2", "demo#3"):
        ready.record_event(store, "changed", "demo", reference, {}, 100.0)
        with store.transaction() as tx:
            tx.put_lease(Lease(reference, executor, (1, "m", 1), 100.0, 900.0))
    wait(tmp_path, "demo#1")
    wait(tmp_path, "demo#2")
    started, flights = [], {}

    def start(lease, now):
        started.append(lease.reference)
        flights[lease.reference] = None

    core = SimpleNamespace(store=store, executor=executor, flights=flights, unreported={}, held_slots=lambda: 0, value=lambda key: 3,
                           unheld_rank=list, start_step=start, remote=lambda what, body: (200, {}), as_executor=lambda: {}, may_start=lambda repository: True)

    Core.dispatch_leased(core, {"demo": 3}, problems.open_problems(tmp_path), 200.0)

    assert sorted(started) == ["demo#1", "demo#3"]
    store.close()


# ---- held providers

def hold_of(kind="limit", seconds=0, streak=1, reason="HTTP 429"):
    return SimpleNamespace(kind=kind, reason=reason, at=at(seconds), streak=streak)


def of_holds(waits, **holds):
    return rules.held_providers(waits, {model.replace("_", ":"): hold for model, hold in holds.items()}.get, lambda provider: provider)


def test_the_tasks_whose_closed_models_are_all_held_wait_for_each_of_their_providers():
    found = of_holds([("sp-1", ["nous:solar", "laptop:qwen"]), ("sp-2", ["nous:solar"])], nous_solar=hold_of(), laptop_qwen=hold_of())

    assert {provider: refs for provider, (_, _, refs) in found.items()} == {"nous": ("sp-1", "sp-2"), "laptop": ("sp-1",)}


def test_a_task_with_one_model_no_longer_held_waits_for_no_provider():
    assert of_holds([("sp-1", ["nous:solar", "laptop:qwen"])], nous_solar=hold_of()) == {}


def test_a_task_with_no_held_model_waits_for_no_provider():
    assert of_holds([("sp-1", [])]) == {}


def test_a_provider_whose_run_succeeded_since_the_hold_has_no_problem():
    found = of_holds([("sp-1", ["nous:solar", "laptop:qwen"])], nous_solar=hold_of(streak=0), laptop_qwen=hold_of())

    assert list(found) == ["laptop"]


def test_a_refused_login_is_the_reason_before_an_earlier_limit():
    found = of_holds([("sp-1", ["nous:solar", "nous:hermes"])], nous_solar=hold_of(), nous_hermes=hold_of("auth", 5, reason="401"))

    assert found["nous"][1] == "the login is refused: 401"


@pytest.mark.parametrize("kind, reason", [("limit", "rate limited: HTTP 429"), ("unavailable", "does not answer: HTTP 429")])
def test_the_reason_says_what_the_hold_is_for(kind, reason):
    assert of_holds([("sp-1", ["nous:solar"])], nous_solar=hold_of(kind))["nous"][1] == reason


def test_two_providers_of_one_account_are_one_problem():
    holds = {"nous:solar": hold_of(), "backup:qwen": hold_of("unavailable", 5)}

    found = rules.held_providers([("sp-1", ["nous:solar", "backup:qwen"])], holds.get, lambda provider: "me")

    assert found == {"me": ("nous", "rate limited: HTTP 429", ("sp-1",))}


def held(state, found, seconds=0, ours=("service:nous",)):
    return cases.held(problems.File(state), found, set(ours), at(seconds))


def test_a_held_provider_is_one_problem_with_the_tasks_that_wait_now(tmp_path):
    assert held(tmp_path, {"service:nous": ("nous", "rate limited", ("a#1", "b#2"), 600)})
    assert held(tmp_path, {"service:nous": ("nous", "rate limited", ("b#2",), 600)}, 5)

    [found] = problems.open_problems(tmp_path)

    assert (found.kind, found.name, found.waiting, found.since) == ("service", "nous", ("b#2",), NOON)


def test_the_problem_of_a_provider_nobody_waits_for_is_answered_and_no_other(tmp_path):
    held(tmp_path, {"service:nous": ("nous", "rate limited", ("a#1",), 600)})
    wait(tmp_path, "a#1")

    assert held(tmp_path, {}, 10)
    assert not held(tmp_path, {}, 20)

    assert [found.key for found in problems.open_problems(tmp_path)] == [GITHUB]


def test_a_step_that_gets_through_does_not_answer_a_kept_problem(tmp_path):
    wait(tmp_path, "sp-1", key="service:nous")
    wait(tmp_path, "sp-1")

    problems.passed(tmp_path, "sp-1", at(10), keep={"service:nous"})

    assert [found.key for found in problems.open_problems(tmp_path)] == ["service:nous"]


def loaded_with(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(text)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


NOUS = '[providers.nous]\nkind = "api_key"\nbudget = 10\nspent = 0\n'


def test_a_provider_is_shown_and_settles_as_the_default_source_unless_it_says_otherwise(tmp_path):
    assert loaded_with(tmp_path, NOUS).provider_problem_value("nous", "settle") == 600
    own = loaded_with(tmp_path, NOUS + "show = { queue = 0 }\nsettle = 5\n")
    assert (own.provider_problem_value("nous", "show"), own.provider_problem_value("nous", "settle")) == ({"queue": 0}, 5)


@pytest.mark.parametrize("line", ["show = { mail = 0 }", "show_login = { inbox = -1 }"])
def test_a_place_or_a_time_of_a_provider_that_is_none_stops_the_load(tmp_path, line):
    with pytest.raises(settings.SettingsError, match=r"providers\.nous\.show"):
        loaded_with(tmp_path, NOUS + line + "\n")


@pytest.mark.parametrize("reason, shown", [("rate limited: 429", []), ("the login is refused: 401", ["nous"])])
def test_the_problem_of_a_provider_is_shown_by_its_own_table(tmp_path, reason, shown):
    wait(tmp_path, "sp-1", key="service:nous", reason=reason)
    problems.answered(tmp_path, "service:nous", at(1))
    problems.wait(tmp_path, "service:nous", "service", "nous", reason, "sp-1", at(2), 600)

    problems.show_by(tmp_path, loaded_with(tmp_path, NOUS), at(3))

    assert [found.name for found in problems.visible(tmp_path, "inbox")] == shown


# ---- the release of a hold from the row of its problem

SHARED = NOUS + 'account = "me"\n[providers.backup]\nkind = "api_key"\nbudget = 10\nspent = 0\naccount = "me"\n' \
    + '[providers.laptop]\nkind = "api_key"\nbudget = 10\nspent = 0\n'


def hold_models(state, loaded, *models):
    for model in models:
        holds.hold(state, loaded, model, {"kind": "auth", "scope": "model" if ":" in model else "provider", "detail": "401"}, "h", NOON)


def wait_for_nous(state, key):
    problems.wait(state, key, "service", "nous", "the login is refused", "sp-1", NOON, 600)


def refused_login(tmp_path):
    """The problem of the account `me`, its two providers held, and a hold of another account beside it; the daemon to answer through."""
    loaded = loaded_with(tmp_path, SHARED)
    hold_models(tmp_path, loaded, "nous:solar", "backup", "laptop")
    wait_for_nous(tmp_path, "service:me")
    daemon = SimpleNamespace(state=tmp_path, loaded=loaded, inbox_changed=False)
    [found] = problems.open_problems(tmp_path)
    return daemon, inbox.problem_qid(found)


def held_keys(state):
    return [one.key for one in holds.all_holds(state, NOON)]


def test_the_row_of_a_held_provider_offers_release_and_of_another_service_only_seen(tmp_path):
    loaded = loaded_with(tmp_path, NOUS)
    hold_models(tmp_path, loaded, "nous:solar")
    for key, name in (("service:nous", "nous"), (GITHUB, "github")):
        problems.wait(tmp_path, key, "service", name, "the login is refused", "demo#1", NOON, 600)
    problems.show(tmp_path, lambda problem: {"inbox": 0}, NOON)

    rows = {row.title: row.options for row in inbox.problem_items(tmp_path, "inbox")}

    assert rows == {"nous": ["release", "seen"], "github": ["seen"]}


def test_release_lets_go_the_holds_of_every_provider_of_the_account(tmp_path):
    daemon, qid = refused_login(tmp_path)

    inbox.answerer_of(qid)(daemon, qid, "release", None)

    assert held_keys(tmp_path) == ["laptop"] and daemon.inbox_changed
    problems.held_providers(tmp_path, daemon.loaded, [("sp-1", ["nous:solar"])], lambda model: holds.held(tmp_path, model, NOON), at(5))
    assert problems.open_problems(tmp_path) == []


def test_release_of_an_earlier_problem_keeps_the_holds(tmp_path):
    daemon, qid = refused_login(tmp_path)
    problems.answered(tmp_path, "service:me", at(1))
    problems.wait(tmp_path, "service:me", "service", "nous", "rate limited", "sp-1", at(1000), 600)

    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.answer_problem(daemon, qid, "release")

    assert held_keys(tmp_path) == ["backup", "laptop", "nous:solar"]


def test_release_is_no_option_of_a_problem_with_no_hold(tmp_path):
    wait(tmp_path, "sp-1")
    [found] = problems.open_problems(tmp_path)
    daemon = SimpleNamespace(state=tmp_path, loaded=loaded_with(tmp_path, NOUS), inbox_changed=False)

    with pytest.raises(inbox.BadOption) as refused:
        inbox.answer_problem(daemon, inbox.problem_qid(found), "release")

    assert refused.value.options == ["seen"]


def test_the_command_releases_the_holds_of_a_problem(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    state = state_root()
    loaded = loaded_with(tmp_path, NOUS)
    hold_models(state, loaded, "nous:solar")
    wait_for_nous(state, "service:nous")
    [found] = problems.open_problems(state)

    code = cli.run_engine_answer(SimpleNamespace(reference=inbox.problem_qid(found), config=tmp_path / "machine.toml",
                                                 option="release", text=None, words=None))

    assert code == 0, capsys.readouterr().err
    assert held_keys(state) == []


# ---- the problems runners report

def of_runner(key=GITHUB, kind="service", name="github", reason="502", seconds=0, waiting=("sp-9",)):
    return cases.Problem(key, kind, name, reason, at(seconds), waiting=tuple(waiting))


def reported(state, reports, seconds=0, settle=600):
    return cases.reported(problems.File(state), reports, lambda problem: settle, at(seconds))


def test_a_service_runners_report_is_one_problem_with_the_tasks_of_all_of_them(tmp_path):
    reported(tmp_path, {"beta": [of_runner(seconds=30)], "gamma": [of_runner(seconds=10, waiting=("sp-7",),
                                                                                reason="the login is refused: 401")]}, 40)

    [found] = problems.open_problems(tmp_path)

    assert (found.key, found.name, found.since, found.reason) == (GITHUB, "github", at(10), "the login is refused: 401")
    assert found.waiting == () and found.tasks == ("sp-9", "sp-7")


@pytest.mark.parametrize("kind", ["machine", "engine", "settings"])
def test_a_problem_of_another_kind_is_one_for_each_machine_and_names_it(tmp_path, kind):
    one = of_runner(key="disk", kind=kind, name="disk")

    reported(tmp_path, {"beta": [one], "gamma": [one]})

    assert [(found.key, found.name) for found in problems.open_problems(tmp_path)] == [("disk:beta", "disk on beta"),
                                                                                      ("disk:gamma", "disk on gamma")]


def test_a_problem_no_runner_reports_any_more_is_answered(tmp_path):
    reported(tmp_path, {"beta": [of_runner()]})

    assert reported(tmp_path, {}, 10)

    assert problems.open_problems(tmp_path) == []
    assert stored(tmp_path)[GITHUB]["answered_at"] == at(10).isoformat()


def test_what_answers_here_does_not_close_the_problem_a_runner_still_reports(tmp_path):
    wait(tmp_path, "sp-1")
    reported(tmp_path, {"beta": [of_runner(seconds=5)]}, 5)

    problems.answered(tmp_path, GITHUB, at(10))

    [found] = problems.open_problems(tmp_path)
    assert (found.since, found.waiting, found.tasks) == (NOON, (), ("sp-9",))


def test_a_problem_here_stays_when_the_runner_stops_reporting_it(tmp_path):
    wait(tmp_path, "sp-1", reason="timeout")
    reported(tmp_path, {"beta": [of_runner()]})

    reported(tmp_path, {}, 10)

    [found] = problems.open_problems(tmp_path)
    assert (found.reason, found.tasks) == ("timeout", ("sp-1",))


@pytest.mark.parametrize("after, since, shown", [(599, 0, {"queue": NOON.isoformat()}), (600, 700, {})])
def test_a_report_within_settle_is_the_same_problem(tmp_path, after, since, shown):
    reported(tmp_path, {"beta": [of_runner()]})
    problems.show(tmp_path, lambda problem: {"queue": 0}, NOON)
    reported(tmp_path, {}, 100)

    reported(tmp_path, {"beta": [of_runner(seconds=700)]}, 100 + after)

    [found] = problems.open_problems(tmp_path)
    assert (found.since, found.shown) == (at(since), shown)


def test_a_service_only_a_runner_reports_down_holds_no_write_of_the_hub(tmp_path):
    reported(tmp_path, {"beta": [of_runner()]})

    assert cases.counts_from(problems.File(tmp_path), GITHUB, at(5)) == at(5)


def test_the_same_report_again_changes_nothing(tmp_path):
    assert reported(tmp_path, {"beta": [of_runner()]})
    assert not reported(tmp_path, {"beta": [of_runner()]}, 10)


@pytest.mark.parametrize("still", [{"beta": [of_runner()]}, {}])
def test_a_write_counts_from_the_answer_the_hub_met_whatever_a_runner_still_reports(tmp_path, still):
    wait(tmp_path, "sp-1")
    reported(tmp_path, {"beta": [of_runner()]})

    problems.passed(tmp_path, "sp-1", at(3600))
    reported(tmp_path, still, 7200)

    assert cases.counts_from(problems.File(tmp_path), GITHUB, at(5)) == at(3600)


def test_the_hub_that_meets_the_service_again_holds_its_writes_again(tmp_path):
    wait(tmp_path, "sp-1")
    reported(tmp_path, {"beta": [of_runner()]})
    problems.answered(tmp_path, GITHUB, at(3600))

    wait(tmp_path, "sp-2", 4000)

    assert cases.counts_from(problems.File(tmp_path), GITHUB, at(5)) is None


def test_a_runner_back_with_the_same_problem_has_it_still(tmp_path):
    reported(tmp_path, {"beta": [of_runner()]})
    problems.show(tmp_path, lambda problem: {"queue": 0}, NOON)
    reported(tmp_path, {}, 100, settle=0)

    reported(tmp_path, {"beta": [of_runner()]}, 5000, settle=0)

    [found] = problems.open_problems(tmp_path)
    assert (found.since, found.shown) == (NOON, {"queue": NOON.isoformat()})


def test_a_local_task_leaving_records_the_answer_while_a_runner_reports():
    local = rules.met(None, GITHUB, "service", "github", "502", "sp-1", at(0), 600)
    combined = rules.reported(local, of_runner(), {"beta": ("sp-9",)}, at(5), 600)

    remaining = rules.left(combined, "sp-1", at(3600))

    assert rules.counts_from(remaining, at(5)) == at(3600)
