"""Steps of the `@task-1294` scenarios of `product/intake/cache.feature`.

The cache is the real `FactStore` over a folder of the scene, the clock a number the steps move. A source's request is a call that reaches a fake
port: every port of the engine is behind a `Recorder`, so what a step or a pass asked of a source is in `cw.log`. The step of a task is
`run.step` on an engine whose ports are `Cached`; "the source reads" is `Intake.read_wanted`, "the pass comes" is `Intake.source_pass`.
"""
import dataclasses
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.dispatch.adapters.serve import read_queue
from vataga.engine import application, daemon, inbox, run, settings
from vataga.engine.adapters.github import GitHubTracker, open_prs_answers
from vataga.engine.decisions import Wait
from vataga.engine.ports import Pr, QueueEntry, StaleHead, Task
from vataga.engine.refs import Ref
from vataga.engine.writes import gate
from vataga.intake.adapters.cached import read_into
from vataga.intake.adapters.store import FactStore
from vataga.intake.adapters.wrapped import Intake
from vataga.intake.application.passes import apply_read, is_stale
from vataga.intake.domain.cache import Key
from tests.product.steps.workflow_steps import BRANCH, REFERENCE, journal, reach_the_ask, serve
from tests.product.world import Git, Host, REPOSITORY, World, build, go

NOW = 10_000.0
GIT_REQUESTS = ("fetch", "exists", "push")      # what of a git port reaches the network


class Recorder:
    """A port that notes every call made through it: `(kind, method, args, kwargs)` in `log`."""

    def __init__(self, port, kind, log):
        self._port, self._kind, self._log = port, kind, log

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found):
            return found

        def call(*args, **kwargs):
            self._log.append((self._kind, name, args, kwargs))
            return found(*args, **kwargs)
        return call


PURE = ("closing_reference", "supports")       # answered from what the adapter holds: no request


def requests(log):
    """The calls that reach a source: every call of a tracker or a host, and the git calls that use the network."""
    return [call for call in log if call[1] not in PURE and (call[0] != "git" or call[1] in GIT_REQUESTS)]


def asked(cw, kind, method):
    return [call for call in cw.log if call[0] == kind and call[1] == method]


def install(engine, folder, clock):
    """The cache and the recorders on `engine`; what a scenario reads is in the returned world."""
    store, log = FactStore(folder / "core" / "core.db"), []
    for kind in ("tracker", "host", "git"):
        setattr(engine, kind, Recorder(getattr(engine, kind), kind, log))
    gate.protect(engine, gate.LocalWriter(engine.state))
    engine.intake = Intake(store, lambda: clock[0])
    return SimpleNamespace(engine=engine, store=store, log=log, clock=clock, intake=engine.intake, outcome=None, readied=[], shown={}, ref=None)


@pytest.fixture
def cw_cleanup(scene):
    yield
    cw = getattr(scene, "cw", None)
    if cw is not None:
        cw.store.close()


def step_of(cw, ref=None):
    """One step of the task on the cached engine; the outcome is what the queue shows."""
    ref = ref or cw.ref or Ref(cw.engine.repository, "task", "1", "")
    cw.outcome = run.step(cw.engine, ref)
    cw.shown[ref.id] = run.render(cw.outcome)
    return cw.outcome


def waits_for_facts(outcome):
    return isinstance(outcome.decision, Wait) and outcome.decision.step.startswith("waits for facts")


def settle(cw, ref=None, limit=80):
    """Step the task, and let the source read what it waited for, until a step does not wait for facts; the last outcome."""
    for _ in range(limit):
        outcome = step_of(cw, ref)
        if not waits_for_facts(outcome):
            return outcome
        cw.readied += cw.intake.read_wanted(cw.engine)
    pytest.fail(f"the task kept waiting for facts: {cw.store.wanted()}")


def warm(cw):
    """The cache holds what the task at its wait reads: the source read each fact once, as passes would have."""
    outcome = settle(cw)
    cw.log.clear()
    return outcome


def cached_world(scene, **options):
    """Task 1 stepped through to the owner's yes on merge (uncached, as before the core), then the cache and the recorders on its engine."""
    reach_the_ask(scene)
    cw = install(scene.ctx.engine, scene.ctx.folder, [NOW])
    cw.ctx, cw.ref = scene.ctx, Ref(REPOSITORY, "task", "1", "")
    scene.cw = cw
    return cw


# ---- a step reads its facts from the cache

@given("the cache holds fresh facts of task 1")
def _fresh_facts(scene, cw_cleanup):
    warm(cached_world(scene))


@when("task 1 is stepped and its step waits for the owner")
def _stepped_waits(scene):
    step_of(scene.cw)
    assert scene.cw.outcome.decision == Wait("owner yes on merge")


@then("no request was made")
def _no_request(scene):
    assert requests(scene.cw.log) == []


@given("the cache holds the pull request of task 1 as stale")
def _stale_pr(scene, cw_cleanup):
    cw = cached_world(scene)
    warm(cw)
    cw.store.mark_stale([Key("host", "pr_for_branch", (BRANCH,), cw.engine.repository)])
    cw.before = len(journal(scene.ctx).read())


@when("task 1 is stepped")
def _stepped(scene):
    step_of(scene.cw)


@then(parsers.re(r'the queue shows task (?P<number>\d+) as "(?P<text>.+)"'))
def _queue_shows(scene, number, text):
    assert scene.cw.shown[number] == f"wait {text}", scene.cw.shown


@then("the journal of task 1 has no new entry")
def _journal_unchanged(scene):
    assert len(journal(scene.ctx).read()) == scene.cw.before


@when("the source reads the pull request of task 1")
def _source_reads(scene):
    scene.cw.readied = scene.cw.intake.read_wanted(scene.cw.engine)
    assert asked(scene.cw, "host", "pr_for_branch") != []


@then("task 1 is stepped again")
def _stepped_again(scene):
    cw = scene.cw
    assert (REFERENCE, "read") in cw.readied or (REFERENCE, "changed") in cw.readied      # the task is ready again
    assert step_of(cw).decision == Wait("owner yes on merge")


def merge_world(scene):
    """Task 1 at its wait for the owner, who said yes, with a warm cache; the cache holds the target's head too."""
    cw = cached_world(scene)
    warm(cw)
    application.answer_option(cw.ctx, inbox.qid_of(REFERENCE, journal(cw.ctx).read()), "yes", None)
    pr = next(iter(cw.ctx.world.prs.values()))
    cw.pr = pr
    cw.target = pr.base
    read_into(cw.store, "github", cw.engine.host, Key("host", "branch_head", (pr.base,), cw.engine.repository), cw.ctx.world.remote.get(pr.base), NOW)
    return cw


def merge_step(cw):
    """The steps of task 1 go on, the source reading what they wait for, until the merge was sent."""
    cw.log.clear()
    for _ in range(40):
        settle(cw)
        if asked(cw, "host", "merge"):
            return
    pytest.fail("the merge was not sent")


@given("the cache holds the pull request of task 1 and the head of its target as fresh")
def _merge_cache(scene, cw_cleanup):
    merge_world(scene)


@when("the step of task 1 merges its pull request")
def _merges(scene):
    merge_step(scene.cw)


def position(log, kind, method):
    return [i for i, call in enumerate(log) if call[0] == kind and call[1] == method]


@then("the pull request and the target's head were read from the cache before the merge")
def _read_from_cache(scene):
    cw = scene.cw
    merged = position(cw.log, "host", "merge")[0]
    before = [call for call in cw.log[:merged] if call[1] in ("pr_for_branch", "branch_head")]
    assert before == []


@then("the merge was sent with the head it expects")
def _sent_with_head(scene):
    cw = scene.cw
    (call,) = asked(cw, "host", "merge")
    assert call[2][1] == cw.pr.head


@then("the merged pull request was read from the code host after the merge")
def _read_after(scene):
    cw = scene.cw
    merged = position(cw.log, "host", "merge")[0]
    assert [call for call in cw.log[merged + 1:] if call[:2] == ("host", "pr")] != []


@then("the cache holds the merged pull request")
def _cache_merged(scene):
    cw = scene.cw
    entry = cw.store.entry(Key("host", "pr", (cw.pr.number,), cw.engine.repository))
    assert entry is not None and entry.value.state == "merged" and not entry.stale


class StrictHost(Host):
    """A host that refuses a merge over a head that is not the PR's: the world's moves it."""

    def __init__(self, w):
        super().__init__(w)
        self.refused = []

    def merge(self, pr, head):
        found = next(found for found in self.w.prs.values() if found.number == pr)
        if found.head != head:
            self.refused.append((pr, head))
            raise StaleHead(f"the head of the PR is {found.head}, not {head}")
        return super().merge(pr, head)


@given("the cache holds the pull request of task 1 at head A as fresh")
def _head_a(scene, cw_cleanup):
    cw = merge_world(scene)
    cw.ctx.engine.host.inner._port = StrictHost(cw.ctx.world)       # behind the gate and the recorder: a host that checks the head
    cw.head_a = cw.pr.head


@given("its head on the code host moved to B")
def _head_b(scene):
    cw = scene.cw
    world = cw.ctx.world
    branch, found = next(iter(world.prs.items()))
    world.prs[branch] = dataclasses.replace(found, head="B")


@then("the code host refuses the merge of A")
def _refuses(scene):
    cw = scene.cw
    assert cw.ctx.engine.host.inner._port.refused == [(cw.pr.number, cw.head_a)]


@then("nothing was merged")
def _nothing_merged(scene):
    assert {pr.state for pr in scene.cw.ctx.world.prs.values()} == {"open"}


@given(parsers.parse("the cache holds the checks of task 1's head as {state}"))
def _checks_held(scene, state, cw_cleanup):
    cw = cached_world(scene)
    cw.ctx.world.checks_result = state
    warm(cw)
    cw.head = next(iter(cw.ctx.world.prs.values())).head
    assert cw.store.entry(Key("host", "checks", (cw.head,), cw.engine.repository)).value == state
    cw.read_at = NOW


@given("the webhook of alpha is off")
def _webhook_off(scene):
    assert not scene.cw.engine.loaded.repository_value(scene.cw.engine.repository, "webhooks.github")


@when("sources.github.poll_interval passes")
def _poll_interval_passes(scene):
    cw = scene.cw
    interval = cw.engine.loaded.source_value("github", "poll_interval")
    key = Key("host", "checks", (cw.head,), cw.engine.repository)
    cw.clock[0] = cw.read_at + interval - 1
    cw.fresh_before = not is_stale(cw.store, key, cw.clock[0], 900, interval)
    cw.clock[0] = cw.read_at + interval + 1


@then("the checks of task 1's head are stale")
def _checks_stale(scene):
    cw = scene.cw
    assert cw.fresh_before
    interval = cw.engine.loaded.source_value("github", "poll_interval")
    assert is_stale(cw.store, Key("host", "checks", (cw.head,), cw.engine.repository), cw.clock[0], 900, interval)


@then("the next pass reads them")
def _next_pass_reads(scene):
    cw = scene.cw
    assert waits_for_facts(step_of(cw))
    cw.log.clear()
    cw.intake.read_wanted(cw.engine)
    assert [call[2] for call in asked(cw, "host", "checks")] == [(cw.head,)]


@given(parsers.parse('the cache holds task 1 with the status "{status}"'))
def _task_status(scene, status, cw_cleanup):
    cw = cached_world(scene)
    warm(cw)
    cw.status = status
    assert cw.store.entry(Key("tracker", "task", (1,), cw.engine.repository)).value is not None and not cw.store.entry(Key("tracker", "task", (1,), cw.engine.repository)).stale


@when(parsers.parse('a step of task 1 sets its status to "{status}"'))
def _sets_status(scene, status):
    from vataga.engine.writes import context
    cw = scene.cw
    with context.using(REFERENCE, (0, "", 0), "set status"):
        wrapped = cw.intake.wrap(cw.engine, cw.ref)
        wrapped.tracker.set_status(1, "review")


@then("the cache holds task 1 as stale")
def _task_stale(scene):
    assert scene.cw.store.entry(Key("tracker", "task", (1,), scene.cw.engine.repository)).stale


# ---- a list answers the single reads it holds, and a pass reads nothing twice

class PassTracker:
    """A tracker over cards `{number: Task}`: the queue list shows the `listed` ones; every call that reaches it is the source's request. It answers
    from its list as the GitHub adapter does."""
    lists = GitHubTracker.lists
    answers = GitHubTracker.answers

    def __init__(self, cards, listed, blocks=None):
        self.cards, self.listed, self.blocks = cards, set(listed), blocks or {}

    def task(self, number):
        if number not in self.cards:
            raise ValueError(f"no card {number}")
        return self.cards[number]

    def queue(self):
        return [QueueEntry("task", task=self.cards[number]) for number in sorted(self.listed)]

    def blockers(self, number):
        return [blocker for blocker in self.blocks.get(number, []) if self.cards[blocker].state == "open"]

    def epic_tasks(self, id):
        return []

    def epic_members(self, id):
        return []

    def epic(self, id):
        raise ValueError(f"no epic {id}")

    def mentions(self, me, since):
        return []

    def open_labelled(self, label):
        return []

    def closing_reference(self, number):
        return f"Closes #{number}"


class QuietHost:
    """A code host with no pull request."""

    def open_prs(self):
        return []

    def me(self):
        return "me"

    def default_branch(self):
        return "main"

    def pr_for_branch(self, branch):
        return None

    def branch_head(self, branch):
        return None

    def supports(self):
        return frozenset()


def card(number, state="open", **more):
    return Task(number, f"card {number}", state, "queue", f"https://t/{number}", "", subtasks=0, **more)


def tracker_engine(scene, repository, tracker, order=None):
    """An engine of `repository` over `tracker`, behind the cache; the cards `queue.order` names when `order` is given."""
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "machine.toml").write_text("")
    names = ", ".join(f'"{repository}#{number}"' for number in order or ())
    (scene.tmp / "engine.toml").write_text(('[queue]\ntake = "order"\norder = [' + names + "]\n" if order else "") + '[skills]\nadapter = "none"\n')
    loaded = settings.load(None, machine_file=scene.tmp / "machine.toml", shipped=shipped.DIR)
    engine = run.Engine(loaded, repository, tracker, QuietHost(), None, None, state=scene.tmp / "state")
    scene.cw = install(engine, scene.tmp, [NOW])
    scene.cw.ref = None
    return scene.cw


class NoGit:
    """No git: a pass that reads a tracker has none to fetch."""

    def fetch(self, *refs):
        pass


def discovery(cw):
    """What the core's pass finds: the workflows' sources over the cached ports (`Core.discover`)."""
    return lambda engine: list(daemon.find(engine, create=True, queue=read_queue(engine, NOW)))


def the_pass_comes(cw):
    cw.found, cw.readied = cw.intake.source_pass(cw.engine, discovery(cw))


@given(parsers.parse("queue.order names {count:d} cards of alpha"))
def _order_names(scene, count, cw_cleanup):
    scene.cards = {number: card(number) for number in range(1, count + 1)}
    scene.order = list(range(1, count + 1))


@given(parsers.parse("the queue list of alpha holds {count:d} of them"))
def _list_holds(scene, count):
    tracker = PassTracker(scene.cards, scene.order[:count])
    tracker_engine(scene, "alpha", tracker, order=scene.order)


@when("the pass of alpha comes")
def _pass_of_alpha(scene):
    if getattr(scene, "cw", None) is None and getattr(scene, "budget_plan", None) is not None:      # a scenario of the budget (`budget_steps`) names no world before it
        from tests.product.steps.budget_steps import at_the_merge_with_the_reserve
        scene.cw = at_the_merge_with_the_reserve(scene)
    the_pass_comes(scene.cw)


@then("the tracker was asked the queue list once")
def _queue_once(scene):
    assert len(asked(scene.cw, "tracker", "queue")) == 1


@then("one card was read by itself")
def _one_card(scene):
    assert [call[2] for call in asked(scene.cw, "tracker", "task")] == [(83,)]


@given(parsers.parse("tasks 1 and 2 of alpha each have an open pull request"))
def _two_prs(scene, cw_cleanup):
    world = World(states={1: "open", 2: "open", 9: "open"}, blockers={1: [], 2: [], 9: []}, queued=[1, 2])
    scene.ctx = serve(scene.tmp, world=world)
    scene.ctx.engine.host = ListHost(world)
    for number in (1, 2):
        go(scene.ctx.engine, number, None)
    assert len(world.prs) == 2
    scene.cw = install(scene.ctx.engine, scene.ctx.folder, [NOW])


class ListHost(Host):
    """The world's host with its list of open pull requests; its lists answer the single reads as the GitHub host's do."""

    def open_prs(self):
        return [dataclasses.replace(pr, head_repo=REPOSITORY) for pr in self.w.prs.values() if pr.state == "open"]

    def lists(self):
        return []

    def answers(self, method, args, result):
        return open_prs_answers(REPOSITORY, method, result)


@when("the pass of alpha comes and both tasks are stepped")
def _pass_and_steps(scene):
    cw = scene.cw
    the_pass_comes(cw)
    for number in (1, 2):
        settle(cw, Ref(REPOSITORY, "task", str(number), ""))


@then("the code host was asked the open pull requests once")
def _open_prs_once(scene):
    assert len(asked(scene.cw, "host", "open_prs")) == 1


@then("no pull request was asked by its branch")
def _no_branch_asked(scene):
    assert asked(scene.cw, "host", "pr_for_branch") == []


class Plugin(PassTracker):
    """A tracker plugin: its board and its relations are lists no port method reads; the board answers the queue and the cards, the relations the blockers."""

    def __init__(self, cards, listed, blocks):
        super().__init__(cards, listed, blocks)
        self.log = []

    def board(self):
        self.log.append("board")
        return PassTracker.queue(self)

    def relations(self):
        self.log.append("relations")
        return {number: list(blocks) for number, blocks in self.blocks.items()}

    def lists(self):
        return [("board", ()), ("relations", ())]

    def answers(self, method, args, result):
        if method == "board":
            return {("queue", ()): result, **{("task", (entry.task.number,)): entry.task for entry in result}}
        if method == "relations":
            return {("blockers", (number,)): blocks for number, blocks in result.items()}
        return {}

    def blockers(self, number):
        self.log.append(f"blockers {number}")
        return super().blockers(number)


@given("a tracker plugin whose relations list answers the blockers of every card")
def _plugin(scene, cw_cleanup):
    scene.plugin_cards = {number: card(number) for number in (1, 2, 3, 9)}


@given("tasks 1, 2 and 3 of rzd are queued with blockers")
def _plugin_queued(scene):
    blocks = {1: [9], 2: [9], 3: [1]}
    scene.plugin = Plugin(scene.plugin_cards, [1, 2, 3], blocks)
    tracker_engine(scene, "rzd", scene.plugin)


@when("the pass of rzd comes")
def _pass_of_rzd(scene):
    the_pass_comes(scene.cw)


@then("the plugin was asked its board once and its relations once")
def _plugin_lists_once(scene):
    assert [name for name in scene.plugin.log if name in ("board", "relations")] == ["board", "relations"]


@then("no card's blockers were read by themselves")
def _no_blockers(scene):
    assert [name for name in scene.plugin.log if name.startswith("blockers")] == []


@given("tasks 1 and 2 of alpha are both blocked by task 9, which is in no list")
def _blocked_by_nine(scene, cw_cleanup):
    cards = {number: card(number) for number in (1, 2, 9)}
    tracker_engine(scene, "alpha", PassTracker(cards, [1, 2], {1: [9], 2: [9]}))


@then("task 9 was read once")
def _nine_once(scene):
    assert [call[2] for call in asked(scene.cw, "tracker", "task")] == [(9,)]


# ---- the git remote is fetched once per pass

class PassGit(Git):
    """The world's git with what the git source's pass keeps: `fetched` `{ref: commit}`, the refs a pass brought into `refs/vataga/fetched/`;
    `remote_refs` is what the remote holds of them."""

    def __init__(self, w, tmp):
        super().__init__(w, tmp)
        self.remote_refs, self.fetched, self.checked_out = {}, {}, []

    def holds(self, commit):
        return commit in self.fetched.values()

    def tracked(self, branch):
        return branch in self.w.remote

    def fetch(self, *refs):
        for spec in refs:
            ref = spec.lstrip("+").partition(":")[0]
            if ref in self.remote_refs:
                self.fetched[ref] = self.remote_refs[ref]

    def checkout_commit(self, fetch_ref, commit, folder, fetch=True):
        from vataga.engine.ports import NotFetched
        if fetch:
            self.fetch(fetch_ref)
        if fetch_ref not in self.fetched:
            raise NotFetched(fetch_ref)
        assert self.fetched[fetch_ref] == commit
        self.checked_out.append((fetch_ref, commit))
        (self.tmp / folder).mkdir(exist_ok=True)
        return str(self.tmp / folder)


def fetch_flag(call):
    """The `fetch` a git call was made with: its keyword, else its fourth argument."""
    return call[3]["fetch"] if "fetch" in call[3] else call[2][3]


@given("tasks 1, 2 and 3 of alpha are in work")
def _three_in_work(scene, cw_cleanup):
    world = World(states={1: "open", 2: "open", 3: "open", 9: "open"}, blockers={1: [], 2: [], 3: [], 9: []}, queued=[1, 2, 3])
    scene.ctx = serve(scene.tmp, world=world)
    for number in (1, 2, 3):
        go(scene.ctx.engine, number, "branch")
    scene.cw = install(scene.ctx.engine, scene.ctx.folder, [NOW])


@when("the pass of the git remote of alpha comes and the three tasks are stepped")
def _git_pass_and_steps(scene):
    cw = scene.cw
    cw.readied = cw.intake.git_pass(cw.engine)
    for number in (1, 2, 3):
        settle(cw, Ref(REPOSITORY, "task", str(number), ""))


@then("alpha's remote was fetched once")
def _fetched_once(scene):
    assert len(asked(scene.cw, "git", "fetch")) == 1


@then("the steps compared their branches with the base from the local refs")
def _local_refs(scene):
    compared = asked(scene.cw, "git", "base_ahead")
    assert len(compared) >= 3 and not any(fetch_flag(call) for call in compared)


def review_world(scene):
    """The pull request of somebody else, at a head only the remote holds, and the git that keeps what a pass fetched."""
    world = World(states={9: "open"}, blockers={9: []}, queued=[])
    world.prs["feat/other"] = Pr(1, "open", "h1", "main", "feat/other", "https://pr/1", "other's", "someone", False, "someone/fork")
    scene.ctx = serve(scene.tmp, world=world)
    engine = scene.ctx.engine
    engine.git = PassGit(world, scene.tmp)
    engine.git.remote_refs["pull/1/head"] = "h1"
    scene.cw = install(engine, scene.ctx.folder, [NOW])
    scene.cw.ref = Ref(REPOSITORY, "pr review", "1", "review-")


@given("the pull request of task 1 is at a head the local repository does not hold")
def _head_not_held(scene, cw_cleanup):
    review_world(scene)


@when("task 1 is stepped and its step prepares the worktree at that head")
def _prepares(scene):
    cw = scene.cw
    for _ in range(40):
        outcome = step_of(cw)
        if not waits_for_facts(outcome) or outcome.decision.step.endswith("git"):
            return
        cw.readied += cw.intake.read_wanted(cw.engine)
    pytest.fail("the step never reached the worktree")


@then("the step fetched nothing")
def _fetched_nothing(scene):
    assert asked(scene.cw, "git", "fetch") == []


@when("the git pass of alpha fetches")
def _git_pass(scene):
    scene.cw.readied = scene.cw.intake.git_pass(scene.cw.engine)


@then("task 1 is stepped again and prepares its worktree")
def _again_prepares(scene):
    cw = scene.cw
    assert (cw.ref.text(), "read") in cw.readied or (cw.ref.text(), "changed") in cw.readied
    assert not waits_for_facts(step_of(cw))
    assert cw.engine.git.inner._port.checked_out == [("pull/1/head", "h1")]


@given("task 1 of alpha is queued and has not begun")
def _not_begun(scene, cw_cleanup):
    scene.ctx = serve(scene.tmp)
    scene.cw = install(scene.ctx.engine, scene.ctx.folder, [NOW])
    scene.cw.ref = Ref(REPOSITORY, "task", "1", "")


@then("neither its branch nor a pull request of its branch was read")
def _branch_not_read(scene):
    cw = scene.cw
    settle(cw)      # the step goes on past what it waits for: still no branch of a task that has not begun
    assert [call[1] for call in cw.log if call[1] in ("branch_head", "pr_for_branch")] == []


# ---- the target is read again at a merge and before it is taken in

TARGET_AGE = 15     # the examples move the clock past it


@given(parsers.parse("the target moved on the code host {seconds:d} seconds ago"))
def _target_moved(scene, seconds):
    cw = scene.cw
    world = cw.ctx.world
    world.ancestry = set()      # the PR's head holds no head of the target that the cache does not
    world.remote[cw.target] = "moved-target"
    cw.clock[0] = NOW + seconds
    assert seconds > TARGET_AGE


def step_until(cw, done, limit=60):
    for _ in range(limit):
        if done():
            return
        cw.clock[0] += 60
        if waits_for_facts(step_of(cw)):
            cw.readied += cw.intake.read_wanted(cw.engine)
    pytest.fail("the step never got there")


@when("task 1 is stepped up to its merge")
def _stepped_to_merge(scene):
    cw = scene.cw
    step_until(cw, lambda: any(e.get("step") == "merge" and "result" in e for e in journal(cw.ctx).read()))


@then(parsers.parse('the merge of task 1 says "{result}"'))
def _merge_says(scene, result):
    said = [e["result"] for e in journal(scene.cw.ctx).read() if e.get("step") == "merge" and "result" in e]
    assert said == [result]
    assert asked(scene.cw, "host", "merge") == []


@given(parsers.parse("the git remote of alpha was fetched {seconds:d} seconds ago"))
def _fetched_ago(scene, seconds, cw_cleanup):
    assert seconds > TARGET_AGE
    scene.ctx = serve(scene.tmp)
    cw = install(scene.ctx.engine, scene.ctx.folder, [NOW])
    cw.ctx, cw.ref = scene.ctx, Ref(REPOSITORY, "task", "1", "")
    scene.cw = cw
    apply_read(cw.store, "git", Key("git", "fetch", (), cw.engine.repository), True, None, NOW - seconds, {})
    cw.clock[0] = NOW


@when("task 1 is stepped up to its merge of the target")
def _stepped_to_merge_base(scene):
    cw = scene.cw
    step_until(cw, lambda: asked(cw, "git", "merge_base") != [])


@then("alpha's remote was fetched again before the target was merged in")
def _fetched_before_merge_base(scene):
    log = scene.cw.log
    merged = position(log, "git", "merge_base")[0]
    assert [i for i in position(log, "git", "fetch") if i < merged] != []
