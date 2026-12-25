"""A head of a task whose own example still carries the target tag (`rules.still_off`, `run.run_rules`)."""
import threading
import time
import tomllib
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from vataga import shipped
from tests.engine import staged
from tests.engine.cases import e, facts
from tests.engine.order_cases import CHECKED
from vataga.engine import interpret, rules, run
from vataga.engine.decisions import Step
from vataga.ports.tracker import TrackerError

FEATURE = "Feature: A\n\n  @target @task-{}\n  Scenario: x\n    Given a\n"
PATH = "product/a.feature"


def test_an_example_with_the_own_tag_and_the_target_tag_is_still_off():
    found = rules.still_off({"@task-1"}, "@target", {PATH: FEATURE.format(1)})
    assert found == [f"{PATH}:4: this example of the task is still off"]


@pytest.mark.parametrize("text", [FEATURE.format(2), FEATURE.format(1).replace("@target ", ""), "not a feature\n", None])
def test_another_tasks_example_one_turned_on_and_an_unreadable_file_are_not(text):
    assert rules.still_off({"@task-1"}, "@target", {PATH: text}) == []


def test_each_examples_block_that_is_off_is_named_at_its_own_line():
    text = ("Feature: A\n\n  @task-1\n  Scenario Outline: x\n    Given <a>\n\n    @target\n    Examples: one\n      | a |\n      | 1 |\n\n"
            "    Examples: two\n      | a |\n      | 2 |\n")
    assert rules.still_off({"@task-1"}, "@target", {PATH: text}) == [f"{PATH}:8: this example of the task is still off"]


def ask(number, works="task", members=()):
    tracker = SimpleNamespace(epic_tasks=lambda id: list(members))
    return run.own_numbers(SimpleNamespace(works=run.WORKS_ON[works], ref=SimpleNamespace(id=str(number)), tracker=tracker))


def test_a_task_answers_for_itself():
    assert ask(5) == [5]


def test_an_epic_answers_for_its_members():
    assert ask(9, "epic", members=[1, 2]) == [1, 2]


def test_members_that_cannot_be_read_hold_the_step():
    def down(id):
        raise TrackerError("down")
    ctx = SimpleNamespace(works=run.WORKS_ON["epic"], ref=SimpleNamespace(id="9"), tracker=SimpleNamespace(epic_tasks=down))
    with pytest.raises(run.Unreadable):
        run.own_numbers(ctx)


def split_tracker(states, parents, unreadable=()):
    """A tracker of split tasks: `{number: state}` and `{part: parent}`."""
    def members(id):
        if int(id) in unreadable:
            raise TrackerError("down")
        return [SimpleNamespace(number=n, state=states[n]) for n, parent in parents.items() if parent == int(id)]
    return SimpleNamespace(parent_of=parents.get, epic_members=members)


def ask_part(tracker, number=4):
    return run.own_numbers(SimpleNamespace(works=run.WORKS_ON["task"], ref=SimpleNamespace(id=str(number)), tracker=tracker))


@pytest.mark.parametrize("open_tasks, own", [
    ((4,), [4, 2, 1]),          # the last part of the last part answers for both wholes
    ((4, 3), [4, 2]),           # a sibling of the parent is open
    ((4, 5), [4]),              # a sibling is open: nothing above is asked, whatever is closed there
])
def test_the_last_open_part_answers_for_the_wholes_above_it(open_tasks, own):
    states = {n: "open" if n in open_tasks else "closed" for n in (1, 2, 3, 4, 5)}
    assert ask_part(split_tracker(states, {4: 2, 5: 2, 2: 1, 3: 1})) == own


def test_siblings_that_cannot_be_read_hold_the_step():
    with pytest.raises(run.Unreadable):
        ask_part(split_tracker({4: "open", 5: "closed"}, {4: 2, 5: 2}, unreadable=(2,)))


class Parts:
    """Two parts, 2 and 3, of task 1, whose example is off at both heads; a merge closes the part it merges."""

    def __init__(self):
        self.states, self.merged = {2: "open", 3: "open"}, []
        self.tracker = split_tracker(self.states, {2: 1, 3: 1})

    def merge(self, number):
        time.sleep(0.05)        # an unlocked second merge would read the first part open meanwhile
        self.states[number] = "closed"
        self.merged.append(number)


class PartsGit:
    def __init__(self, parts, number, folder):
        self.parts, self.number, self.folder = parts, number, folder

    def contains(self, ancestor, head, fetch): return True
    def paths_at(self, commit): return [PATH]
    def text_at(self, commit, path): return FEATURE.format(1)
    def main_checkout(self): return self.folder

    @contextmanager
    def integration_lock(self, wait):
        yield

    def prepare_merge(self, *args):
        return SimpleNamespace(outcome="ready", old="t0", new="m")

    def apply_merge(self, *args):
        self.parts.merge(self.number)
        return "applied"


def part(tmp_path, parts, number, checked=True):
    values = {"rules.paths": ["product/**"], "rules.task_tag": "@task-{number}", "rules.target_tag": "@target",
              "merge_via": "host", "merge_method": "merge", "merge_message": "merge {number}: {title}"}
    host = SimpleNamespace(pr_for_branch=lambda branch: None, branch_head=lambda branch: "t0", merge=lambda pr, head: parts.merge(number),
                           pr=lambda pr: SimpleNamespace(merge_commit="mc", state="merged", head="h", commits=1),
                           first_parents=lambda sha, count: ["t0"])
    return SimpleNamespace(
        engine=SimpleNamespace(repository="demo", state=tmp_path), host=host, git=PartsGit(parts, number, tmp_path), tracker=parts.tracker,
        ref=SimpleNamespace(id=str(number)), subject=SimpleNamespace(id=number, number=number, title="x"), branch=f"feat/{number}",
        flow=SimpleNamespace(tags=lambda node: {"rules_check"} if node == "rules" else set()),
        entries=[{"step": "rules", "result": "ok", "head": "h"}] if checked else [],
        facts=SimpleNamespace(base="master", head="h", pr=7, wanted=None, target="master", in_epic_branch=False, epic=None),
        source=lambda: ("local", False), journal=SimpleNamespace(append=lambda entry: None),
        loaded=SimpleNamespace(repository_value=lambda repository, key: values.get(key), value=lambda key, default=None: 1),
        works=run.WORKS_ON["task"])


@pytest.mark.parametrize("merge", [lambda ctx: run.host_merge_now(ctx, "merge"), lambda ctx: run.git_merge_locally(ctx, "merge locally")],
                         ids=["code host", "local"])
def test_of_two_last_parts_at_once_the_second_one_answers(tmp_path, merge):
    parts, found = Parts(), []
    threads = [threading.Thread(target=lambda n=n: found.append(merge(part(tmp_path, parts, n)))) for n in (2, 3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert sorted(done.result for done in found) == ["ok", "still off"] and len(parts.merged) == 1
    [second] = [done for done in found if done.result == "still off"]
    assert second.data["problems"] == [f"{PATH}:4: this example of the task is still off"]


def test_a_flow_that_never_checked_the_rules_merges_as_before(tmp_path):
    parts = Parts()
    parts.states[3] = "closed"
    assert run.host_merge_now(part(tmp_path, parts, 2, checked=False), "merge").result == "ok"


@pytest.mark.parametrize("workflow, merge", [("task", "merge"), ("task local", "merge locally"), ("epic", "merge"), ("epic local", "merge locally")])
def test_a_merge_that_finds_an_example_off_goes_back_to_the_rules(workflow, merge):
    edges = tomllib.loads((shipped.DIR / "defaults.toml").read_text(encoding="utf-8"))["workflows"][workflow]["edges"]
    assert [edge["to"] for edge in edges.values() if edge["from"] == merge and edge.get("when") == "result == 'still off'"] == ["rules"]


def test_the_rules_are_asked_again_at_the_head_they_passed():
    journal = CHECKED + [e("open PR", "ok", "h1"), e("owner yes on merge", "yes", "h1", "owner"), e("merge", "still off", "h1")]
    decision = interpret.decide(staged.shipped().scheme("", "task"), facts(pr=7), journal, staged.live())[0]
    assert isinstance(decision, Step) and decision.name == "rules"
