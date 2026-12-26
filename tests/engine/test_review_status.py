"""The status for review (#1134): the action's `optional`, the fact `pr_open` and the nodes of the shipped `task` workflow."""
from types import SimpleNamespace

import pytest

from vataga.engine import pin, ports, run
from vataga.engine.fact_registry import FACTS
from tests.product.world import LOADED, World, Host, Tracker
from vataga.engine.ports import Pr


def ctx(mapped, **args):
    calls = []
    works = SimpleNamespace(set_status=lambda engine, facts, event: calls.append(event))
    loaded = SimpleNamespace(value=lambda path, default=None: mapped.get(path.rsplit(".", 1)[1], default))
    return SimpleNamespace(works=works, engine=SimpleNamespace(repository="demo"), loaded=loaded, facts=None, args=args), calls


def test_an_optional_status_the_repository_maps_is_set():
    found, calls = ctx({"review": "in-review"}, status="review", optional=True)
    assert run.run_set_status(found, "review status") == run.Done("ok") and calls == ["review"]


def test_an_optional_status_the_repository_does_not_map_is_skipped():
    found, calls = ctx({"taken": "taken"}, status="review", optional=True)
    assert run.run_set_status(found, "review status") == run.Done("ok", {"skipped": True}) and calls == []


def test_a_status_that_is_not_optional_is_asked_of_the_tracker():
    found, calls = ctx({}, status="taken")
    assert run.run_set_status(found, "take task") == run.Done("ok") and calls == ["taken"]


@pytest.mark.parametrize("state, expected", [("open", True), ("merged", False), ("closed", False), (None, False)])
def test_pr_open_says_whether_the_pr_of_the_branch_is_open(state, expected):
    world = World()
    if state:
        world.prs["feat/x"] = Pr(10, state, "h1", "main", "feat/x", "u")
    found = ports.read_facts(Tracker(world), Host(world), 1, "feat/x", "main")
    assert found.pr_open is expected and FACTS["pr_open"].read(found) is expected


def after(scheme, node):
    """Where `node` goes on: the targets of its edges but the owner's and the way back to review."""
    return [e.to for e in scheme.edges_from(node) if e.to != "@owner" and e.to != "back to review"]


def test_the_task_workflow_sets_the_status_for_review_and_the_local_one_does_not():
    task, local = (LOADED.scheme("demo", name) for name in ("task", "task local"))
    review = ("set status", {"status": "review", "optional": True})
    assert after(task, "filing contract") == ["taking"] and task.nodes["taking"].kind == "xor" and after(task, "taking") == ["take task"]
    assert [(e.to, e.when) for e in task.edges_from("taking") if e.when] == [("back to review", "pr_open")]
    assert (task.nodes["back to review"].do, task.nodes["back to review"].args) == review
    assert after(task, "back to review") == ["branch"] and "takes" in task.nodes["back to review"].tags
    assert after(task, "open PR") == ["review status"] and after(task, "review status") == ["qa gate"]
    assert (task.nodes["review status"].do, task.nodes["review status"].args) == review
    assert after(local, "filing contract") == ["take task"] and not [n for n in local.nodes.values() if n.args.get("status") == "review"]


def test_a_pin_that_may_name_pr_open_is_of_a_higher_registry_than_the_engines_without_the_fact():
    assert pin.REGISTRY >= 6        # 5 is the registry of the engines that do not know `pr_open`
