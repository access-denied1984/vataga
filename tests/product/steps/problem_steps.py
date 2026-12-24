"""Steps of the `@task-1425` examples of `product/**/service-down.feature` and `budget.feature`: a service does not answer, and where the
problem of it is shown.

The daemon (for tracko, the core) of a fake world steps the tasks. The errors are the adapters' own, as in `service_steps`."""
from dataclasses import replace
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from tests.engine.test_daemon import Inline
from tests.product.steps import budget_steps, service_steps
from tests.product.steps.digest_steps import Phone
from tests.product.steps.repair_steps import RUNNING
from tests.product.update_world import UpdateWorld
from vataga.adapters.github.issues_transport import Transport
from vataga.dispatch.adapters.serve import Core
from vataga.intake.application.hooks import record_hook
from vataga.engine import api, daemon, inbox, run
from vataga.engine.journal import Journal

REPOSITORIES = {"alpha": 1, "beta": 2, "gamma": 3, "delta": 4}
TELEGRAM = '[telegram]\nvia = "none"\n'


def turn(world):
    """One turn of the daemon past the poll interval, its steps ended and every run finished."""
    world.turn()
    for handle, state in list(world.agent.state.items()):
        if state == RUNNING:
            world.agent.finish(handle)


def turns_until(world, done, count=60):
    for _ in range(count):
        if done():
            return
        turn(world)
    raise AssertionError([Journal(name, number, world.state).read()[-5:] for name, number in world.numbers.items()])


def build(scene, count=1):
    names = list(REPOSITORIES)[:count]
    world = scene.update = UpdateWorld(scene.tmp, repositories=names, numbers={name: REPOSITORIES[name] for name in names},
                                       engine_extra=TELEGRAM + getattr(scene, "extra", ""), code=False)
    scene.phone = world.daemon.notifier = Phone()
    return world


def fail_calls(scene, monkeypatch, port, method, call):
    """Every `method` of the `port` of each repository meets `call` (a service that does not answer); the tasks that met it are noted."""
    world, met = scene.update, set()
    for name, engine in world.engines.items():
        def failing(*args, name=name):
            met.add(name)
            call(args[0])
        monkeypatch.setattr(getattr(engine, port), method, failing)
    turns_until(world, lambda: len(met) == len(world.engines))


def rows(scene):
    status, found = api.ROUTES[("GET", "/api/problems")](SimpleNamespace(daemon=scene.update.daemon), {}, {}, b"")
    assert status == 200
    return found


def notices(state, name):
    """The inbox's rows that are the problem of the service `name` (`github`, `tracko`)."""
    return [item for item in inbox.listing(state, lambda repository: None) if item.id == "0" and item.title == name]


def pass_time(scene, seconds):
    for _ in range(seconds // 300 + 1):
        scene.update.advance(300)
        turn(scene.update)


@given("GitHub does not answer")
def _github_down(scene):
    scene.hour = None


@given("4 tasks need GitHub")
def _four_tasks(scene, monkeypatch):
    build(scene, 4)
    fail_calls(scene, monkeypatch, "host", "open_pr", service_steps.read_of_github)
    scene.hour = lambda: pass_time(scene, 3600)


@given("git has no connection and 4 tasks come to their push")
def _four_pushes(scene, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    build(scene, 4)
    fail_calls(scene, monkeypatch, "git", "push", service_steps.push_with_no_connection)
    scene.hour = lambda: pass_time(scene, 3600)


@given("the settings show a problem of GitHub in the queue only")
def _queue_only(scene):
    scene.extra = "[sources.github]\nshow = { queue = 0 }\n"


@when(parsers.parse("{count:d} hours pass"))
def _hours_pass(scene, monkeypatch, count):
    build(scene)
    fail_calls(scene, monkeypatch, "host", "open_pr", service_steps.read_of_github)
    pass_time(scene, count * 3600)


@then(parsers.parse("the queue shows 1 row for GitHub, and it says that {count:d} tasks wait"))
def _one_row_of_many(scene, count):
    [row] = rows(scene)
    assert (row["name"], len(row["waiting"])) == ("github", count), row


@then("the queue shows 1 row for GitHub")
def _one_row(scene):
    assert [row["name"] for row in rows(scene)] == ["github"]


@then("the inbox holds 1 notice of GitHub")
def _one_notice(scene):
    assert len(notices(scene.update.state, "github")) == 1


@then("the inbox holds no notice of GitHub")
def _no_notice(scene):
    assert notices(scene.update.state, "github") == []


@then("the inbox holds no notice of a held write")
def _no_held_write(scene):
    held = [item for item in inbox.listing(scene.update.state, scene.update.daemon.engines().get) if item.answer_text]
    assert held == []


@then("the owner's phone got 1 message")
def _one_message(scene):
    assert len(scene.phone.messages) == 1, scene.phone.messages


# ---- a service that fails again soon

def github_stops(scene, monkeypatch, *methods):
    """The `methods` of GitHub meet no answer while `scene.down`; `scene.met` notes each call that met it."""
    scene.down, scene.met = True, []
    host = scene.update.engines["alpha"].host
    for method in methods:
        def asked(*args, name=method, real=getattr(host, method), **kwargs):
            if scene.down:
                scene.met.append(name)
                service_steps.read_of_github(None)
            return real(*args, **kwargs)
        monkeypatch.setattr(host, method, asked)


@given("GitHub did not answer for an hour and the owner was told")
def _was_down_and_told(scene, monkeypatch):
    build(scene)
    github_stops(scene, monkeypatch, "open_pr")
    turns_until(scene.update, lambda: scene.met)
    pass_time(scene, 3600)
    assert len(scene.phone.messages) == 1, scene.phone.messages


@when("GitHub answers for a minute and then does not answer for an hour")
def _fails_again(scene, monkeypatch):
    scene.down = False
    world = scene.update
    for turn in range(2000):     # one tick of the core at a time: GitHub stops again as soon as it has answered, before the task goes further
        if any(e.get("step") == "open PR" and e.get("result") == "ok" for e in Journal("alpha", "1", world.state).read()):
            break
        if turn % 10 == 0:      # the clock moves on only now and then: what was read stays fresh for the step that waited for it
            world.advance(world.poll_interval + 1)
        world.tick()
        world.settle()
    github_stops(scene, monkeypatch, "pr_for_branch", "checks", "threads")       # what the task asks once its PR is open
    # what the passes read before the stop is stale, as after a delivery: the next step asks GitHub, not the cache
    record_hook(world.core.intake.store, ["github", "fake"], ["repo"], repository="alpha")
    turns_until(scene.update, lambda: scene.met)
    pass_time(scene, 3600)
    assert scene.met and [row["name"] for row in rows(scene)] == ["github"], (scene.met, rows(scene))


@then("the owner's phone got no other message")
def _no_other_message(scene):
    assert len(scene.phone.messages) == 1, scene.phone.messages


# ---- a merge the code host does not allow

def not_allowed(*args):
    return 405, {}, b'{"message": "Merge commits are not allowed on this repository."}'


@given("the code host answers 405 to the merge of task 1")
def _answers_405(scene, monkeypatch):
    world = build(scene)
    refused = scene.refused_merges = []

    def merge(pr, head):
        refused.append(pr)
        Transport(lambda: "token", fetch=not_allowed).send("PUT", f"/repos/o/r/pulls/{pr}/merge", {"sha": head})
    monkeypatch.setattr(world.engines["alpha"].host, "merge", merge)


def merge_is_refused(scene):
    """The daemon's turns until the merge was tried, the owner's yes given where it is asked."""
    world = scene.update

    def refused():
        for item in inbox.listing(world.state, world.daemon.engines().get):
            if item.kind == "merge":
                assert world.daemon.answer_tap(item.qid, "e:yes", "me") == "ok"
        return bool(scene.refused_merges)
    turns_until(world, refused)
    turn(world)


# ---- a long busy of tracko

@given(parsers.parse("the settings show a problem of tracko in the inbox after {seconds:d} seconds"))
def _tracko_shows(budget_scene, seconds):
    budget_scene.show = f"[sources.tracko]\nshow = {{ inbox = {seconds} }}\n"


class Turns:
    """A core and a daemon over rzd, turned on the test's clock."""

    def __init__(self, scene, rzd, clock):
        folder = scene.tmp / "rzd"
        settings_file = folder / "engine.toml"
        settings_file.write_text(settings_file.read_text().replace("[repositories.rzd]\n", '[repositories.rzd]\nengine = "new"\ncore = "pull"\n'))
        connect = lambda loaded, repository: rzd.engine
        quiet = dict(state=rzd.engine.state, connect=connect, clock=lambda: clock[0], log=lambda text: None, pool=Inline())
        self.rzd, self.clock = rzd, clock
        self.core = Core(folder / "machine.toml", machine="rzd-machine", **quiet)
        self.core.start()
        self.daemon = daemon.Daemon(folder / "machine.toml", **quiet)

    def turn(self):
        self.core.work()
        self.daemon.show_problems()

    def pass_until(self, moment, every=30):
        while self.clock[0] < moment:
            self.clock[0] = min(moment, self.clock[0] + every)
            self.turn()


@when(parsers.parse("the source tracko of rzd is busy for {seconds:d} seconds"))
def _tracko_is_busy(budget_scene, seconds):
    scene = budget_scene
    tracker = budget_steps.Tracko({number: budget_steps.card(number) for number in (1, 9)}, [1])
    _alpha, rzd = budget_steps.two_worlds(scene, tracker, getattr(scene, "show", ""))
    clock = scene.alpha.clock
    alpha = scene.alpha.engine      # the fake world's git and agent: once tracko reads again the step of rzd goes on past it
    rzd.engine = replace(rzd.engine, git=alpha.git, agent=alpha.agent, choose=alpha.choose)
    scene.turns = Turns(scene, rzd, clock)
    tracker.refuse_until = clock[0] + seconds
    Journal("rzd", 1, rzd.engine.state).append({"queued": True, "source": "engine"})
    from vataga.dispatch.application import ready as events
    events.record_event(scene.turns.core.store, "changed", "rzd", "rzd#1", {}, clock[0])
    scene.turns.turn()
    scene.turns.pass_until(tracker.refuse_until - 1)


@then("the inbox holds no problem of tracko")
def _no_problem_of_tracko(budget_scene):
    assert notices(budget_scene.rzd.engine.state, "tracko") == []


@then("the inbox holds one problem of tracko")
def _one_problem_of_tracko(budget_scene):
    assert len(notices(budget_scene.rzd.engine.state, "tracko")) == 1


@when("the source reads again")
def _reads_again(budget_scene):
    turns_ = budget_scene.turns
    turns_.rzd.tracker.refuse_until = None
    turns_.pass_until(turns_.clock[0] + 600)
