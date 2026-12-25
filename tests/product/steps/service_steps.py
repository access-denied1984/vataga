"""Steps of the `@task-1470` scenarios of `product/**/service-down.feature`: a service fails under the push step of task 1, and then answers.

The core of the fake world steps the task. The errors are the adapters' own: the transport over a network that is not there, and the git
adapter over a remote nothing listens on."""
from pytest_bdd import given, parsers, then, when

from tests.engine.test_daemon import Machine
from tests.engine.test_finding_workflow import BUG, TRIAGE, Tracker, enter, investigate, world_of
from vataga.adapters.github.issues_transport import Transport
from vataga.engine import application, inbox, run
from vataga.engine.adapters.git import GitAdapter
from vataga.engine.journal import Journal
from tests.product.steps.core_steps import quiet
from tests.product.core_driver import over_machine
from tests.product.update_world import UpdateWorld

NOBODY = "http://127.0.0.1:9/demo.git"      # nothing listens on the port: the connection is refused at once


def unreachable(*args):
    raise ConnectionRefusedError("no connection")


def read_of_github(folder):
    Transport(lambda: "token", fetch=unreachable).get("/repos/o/r/git/ref/heads/x")


def push_with_no_connection(folder):
    GitAdapter(folder, "main", folder, NOBODY, "x").push(folder, None)


class Outage(Tracker):
    """The tracker of a finding that stops answering once it has made a task and was asked to make another; the error is the transport's own."""
    down = None

    def _call(self, method):
        if self.down is None and method == "create_task" and self.issues:
            self.down = True
        if self.down:
            Transport(lambda: "token", fetch=unreachable).get("/repos/o/r/issues")
        super()._call(method)


def journal_of_finding(scene):
    return Journal(scene.engine.repository, scene.ref.name(), scene.engine.state).read()


def finding_turns(scene, done, count=60):
    """Turns of the core until `done()`, each after the longest backoff these turns can have set."""
    for _ in range(count):
        if done():
            return
        scene.machine.time += 3600
        scene.daemon.poll()
        scene.daemon.tick()
    raise AssertionError(journal_of_finding(scene))


def turns(world, done, count=600):
    """Turns of the world until `done()`. The clock moves only every third turn: a read of the pass is fresh for a poll interval."""
    for turn in range(count):
        if done():
            return
        if turn % 3 == 0:
            world.advance(world.poll_interval + 1)
        world.tick()
        quiet(world)
        for _role, _number, handle in world.agent.starts:
            world.agent.finish(handle)


def journal_of(world):
    return Journal("alpha", "1", world.state).read()


@given(parsers.re(r"(?P<what>a read of GitHub|a push that has no connection) fails (?P<times>\d+) times in a row for task 1"))
def _fails(scene, monkeypatch, what, times):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",))
    engine = world.engine("alpha")
    port, method, node, call = ((engine.host, "open_pr", "open PR", lambda args: read_of_github(args))        # it reads for the PR first
                                if what == "a read of GitHub" else (engine.git, "push", "push", lambda args: push_with_no_connection(args)))
    scene.node = node
    real, failed = getattr(port, method), []
    scene.down = True

    def failing(*args):
        if scene.down:
            failed.append(args)
            call(args[0])
        return real(*args)
    monkeypatch.setattr(port, method, failing)
    turns(world, lambda: len(failed) >= int(times))
    assert len(failed) >= int(times), journal_of(world)
    scene.failed = engine


@when("the service answers again")
def _answers(scene):
    scene.down = False
    turns(scene.update, lambda: any(e.get("step") == scene.node for e in journal_of(scene.update)))


@then("task 1 goes on")
def _goes_on(scene):
    found = journal_of(scene.update)
    assert any(e.get("step") == scene.node and e.get("result") == "ok" for e in found), found
    assert not [e for e in found if "error" in e], found


# ---- an outage in the middle of filing the tasks of a finding

@given("GitHub does not answer after the first of 2 tasks of a finding was filed")
def _fails_after_the_first(scene):
    tasks = [{"title": "first", "body": "one", "test": BUG}, {"title": "second", "body": "two", "test": {**BUG, "path": "tests/bugs/test_other.py"}}]
    tracker = Outage()
    scene.tmp.mkdir()
    scene.machine = Machine(scene.tmp)
    engine, _agent = world_of(scene.tmp, {"orchestrator": [investigate("standalone")], "triage": [("confirmed", {**TRIAGE, "tasks": tasks})]},
                              tracker=tracker)
    scene.machine.step = lambda _engine, ref: run.step(engine, ref)
    scene.daemon = over_machine(scene.machine)
    scene.engine, scene.ref = engine, enter(engine, task=7)
    finding_turns(scene, lambda: any("waiting" in e and e.get("transient") for e in journal_of_finding(scene)))
    assert len(tracker.issues) == 1, journal_of_finding(scene)


@when("GitHub answers again and the engine steps the finding until it ends")
def _answers_the_finding(scene):
    scene.engine.tracker.down = False
    finding_turns(scene, lambda: any(str(e.get("step", "")).startswith("close finding") and e.get("result") == "ok" for e in journal_of_finding(scene)))


@then(parsers.parse("the finding has filed {count:d} tasks"))
def _has_filed(scene, count):
    found = journal_of_finding(scene)
    assert [issue["title"] for issue in scene.engine.tracker.issues.values()] == ["first", "second"], found
    assert [e["result"] for e in found if str(e.get("step", "")).startswith("add tasks") and "result" in e] == ["ok"], found
    assert not [e for e in found if "error" in e], found


@then("the inbox holds no question of the finding")
def _no_question(scene):
    if scene.feature == "forbidden-word.feature":
        return _no_question_at_all(scene)
    assert not inbox.open_ask(journal_of_finding(scene))


def _no_question_at_all(scene):
    """`forbidden-word.feature`: no service was down there, so no notice either."""
    assert [item for item in application.list_inbox(scene.ctx) if item["ref"] == scene.finding.text()] == []
