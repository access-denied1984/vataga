"""Steps of the `@task-1470` scenarios of `product/**/service-down.feature`: a service fails under the push step of task 1, and then answers.

The core of the fake world steps the task. The errors are the adapters' own: the transport over a network that is not there, and the git
adapter over a remote nothing listens on."""
from pytest_bdd import given, parsers, then, when

from vataga.adapters.github.issues_transport import Transport
from vataga.engine.adapters.git import GitAdapter
from vataga.engine.journal import Journal
from tests.product.steps.core_steps import quiet
from tests.product.update_world import UpdateWorld

NOBODY = "http://127.0.0.1:9/demo.git"      # nothing listens on the port: the connection is refused at once


def unreachable(*args):
    raise ConnectionRefusedError("no connection")


def read_of_github(folder):
    Transport(lambda: "token", fetch=unreachable).get("/repos/o/r/git/ref/heads/x")


def push_with_no_connection(folder):
    GitAdapter(folder, "main", folder, NOBODY, "x").push(folder, None)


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
