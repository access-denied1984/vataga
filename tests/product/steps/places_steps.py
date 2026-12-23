"""Steps of the rule "One place is one finding" (`product/findings/entered-once.feature`).

A finding is entered through `findings.enter` over the world of the plan (`rules_steps.world_of`), the files of the world are the ones the plan names (the
target's are `plan.base`); a role that notices something answers it from the plan (`finding_steps`). `scene` comes from conftest.
"""
from dataclasses import asdict

from pytest_bdd import given, parsers, then

from tests.product.steps.restated_steps import source_of
from tests.product.steps.rules_steps import plan_of, world_of
from tests.product.steps.workflow_steps import REPOSITORY
from vataga.engine import findings, refs
from vataga.engine.journal import Journal

SEEN, WHY = "it looks wrong", "in other words"


def paragraphs(first, second):
    """A file whose two paragraphs are on the given lines (`(first, last)` each), a blank line between them."""
    lines = [""] * second[1]
    for name, (a, b) in (("first", first), ("second", second)):
        lines[a - 1:b] = [f"the {name} paragraph, line {number}" for number in range(a, b + 1)]
    return "\n".join(lines) + "\n"


@given(parsers.parse('the file "{path}" holds a paragraph on lines {a:d} to {b:d} and another on lines {c:d} to {d:d}'))
def _paragraphs(scene, path, a, b, c, d):
    plan = plan_of(scene)
    plan.base[path] = plan.head[path] = paragraphs((a, b), (c, d))


@given(parsers.parse('the file "{path}" defines "{name}" on lines {a:d} to {b:d} on the target'))
def _on_target(scene, path, name, a, b):
    plan = plan_of(scene)
    plan.base[path] = plan.head[path] = source_of(path, [(name, a, b)])


@given(parsers.parse('the worker of task 1 commits {count:d} lines above "{name}", so that it is on lines {a:d} to {b:d} in its worktree'))
def _commits_above(scene, count, name, a, b):
    ctx = world_of(scene)
    world = ctx.world
    path = next(path for path, text in world.rules_base.items() if f"def {name}():" in text)
    moved = "\n" * count + world.rules_base[path]
    assert moved.splitlines()[a - 1] == f"def {name}():" and len(moved.splitlines()) >= b
    world.rules_at["head-moved"] = {**world.rules_base, path: moved}
    world.local["feat/sp-1/task-1"] = "head-moved"      # the commit the worktree of task 1 holds: what the engine reads a role's files at


def enter(scene, location, **more):
    return findings.enter(world_of(scene).engine, findings.make(location, SEEN, WHY), **more)[0]


@given(parsers.parse('a finding at "{location}" was entered and is not ended'))
def _entered(scene, location):
    scene.ctx = world_of(scene)
    enter(scene, location)


@given(parsers.parse('a finding at "{location}" was entered and ended with no task filed'))
def _ended(scene, location):
    scene.ctx = world_of(scene)
    ref = enter(scene, location)
    Journal(REPOSITORY, ref.name(), scene.ctx.engine.state).append({"ended": "done", "source": "engine"})


@given(parsers.parse('a finding at "{location}" was entered with no place recorded and is not ended'))
def _entered_before_places(scene, location):
    """The journal as it was written before places were recorded: the record has neither `place` nor `digest`."""
    scene.ctx = world_of(scene)
    engine = scene.ctx.engine
    found = findings.make(location, SEEN, WHY)
    name = findings.workflow_of(engine.loaded, REPOSITORY)
    ref = refs.of_name(engine.loaded, REPOSITORY, f"{engine.loaded.workflow_value(REPOSITORY, name, 'prefix') or ''}{findings.marker(found)}")
    Journal(REPOSITORY, ref.name(), engine.state, first={"workflow": name, "source": "engine"}).append(
        {"finding": asdict(found), "marker": findings.marker(found), "source": findings.SOURCE})


@given(parsers.parse('the engine entered the finding of the flaky test "{test}" and it is not ended'))
def _engine_entered(scene, test):
    scene.ctx = world_of(scene)
    engine = scene.ctx.engine
    place = findings.intake.place_of_test(test, engine.loaded.repository_value(REPOSITORY, "checks.test_place_from"))
    findings.enter(engine, findings.make(f"{test.split('::')[0]}:1", f"`{test}` passed when run again", "a check that fails without a change sends every task back to its worker"),
                   place=place, engine_test=True, again=True)


def stop_by_owner(scene, ref):
    """The owner's stop of a finding: the stop action, then the end of the round it closes."""
    journal = Journal(REPOSITORY, ref.name(), world_of(scene).engine.state)
    journal.append({"action": "stop", "aborted": [], "reason": "stopped by the owner", "source": "owner"})
    journal.append({"ended": "stopped by the owner", "source": "engine"})


@given(parsers.parse('a finding at "{location}" was entered and the owner stopped it'))
def _entered_stopped(scene, location):
    scene.ctx = world_of(scene)
    stop_by_owner(scene, enter(scene, location))


@given(parsers.parse('a finding at "{location}" was entered with no place recorded and the owner stopped it'))
def _entered_before_places_stopped(scene, location):
    _entered_before_places(scene, location)
    engine = world_of(scene).engine
    ref, _ = next(item for item in findings.of_command(engine, "finding", "") if item)
    stop_by_owner(scene, ref)


@given(parsers.parse('the engine entered the finding of the flaky test "{test}" and the owner stopped it'))
def _engine_entered_stopped(scene, test):
    _engine_entered(scene, test)
    engine = world_of(scene).engine
    ref, _ = next(item for item in findings.of_command(engine, "finding", "") if item)
    stop_by_owner(scene, ref)


def on_target(scene, change):
    """Changes the file of `tests/a.py` on the target, as a commit of someone else would."""
    world = world_of(scene).world
    path = "tests/a.py"
    lines = world.rules_base[path].split("\n")
    world.rules_base[path] = "\n".join(change(lines))
    world.rules_head = None


def test_range(lines, name):
    first = next(i for i, line in enumerate(lines) if line == f"def {name}():")
    last = first
    while last + 1 < len(lines) and lines[last + 1].startswith("    "):
        last += 1
    return first, last


def changed(lines, name):
    first, last = test_range(lines, name)
    lines[last] = "    return 1"
    return lines


def removed(lines, name):
    first, last = test_range(lines, name)
    return lines[:first] + [""] * (last - first + 1) + lines[last + 1:]


@given(parsers.parse('a line of "{name}" changed on the target since'))
def _line_changed(scene, name):
    world_of(scene)
    on_target(scene, lambda lines: changed(lines, name))


@given(parsers.parse('"{name}" was removed on the target since'))
def _removed(scene, name):
    world_of(scene)
    on_target(scene, lambda lines: removed(lines, name))


@given(parsers.parse('a line of "{name}" changed and {count:d} lines were added above "{above}" on the target since'))
def _changed_and_added(scene, name, count, above):
    world_of(scene)
    on_target(scene, lambda lines: [""] * count + changed(lines, name))


def records(scene):
    """`[(finding, entries of its journal)]` of the findings of the repository."""
    engine = world_of(scene).engine
    found = []
    for ref, _ in findings.of_command(engine, "finding", ""):
        entries = Journal(REPOSITORY, ref.name(), engine.state).read()
        found.append((next(entry["finding"] for entry in entries if "finding" in entry), entries))
    return found


def at(scene, location):
    return [entries for record, entries in records(scene) if record["location"] == location]


@then(parsers.parse('no finding was entered and the finding at "{location}" covers it'))
def _covers(scene, location):
    assert [record["location"] for record, _ in records(scene)] == [location], [record["location"] for record, _ in records(scene)]
    assert any("covered" in entry for entry in at(scene, location)[0])


@then(parsers.parse('no finding was entered and the finding of the flaky test "{test}" covers it'))
def _flaky_covers(scene, test):
    found = records(scene)
    assert [record["seen"] for record, _ in found] == [f"`{test}` passed when run again"], [record["location"] for record, _ in found]
    assert any("covered" in entry for entry in found[0][1])


@then(parsers.parse('a finding of the flaky test "{test}" was entered'))
def _flaky_entered(scene, test):
    seen = [record["seen"] for record, _ in records(scene)]
    assert f"`{test}` passed when run again" in seen, seen


@then(parsers.parse('the journal of the finding at "{location}" records the place "{place}"'))
def _records_place(scene, location, place):
    [entries] = at(scene, location)
    assert place in [entry.get("place") for entry in entries], entries
