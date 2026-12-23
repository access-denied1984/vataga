"""Steps of the `@task-1296` scenarios of `product/intake/budget.feature`.

The budget is the real `Account` and `FactStore` of a scene, the clock a number the steps move: nothing sleeps and nothing waits. A request of a source
is what a `Wire` makes: a port over a fake of the world that calls its meter before each request the real adapter would send, as a transport does,
and does the fake's work after the last one. Where a scenario needs the transport itself (the pages of a list, the headers of an answer) the real
GitHub adapter runs over a fake network. The step of a task is `run.step` on an engine whose ports are `Cached(Gated(Wire))`.
"""
import re
from pathlib import Path
import time
from collections import namedtuple
from datetime import datetime
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga.adapters.github.issues_transport import Transport
from vataga.dispatch.application.ready import after
from vataga.engine import application, daemon, inbox, run, settings
from vataga.engine.adapters.github import GitHubTracker
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.ports import QueueEntry, Task
from vataga.engine.refs import Ref
from vataga.engine.writes import context, gate, ledger, scopes, verify
from vataga.intake.adapters.store import FactStore
from vataga.intake.adapters.wrapped import Intake
from vataga.intake.application.budget import make_busy
from vataga.intake.domain.budget import RateLimited
from vataga.intake.domain.cache import Key
from vataga.ports.tracker import TrackerError
from tests.product.steps import cache_steps
from tests.product.steps.cache_steps import PassTracker, QuietHost, card, discovery, settle, step_of, waits_for_facts, warm
from tests.product.steps.workflow_steps import REFERENCE, journal, serve, settings_of, step_until_it_waits
from tests.product.world import REPOSITORY, Tracker, World

T0 = datetime(2026, 12, 23, 14, 0).timestamp()      # 14:00 local time: the scenarios name 14:05
T1405 = T0 + 300
GITHUB = "api.github.com"
Request = namedtuple("Request", "port method http reads writing")


# ---- the requests a port makes

class Paused(BaseException):
    """The scene stops a step where it is about to make a write, to set the account as the scenario says; the step goes on when it is stepped again."""


class Wire:
    """`port` (a fake of the world) as a transport-backed adapter: `plans[method]` is the requests the real adapter makes, `[(http method, reads)]`; each
    is metered before it is sent, and `log` holds what was sent. The fake's work is done after the last request; `stages[method]`, a list with one
    function per request, does it request by request instead (a write cut in its middle has done the stages before the refused one)."""

    def __init__(self, port, kind, plans, log, stages=None):
        self._port, self._kind, self._plans, self._log, self._stages, self.meter = port, kind, plans, log, stages or {}, None

    def set_meter(self, meter):
        self.meter = meter

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found) or name in PURE:
            return found

        def call(*args, **kwargs):
            done = None
            for index, (http, reads) in enumerate(self._plans.get(name, [("GET", False)])):
                if self.meter is not None:
                    self.meter(http, reads)
                self._log.append(Request(self._kind, name, http, reads, context.writing()))
                if name in self._stages:
                    done = self._stages[name][index](self._port, *args, **kwargs)
                if self.meter is not None:
                    self.meter.changed(http, reads)
            return done if name in self._stages else found(*args, **kwargs)
        return call


PURE = {"closing_reference", "supports", "lists", "answers"}
TRACKER_PLANS = {"close": [("GET", False), ("PATCH", False)], "set_status": [("GET", False), ("POST", False)], "split": [("POST", False), ("POST", False)],
                 "add_blocker": [("POST", False)], "comment": [("POST", False)], "create_task": [("POST", False)]}
HOST_PLANS = {"merge": [("GET", False), ("PUT", False)], "open_pr": [("POST", False)], "edit_pr": [("PATCH", False)], "close_pr": [("POST", False), ("PATCH", False)],
              "retarget": [("PATCH", False)], "threads": [("POST", True)], "post_review": [("POST", False)], "reply": [("POST", False)]}


class Hold:
    """The port outside the gate: a call of a held method stops the scene's step (`Paused`) before anything is admitted."""

    def __init__(self, port, held, before=lambda: None):
        self._port, self._held, self._before = port, held, before

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if name in self._held and callable(found):
            def call(*args, **kwargs):
                if name in self._held:
                    self._before()
                    raise Paused(name)
                return found(*args, **kwargs)
            return call
        return found


class Split(Tracker):
    """A tracker whose `split` posts each task and then links it: two requests, the first of which already shows the task as a part."""

    def __init__(self, w):
        super().__init__(w)
        self.posted = {}

    def post(self, number, tasks):
        self.posted[number] = [100 + len(self.w.filed) + i for i, _ in enumerate(tasks)]
        for task, new in zip(tasks, self.posted[number]):
            self.w.filed[new] = (task["title"], task["body"])
            self.w.states[new], self.w.blockers[new] = "open", []
        self.w.created += [(number, task["title"]) for task in tasks]

    def link(self, number, tasks):
        return list(self.posted[number])

    def epic_tasks(self, id):
        return [*self.w.members.get(id, []), *self.posted.get(id, [])]

    def linked_parts(self, number):
        return self.epic_tasks(str(number))


def sleeps(monkeypatch):
    """Whatever sleeps is noted: a scenario that says "nothing slept" holds the list empty."""
    slept = []
    monkeypatch.setattr(time, "sleep", lambda seconds: slept.append(seconds))
    return slept


# ---- the scene

def budget_text(requests, window, reserve=0):
    return f"[sources.github.budget]\nrequests = {requests}\nwindow = {window}\nwrites_reserve = {reserve}\n"


def plan(scene):
    if not hasattr(scene, "budget_plan"):
        scene.budget_plan = SimpleNamespace(extra="", spent=0, reserve_told=None, full_until=None, room=None, aged=None, parallel=None, verdicts={})
    return scene.budget_plan


def at(clock):
    return lambda: clock[0]


def install(scene, ctx, plans=None, stages=None, split=False):
    """The cache, the budget and the wires on the engine of `ctx` (the daemon over the fake world): its ports become `Hold(Gated(Wire))`."""
    engine, clock = ctx.engine, [T0]
    store = FactStore(scene.tmp / "core" / "core.db")
    wires = []
    if split:
        engine.tracker = Split(ctx.world)
    engine.tracker = Wire(engine.tracker, "tracker", {**TRACKER_PLANS, **(plans or {})}, wires, stages)
    engine.host = Wire(engine.host, "host", HOST_PLANS, wires)
    gate.protect(engine, gate.LocalWriter(engine.state))
    held, fresh = set(), []

    def note_fresh():       # `Cached` makes stale what a write that raised touched: a pause is no write, so the scene puts back what was fresh
        fresh[:] = [row[0] for row in store.connection().execute("SELECT key FROM facts WHERE stale = 0")]
    engine.tracker, engine.host = Hold(engine.tracker, held, note_fresh), Hold(engine.host, held, note_fresh)
    engine.intake = Intake(store, at(clock), log=scene.log.append)
    cw = SimpleNamespace(engine=engine, store=store, log=[], clock=clock, intake=engine.intake, outcome=None, readied=[], shown={}, ref=Ref(engine.repository, "task", "1", ""),
                         ctx=ctx, wires=wires, held=held, fresh=fresh, found=None)
    scene.cw = cw
    scene.stores.append(store)
    return cw


@pytest.fixture
def budget_scene(scene, monkeypatch):
    scene.stores, scene.log, scene.slept = [], [], sleeps(monkeypatch)
    yield scene
    for store in scene.stores:
        store.close()


def account_of(cw, kind="tracker"):
    return cw.intake.account(cw.engine, kind)


def reset_window(cw, spent=0, at=None, kind="tracker"):
    """The account of the engine has `spent` requests in its window, all spent at `at` (default: now); what was spent before is forgotten."""
    account = account_of(cw, kind)
    db = cw.store.connection()
    db.execute("DELETE FROM spent WHERE account = ?", (account.name,))
    for _ in range(spent):
        db.execute("INSERT INTO spent VALUES (?, ?)", (account.name, cw.clock[0] if at is None else at))
    return account


def budget_of(cw):
    return account_of(cw).budget()


def sent(cw, port=None, method=None):
    return [request for request in cw.wires if (port is None or request.port == port) and (method is None or request.method == method)]


PARTS = 2
SPLIT_PATH = (Path(__file__).parents[2] / "fixtures" / "split_path.toml").read_text(encoding="utf-8")      # the path of a worker's `split` through the splitter to `split task`


def world(scene, verdicts=None, queue=True, extra=""):
    """The daemon over the fake world with the budget of the scenario's settings, its ports made by `install`."""
    scene.ctx = serve(scene.tmp, verdicts or plan(scene).verdicts, extra=extra)
    return scene.ctx


def begin(cw, scene):
    """The scenario's settings (its budget) take effect from here: what the scene did to get to its start is not counted against them."""
    if plan(scene).extra:
        settings_of(cw.ctx, plan(scene).extra)
    return cw


# ---- rule: every request of an account is spent from its budget

class Net:
    """GitHub over a fake `fetch`: each request is noted with the time of the scene's clock; an issue answers by its number, a list by pages."""

    def __init__(self, clock):
        self.clock, self.requests, self.pages, self.remaining = clock, [], {}, None

    def __call__(self, method, url, headers, body):
        import json
        self.requests.append((self.clock[0], method, url))
        head = {} if self.remaining is None else {"x-ratelimit-remaining": str(self.remaining[0]), "x-ratelimit-reset": str(self.remaining[1])}
        for path, pages in self.pages.items():
            if method == "GET" and url.split("?")[0] == f"https://{GITHUB}{path}":
                found = re.search(r"[?&]page=(\d+)", url)
                number = int(found.group(1)) if found else 1
                link = {"link": f'<{url.split("?")[0]}?page={number + 1}>; rel="next"'} if number < len(pages) else {}
                return 200, {**head, **link}, json.dumps(pages[number - 1]).encode()
        if method == "GET" and "/issues/" in url and "/labels" not in url:
            number = int(url.rsplit("/", 1)[1].split("?")[0])
            return 200, head, json.dumps(issue(number)).encode()
        return 200, head, json.dumps([] if method == "DELETE" else {}).encode()


def issue(number, status="queue"):
    return {"number": number, "id": number, "state": "open", "title": f"task {number}", "body": "", "html_url": f"https://t/{number}",
            "updated_at": "", "created_at": "", "labels": [{"name": f"status/{status}"}], "sub_issues_summary": {"total": 0}}


def github_engines(scene, names, net, extra, intake):
    """An engine for each of `names`, each over the real GitHub tracker and a fake network; they share one token file."""
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "machine.toml").write_text("")
    repositories = "".join(f'[repositories.{name}]\ntracker = "github:o/{name}"\ntoken_file = "/t/token"\n' for name in names)
    (scene.tmp / "engine.toml").write_text('[skills]\nadapter = "none"\n' + repositories + extra)
    loaded = settings.load(None, machine_file=scene.tmp / "machine.toml", shipped=cache_steps.shipped.DIR)
    found = []
    for name in names:
        tracker = GitHubTracker(f"o/{name}", Transport(lambda: "t0ken", net), {"queue": "queue", "review": "review"}, "status/")
        engine = run.Engine(loaded, name, tracker, QuietHost(), None, None, state=scene.tmp / f"state-{name}")
        engine.intake = intake
        found.append(engine)
    return found


def shared_intake(scene, clock):
    store = FactStore(scene.tmp / "core" / "core.db")
    scene.stores.append(store)
    return Intake(store, at(clock), log=scene.log.append)


@given("the repositories alpha and beta are on GitHub with the same token_file")
def _two_repositories(budget_scene):
    plan(budget_scene).two = True


@given(parsers.parse("sources.github.budget is {requests:d} requests in {window:d} seconds"))
def _budget(budget_scene, requests, window):
    gathered = plan(budget_scene)
    gathered.extra += budget_text(requests, window)
    gathered.requests, gathered.window = requests, window


@when("the passes of alpha and beta and the steps of their tasks would make 25 requests within 60 seconds")
def _twenty_five(budget_scene):
    scene, clock = budget_scene, [T0]
    scene.net, intake = Net(clock), shared_intake(scene, clock)
    scene.clock = clock
    net = scene.net
    engines = github_engines(scene, ("alpha", "beta"), net, plan(scene).extra, intake)
    scene.wanted = []
    for index in range(25):
        engine, number = engines[index % 2], index + 1
        scene.wanted.append(number)
        while True:
            try:
                if index % 3:       # a step of a task of the repository: it has written, so it reads the source
                    with context.using(f"{engine.repository}#{number}", (0, "", 0), "step", sent=[True]):
                        intake.wrap(engine, Ref(engine.repository, "task", str(number), "")).tracker.task(number)
                else:               # the pass of the repository
                    intake.through(engine, [])["tracker"].read_list("task", (number,))
                break
            except RateLimited as busy:     # nothing waits: the call comes again when the window has room
                clock[0] = busy.until


@then(parsers.parse("no {window:d} seconds hold more than {requests:d} requests to GitHub"))
def _no_more(budget_scene, window, requests):
    times = [at for at, _, _ in budget_scene.net.requests]
    assert times and all(sum(1 for other in times if start <= other < start + window) <= requests for start in times), times


@then("the requests past the budget were made later, none dropped")
def _later(budget_scene):
    net = budget_scene.net
    assert len(net.requests) == 25 and net.requests[-1][0] > T0
    assert sorted(int(url.rsplit("/", 1)[1]) for _, _, url in net.requests) == budget_scene.wanted


@when("the pass of alpha reads a queue of three pages and a step sets the status of task 1")
def _pages_and_status(budget_scene):
    scene, clock = budget_scene, [T0]
    scene.net, intake = Net(clock), shared_intake(scene, clock)
    scene.net.pages["/repos/o/alpha/issues"] = [[issue(1)], [issue(2)], [issue(3)]]
    (engine,) = github_engines(scene, ("alpha",), scene.net, plan(scene).extra, intake)
    gate.protect(engine, gate.LocalWriter(engine.state))
    scene.engine = engine
    scene.account = intake.account(engine, "tracker")
    intake.through(engine, [])["tracker"].read_list("queue")
    scene.after_queue, scene.network_after_queue = len(intake.store.spent(scene.account.name, 0.0)), len(scene.net.requests)
    with context.using(REFERENCE, (0, "", 0), "set status"):
        intake.wrap(engine, Ref("alpha", "task", "1", "")).tracker.set_status(1, "review")
    scene.after_write = len(intake.store.spent(scene.account.name, 0.0))


@then("the budget of alpha's account counts one request for each page of the queue")
def _counts_pages(budget_scene):
    assert budget_scene.after_queue == budget_scene.network_after_queue == 3


@then("one request for each request the write made, the gate's and the adapter's reads included")
def _counts_write(budget_scene):
    made = budget_scene.net.requests[budget_scene.network_after_queue:]
    assert [method for _, method, _ in made][-3:] == ["GET", "DELETE", "POST"]      # the adapter's read of the issue, then the labels
    assert len(made) >= 3 and budget_scene.after_write - budget_scene.after_queue == len(made)


@given(parsers.parse("sources.github.budget is {requests:d} requests in {window:d} seconds with a writes_reserve of {reserve:d}"))
def _budget_reserve(budget_scene, requests, window, reserve):
    gathered = plan(budget_scene)
    gathered.extra += budget_text(requests, window, reserve)
    gathered.requests, gathered.window, gathered.reserve = requests, window, reserve


@given(parsers.parse("{count:d} requests were spent in this window"))
def _spent_in_window(budget_scene, count):
    plan(budget_scene).spent = count


def resume(cw):
    """The paused step may go on: what was fresh when it stopped is fresh."""
    cw.held.clear()
    cw.store.connection().executemany("UPDATE facts SET stale = 0 WHERE key = ?", [(key,) for key in cw.fresh])
    return cw


def at_the_ask(scene, **options):
    """The task of the scene's world reviewed and waiting for the owner's yes, then behind the cache, the budget and the wires, with the cache warm."""
    scene.ctx = world(scene)
    step_until_it_waits(scene)
    cw = install(scene, scene.ctx, **options)
    warm(cw)
    return cw


def owner_says_yes(cw):
    application.answer_option(cw.ctx, inbox.qid_of(REFERENCE, journal(cw.ctx).read()) or "", "yes", None)
    pr = next(iter(cw.ctx.world.prs.values()))
    cache_steps.read_into(cw.store, "github", cw.engine.host, Key("host", "branch_head", (pr.base,)), cw.ctx.world.remote.get(pr.base), T0)
    cw.pr = pr


def at_the_close(scene):
    """The scene's world stepped, from the owner's yes, to where the step that closes the task is about to write: the cache is warm and the account is the scenario's."""
    cw = at_the_ask(scene)
    owner_says_yes(cw)
    cw.held.add("close")
    try:
        for _ in range(40):
            settle(cw)
    except Paused:
        pass
    else:
        pytest.fail("the step never came to the close of the task")
    return begin(resume(cw), scene)


@when("the pass of alpha would read the queue")
def _pass_would_read(budget_scene):
    scene = budget_scene
    cw = at_the_close(scene)
    reset_window(cw, plan(scene).spent)
    cw.wires.clear()
    cache_steps.the_pass_comes(cw)
    cw.pass_sent = sent(cw)     # the step that follows writes in the same world: what the pass sent is told apart now


@then("the pass made no request and comes again when the window frees room")
def _pass_made_none(budget_scene):
    cw = budget_scene.cw
    assert cw.found is None and cw.pass_sent == []
    assert cw.intake.retry_at[cw.engine.repository] == T0 + budget_scene.budget_plan.window       # the oldest 20 requests were spent now: room comes a window later


@when("the step of task 1 closes its task")
def _closes(budget_scene):
    scene = budget_scene
    gathered = plan(scene)
    cw = getattr(scene, "cw", None)
    if cw is None:      # the account is full until a time: the world is stepped to the close with the account as it was
        cw = at_the_close(scene)
        reset_window(cw, gathered.requests, at=gathered.full_until - gathered.window)
        cw.wires.clear()
    cw.before = len(ledger.open_ops(cw.engine.state, cw.engine.repository))
    cw.outcome = step_of(cw)
    cw.first = cw.outcome


@then("the step's write was made, with every read it makes before it")
def _write_made(budget_scene):
    cw = budget_scene.cw
    closes = sent(cw, "tracker", "close")
    assert [(request.http, request.writing) for request in closes] == [("GET", True), ("PATCH", True)]      # its read before it, spent as a write
    assert cw.ctx.world.states[1] == "closed"


@given("the account of alpha is full until 14:05")
def _full_until(budget_scene):
    gathered = plan(budget_scene)
    gathered.extra += budget_text(100, 3600)
    gathered.requests, gathered.window, gathered.full_until = 100, 3600, T1405


@then("nothing was sent and the write is not held as unknown")
def _nothing_sent(budget_scene):
    cw = budget_scene.cw
    assert sent(cw, "tracker", "close") == [] and cw.ctx.world.states[1] == "open"
    assert len(ledger.open_ops(cw.engine.state, cw.engine.repository)) == cw.before
    assert cw.outcome.decision == Wait("source github busy until 14:05") and cw.outcome.retry_at == T1405


@then("at 14:05 the step closes task 1, and task 1 was closed once")
def _closed_once(budget_scene):
    cw = budget_scene.cw
    cw.clock[0] = T1405
    outcome = settle(cw)        # the hour has aged the cache: the source reads again what the step waits for
    assert not isinstance(outcome.decision, Wait) or "busy" not in outcome.decision.step, run.render(outcome)
    assert cw.ctx.world.states[1] == "closed"
    assert [request.http for request in sent(cw, "tracker", "close")] == ["GET", "PATCH"]


# ---- a write refused in its middle

@given("the account of alpha has room for the requests of a split up to and including the post of the new task")
def _room_for_post(budget_scene):
    gathered = plan(budget_scene)
    gathered.extra += budget_text(100, 3600)
    gathered.requests, gathered.window, gathered.room = 100, 3600, 1
    proposal = ("split", {"tasks": [{"title": "Parse the file", "body": "Read it.", "result": "a file gives records"},
                                    {"title": "Show the records", "body": "List them.", "result": "the list shows every record", "needs": [0]}]})
    gathered.verdicts[("worker", 1)], gathered.verdicts[("splitter", 1)] = ("split", {"summary": "two", "tasks": proposal[1]["tasks"][:1]}), proposal


def split_stages():
    return {"split": [lambda port, number, tasks: port.post(number, tasks), lambda port, number, tasks: port.link(number, tasks)]}


@when("the step of task 1 splits it, which posts the new task and then its link")
def _splits(budget_scene):
    scene = budget_scene
    gathered = plan(scene)
    cw = install(scene, world(scene, extra='[repository_defaults.cards]\nconfirm = "none"\n' + SPLIT_PATH), stages=split_stages(), split=True)
    cw.held.add("split")
    try:
        for _ in range(60):
            settle(cw)
    except Paused:
        pass
    else:
        pytest.fail("the step never came to the split")
    begin(resume(cw), scene)
    reset_window(cw, gathered.requests - gathered.room)       # the window holds all but the room of the post
    cw.wires.clear()
    cw.outcome = step_of(cw)


@then("the new task was posted and its link was refused by the budget")
def _posted_not_linked(budget_scene):
    cw = budget_scene.cw
    assert [(request.http, request.method) for request in sent(cw, "tracker", "split")] == [("POST", "split")]      # the link was never sent
    assert len(cw.ctx.world.filed) == PARTS      # the one post made both parts
    assert cw.outcome.decision.step.startswith("source github busy until")


@then("the write is held as unknown, not settled as failed")
def _held_unknown(budget_scene):
    cw = budget_scene.cw
    assert [(open_op.op.method, open_op.op.port) for open_op in ledger.open_ops(cw.engine.state, cw.engine.repository)] == [("split", "tracker")]


@when("the open writes are rechecked")
def _rechecked(budget_scene):
    cw = budget_scene.cw
    cw.clock[0] = cw.outcome.retry_at          # the window has room again
    verify.recheck(cw.engine, cw.engine.state, cw.engine.repository)


@then("the write is settled from what the tracker shows")
def _settled(budget_scene):
    cw = budget_scene.cw
    assert ledger.open_ops(cw.engine.state, cw.engine.repository) == []


@then("no second task was posted")
def _no_second(budget_scene):
    cw = budget_scene.cw
    step_of(cw)          # the step goes on: the settled write is answered with what it made, never made again
    assert len(cw.ctx.world.filed) == PARTS and len(sent(cw, "tracker", "split")) == 1


# ---- the last requests of a window, and the merge

@when("the step of task 1 merges its pull request, which reads it before it merges")
def _merges(budget_scene):
    scene = budget_scene
    cw = begin(at_the_ask(scene), scene)
    owner_says_yes(cw)
    reset_window(cw, plan(scene).spent, kind="host")
    cw.wires.clear()
    merge_until_sent(cw)


def merge_until_sent(cw):
    for _ in range(40):
        settle(cw)
        if sent(cw, "host", "merge"):
            return
    pytest.fail("the merge was not sent")


@then("the reads and the merge were all made")
def _reads_and_merge(budget_scene):
    cw = budget_scene.cw
    made = sent(cw, "host", "merge")
    assert [request.http for request in made] == ["GET", "PUT"]
    assert sent(cw, "host", "pr") != []      # the gate's own read of the pull request, before the write
    assert {pr.state for pr in cw.ctx.world.prs.values()} == {"merged"}


@then("each of them was spent as a write")
def _spent_as_writes(budget_scene):
    cw = budget_scene.cw
    inside = [request for request in cw.wires if request.method in ("merge", "pr") and request.writing]
    assert len(inside) >= 3 and all(request.writing for request in cw.wires if request.method == "merge")
    room = account_of(cw, "host").room("read")
    assert room > 0         # the window stands at the reserve: a read would be refused, so each was spent as a write


# ---- below the reserve GitHub reports

@given(parsers.parse("GitHub answered with {remaining:d} requests remaining and a reset in {minutes:d} minutes"))
def _github_answered(budget_scene, remaining, minutes):
    plan(budget_scene).reserve_told = (remaining, minutes * 60)


@given(parsers.parse("daemon.rate_reserve is {reserve:d}"))
def _rate_reserve(budget_scene, reserve):
    plan(budget_scene).extra += f"[daemon]\nrate_reserve = {reserve}\n"


def at_the_merge_with_the_reserve(scene):
    """The step `the pass of alpha comes` (cache_steps) of a scene that has not been built yet: the owner said yes, and GitHub has said how much is left."""
    cw = begin(at_the_ask(scene), scene)
    owner_says_yes(cw)
    told = plan(scene).reserve_told
    account_of(cw).seen(200, {"x-ratelimit-remaining": str(told[0]), "x-ratelimit-reset": str(T0 + told[1])})
    cw.wires.clear()
    return cw


@then("the pass makes no request")
def _pass_no_request(budget_scene):
    cw = budget_scene.cw
    assert sent(cw) == [] and cw.found is None
    assert cw.intake.retry_at[cw.engine.repository] == T0 + 600      # when GitHub resets


@then("a step of task 1 that merges its pull request still merges it")
def _still_merges(budget_scene):
    cw = budget_scene.cw
    merge_until_sent(cw)
    assert {pr.state for pr in cw.ctx.world.prs.values()} == {"merged"}


# ---- a step whose account is full

@given(parsers.parse("sources.github.budget is {requests:d} requests in {window:d} seconds and all {spent:d} were spent {ago:d} seconds ago"))
def _full_budget(budget_scene, requests, window, spent, ago):
    gathered = plan(budget_scene)
    gathered.extra += budget_text(requests, window)
    gathered.requests, gathered.window, gathered.spent, gathered.aged = requests, window, spent, ago


class Tracko(PassTracker):
    """A tracker plugin: what the bridge makes of an answer of 429, a `TrackerError` of kind `rate_limited` that carries the time to ask again."""

    def __init__(self, cards, listed, blocks=None):
        super().__init__(cards, listed, blocks)
        self.asked, self.refuse_until = [], None

    def refusal(self):
        error = TrackerError("tracko: HTTP 429")
        error.kind, error.rate_limited_until = "rate_limited", self.refuse_until
        return error

    def guard(self, what):
        self.asked.append(what)
        if self.refuse_until is not None:
            raise self.refusal()

    def queue(self):
        self.guard("queue")
        return super().queue()

    def task(self, number):
        self.guard(("task", number))
        return super().task(number)

    def blockers(self, number):
        self.guard(("blockers", number))
        return super().blockers(number)


def rzd_engine(scene, intake, clock, tracker, extra=""):
    """The engine of rzd, whose tracker is the plugin tracko, over the intake of the scene."""
    folder = scene.tmp / "rzd"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text('[skills]\nadapter = "none"\n[repositories.rzd]\ntracker = "process:tracko"\n[adapters.tracko]\ncommand = ["true"]\n' + extra)
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=cache_steps.shipped.DIR)
    engine = run.Engine(loaded, "rzd", tracker, QuietHost(), None, None, state=folder / "state")
    gate.protect(engine, gate.LocalWriter(engine.state))
    engine.intake = intake
    return SimpleNamespace(engine=engine, store=intake.store, log=[], clock=clock, intake=intake, outcome=None, readied=[], shown={}, ref=Ref("rzd", "task", "1", ""),
                           found=None, tracker=tracker)


def two_worlds(scene, tracker, extra=""):
    """Alpha (the daemon over the fake world, GitHub) and rzd (tracko) over one intake and one clock."""
    gathered = plan(scene)
    alpha = begin(install(scene, world(scene)), scene)
    rzd = rzd_engine(scene, alpha.intake, alpha.clock, tracker, extra)
    scene.alpha, scene.rzd = alpha, rzd
    return alpha, rzd


@when("the step of task 1 of alpha needs a read and task 1 of rzd on tracko is ready")
def _needs_a_read(budget_scene):
    scene = budget_scene
    gathered = plan(scene)
    tracker = Tracko({number: card(number) for number in (1, 9)}, [1])
    alpha, rzd = two_worlds(scene, tracker)
    reset_window(alpha, gathered.spent, at=T0 - gathered.aged)
    scene.cw = alpha
    alpha.outcome = step_of(alpha)
    rzd.outcome = step_of(rzd)


@then("the step of task 1 of alpha waits until the window frees room, holding no slot")
def _waits_for_room(budget_scene):
    scene = budget_scene
    outcome = scene.alpha.outcome
    assert outcome.decision == Wait("source github busy until " + datetime.fromtimestamp(T0 - 20 + 60).strftime("%H:%M")) and outcome.retry_at == T0 - 20 + 60
    ready = after("wait", outcome.result, outcome.more, outcome.retry_at, outcome.retry, outcome.note, T0, 0, None)
    assert (ready.ended, ready.keep, ready.due) == (False, False, T0 + 40)      # no lease is kept: the slot goes to the next task
    assert scene.alpha.ctx.loaded.value("queue.parallel") == 1 or getattr(scene, "parallel", None) == 1


@then("task 1 of rzd is stepped meanwhile")
def _rzd_stepped(budget_scene):
    rzd = budget_scene.rzd
    assert waits_for_facts(rzd.outcome) or "busy" not in run.render(rzd.outcome)       # rzd's account is another: its step goes on to the facts it needs
    rzd.intake.read_wanted(rzd.engine)
    assert ("task", 1) in rzd.tracker.asked


@then("nothing slept")
def _nothing_slept(budget_scene):
    assert budget_scene.slept == []


# ---- rule: a busy source holds only its own tasks

@given("rzd uses the tracker tracko and alpha uses GitHub")
def _rzd_and_alpha(budget_scene):
    plan(budget_scene).tracko = True


@when("tracko answers 429 with Retry-After 120 to a read of rzd's pass")
def _tracko_refuses(budget_scene):
    scene = budget_scene
    tracker = Tracko({number: card(number) for number in (1, 9)}, [1])
    alpha, rzd = two_worlds(scene, tracker)
    scene.t_refused = alpha.clock[0]
    tracker.refuse_until = scene.t_refused + 120
    rzd.found, rzd.readied = rzd.intake.source_pass(rzd.engine, discovery(rzd))
    scene.asked_before = len(tracker.asked)


@then(parsers.parse("the source tracko of rzd is busy for {seconds:d} seconds"))
def _busy_for(budget_scene, seconds):
    rzd = budget_scene.rzd
    busy = rzd.store.busy("tracko:rzd")
    assert busy is not None and (busy.until - busy.since, busy.why) == (seconds, "refused")


@then(parsers.parse("no request is made to tracko for {seconds:d} seconds"))
def _no_request_to_tracko(budget_scene, seconds):
    scene = budget_scene
    rzd = scene.rzd
    for later in (1, seconds // 2, seconds - 1):
        rzd.clock[0] = scene.t_refused + later
        rzd.found, rzd.readied = rzd.intake.source_pass(rzd.engine, discovery(rzd))
        rzd.outcome = step_of(rzd)
        assert rzd.found is None and "busy" in rzd.outcome.decision.step
    assert len(rzd.tracker.asked) == scene.asked_before


@then("the tasks of alpha are stepped meanwhile")
def _alpha_stepped(budget_scene):
    alpha = budget_scene.alpha
    outcome = settle(alpha)
    assert "busy" not in run.render(outcome) and run.render(outcome).startswith(("step", "wait owner", "ask"))


@given("the source tracko of rzd is busy until 14:05")
def _busy_until(budget_scene):
    plan(budget_scene).busy_until = T1405


@when("the step of task 1 of rzd needs tracko")
def _step_needs_tracko(budget_scene):
    scene = budget_scene
    tracker = Tracko({number: card(number) for number in (1, 9)}, [1])
    alpha, rzd = two_worlds(scene, tracker)
    make_busy(rzd.store, "tracko:rzd", plan(scene).busy_until, alpha.clock[0])
    scene.cw = rzd      # the queue's line of the step is read from it by the shared step
    rzd.outcome = step_of(rzd)


@then("the failures of the step are not counted")
def _not_counted(budget_scene):
    rzd = budget_scene.rzd
    entries = Journal("rzd", 1, rzd.engine.state).read()
    assert rzd.outcome.result is None and rzd.outcome.tokens == 0
    assert not [entry for entry in entries if "failed" in entry or entry.get("result") == "failed"]
    assert not any(entry.get("aborted") for entry in entries)


@then("task 1 is ready again at 14:05")
def _ready_again(budget_scene):
    rzd = budget_scene.rzd
    outcome = rzd.outcome
    ready = after("wait", outcome.result, outcome.more, outcome.retry_at, outcome.retry, outcome.note, T0, 0, None)
    assert (ready.ended, ready.due, ready.reason) == (False, T1405, "retry")


@given("task 1 of rzd has two blockers")
def _two_blockers(budget_scene):
    plan(budget_scene).blockers = True


@when("tracko answers 429 to the read of the first blocker")
def _refuses_first_blocker(budget_scene):
    scene = budget_scene
    cards = {number: card(number) for number in (1, 8, 9)}
    tracker = Tracko(cards, [1], {1: [8, 9]})
    alpha, rzd = two_worlds(scene, tracker)

    original = tracker.task

    def task(number):
        if number == 8:         # the first blocker: no card of the queue, read by itself
            tracker.refuse_until = alpha.clock[0] + 120
        return original(number)
    tracker.task = task
    rzd.found, rzd.readied = rzd.intake.source_pass(rzd.engine, discovery(rzd))
    scene.rzd = rzd


@then("the second blocker is not read")
def _second_not_read(budget_scene):
    assert ("task", 9) not in budget_scene.rzd.tracker.asked and ("task", 8) in budget_scene.rzd.tracker.asked


@then("task 1 is not taken as unblocked")
def _not_unblocked(budget_scene):
    rzd = budget_scene.rzd
    assert rzd.found is None        # the pass ended: nothing was found, and nothing is taken for the absence of a blocker


@then("the source tracko of rzd is busy")
def _busy(budget_scene):
    assert budget_scene.rzd.store.busy("tracko:rzd") is not None


# ---- the notice of a long busy

@given(parsers.parse("sources.notice_after is {seconds:d}"))
def _notice_after(budget_scene, seconds):
    plan(budget_scene).notice_after = seconds
    plan(budget_scene).extra += f"[sources]\nnotice_after = {seconds}\n"


@when(parsers.parse("the source tracko of rzd is busy for {seconds:d} seconds"))
def _busy_seconds(budget_scene, seconds):
    scene = budget_scene
    tracker = Tracko({1: card(1)}, [1])
    alpha, rzd = two_worlds(scene, tracker, plan(scene).extra)
    make_busy(rzd.store, "tracko:rzd", T0 + seconds, T0)
    scene.busy_seconds = seconds
    sync(scene)


def sync(scene):
    rzd = scene.rzd
    rzd.intake.sync_notices({"rzd": rzd.engine}, rzd.engine.loaded.value("sources.notice_after"))


def open_notices(scene):
    return [ask["asked"] for ask in inbox.open_asks(Journal("rzd", 0, scene.rzd.engine.state).read())]


@then(parsers.parse('the inbox holds one notice "source tracko busy until <time>" of rzd'))
def _holds_one(budget_scene):
    scene = budget_scene
    assert open_notices(scene) == [f"source tracko busy until {datetime.fromtimestamp(T0 + scene.busy_seconds).strftime('%H:%M')}"]


@when("the source reads again")
def _reads_again(budget_scene):
    scene = budget_scene
    rzd = scene.rzd
    rzd.clock[0] = T0 + scene.busy_seconds        # the time the source named has come
    rzd.intake.through(rzd.engine, [])["tracker"].read_list("queue")
    sync(scene)
