"""Steps of the plan examples: the plan a task body carries, and the size label `add tasks` gives a card."""
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from tests.engine.test_run_add_tasks import Tracker, ctx_for, finding, verdict
from vataga.engine import run
from vataga.plan.domain import plan_of

BODIES = {
    'no section "Steps"': "A card.\n\n## Notes\nnothing to plan\n",
    'a section "Steps" of 3 items, each with a goal and a test':
        "## Steps\n" + "".join(f"{n}. Goal {n}\n   Files: a{n}.py\n   Green: tests/test_a.py::test_{n}\n" for n in (1, 2, 3)),
    'a section "Steps" whose second item has no test':
        "## Steps\n1. Goal 1\n   Green: tests/test_a.py::test_1\n2. Goal 2\n   Files: b.py\n",
    'a section "Steps" whose first item has the size "xl"':
        "## Steps\n1. Goal 1\n   Green: tests/test_a.py::test_1\n   Size: xl\n2. Goal 2\n   Green: tests/test_a.py::test_2\n",
}


@given(parsers.parse("a task body with {section}"))
def _body(scene, section):
    scene.body = BODIES[section]


@when("its plan is read")
def _read(scene):
    scene.found, scene.problems = plan_of(scene.body)


@then("it has no plan and no problem")
def _nothing(scene):
    assert (scene.found, scene.problems) == (None, ())


@then(parsers.parse("it has a plan of {count:d} steps"))
def _plan_of(scene, count):
    assert scene.problems == () and [step.number for step in scene.found.steps] == list(range(1, count + 1))
    assert all(step.goal and step.green for step in scene.found.steps)


@then(parsers.parse('it has no plan and the problem "{problem}"'))
def _problem(scene, problem):
    assert scene.found is None and [one.split(":")[0] for one in scene.problems] == [problem]


@given(parsers.parse('the repository\'s cards.size_labels map "{size}" to "{label}"'))
def _size_labels(scene, size, label):
    scene.size_labels = {size: label}


@when(parsers.parse('a card with the size "{size}" is filed by add tasks'))
def _file(scene, size):
    scene.tracker = Tracker()
    ctx = ctx_for(scene.tracker, verdict({**finding(), "size": size}))
    ctx.loaded = SimpleNamespace(repository_value=lambda repository, key: scene.size_labels if key == "cards.size_labels" else None)
    ctx.engine = SimpleNamespace(repository="r")
    assert run.run_add_tasks(ctx, "file").result == "ok"


@then(parsers.parse('the filed task has the label "{label}"'))
def _label(scene, label):
    assert [issue["labels"] for issue in scene.tracker.issues.values()] == [(label,)]
