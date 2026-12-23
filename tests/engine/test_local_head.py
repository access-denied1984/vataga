"""The head of a task before and after its push (ADR 0023, decision 2): the local commit; the remote head is a fact of its own."""
from types import SimpleNamespace

from vataga.engine import fact_registry, per
from vataga.engine.ports import Pr, Task, read_facts

BRANCH = "feat/sp-1/task-1"
TASK = Task(number=1, title="task 1", state="open", status="ready")


def facts_of(local, remote, pr=None, local_head=True):
    """The facts of task 1 whose local branch is at `local` and whose remote branch is at `remote` (None: no such branch)."""
    asked = []
    host = SimpleNamespace(pr_for_branch=lambda branch: pr, branch_head=lambda branch: remote, default_branch=lambda: "main",
                           checks=lambda head: asked.append(head) or "passed")
    git = SimpleNamespace(branch_head=lambda branch, where: local, base_ahead=lambda *a: 0, conflict=lambda branch: False, commit=lambda branch: local)
    found = read_facts(SimpleNamespace(task=lambda number: TASK), host, 1, BRANCH, git=git, local_head=local_head)
    return found, asked


def test_the_head_of_a_task_that_was_not_pushed_is_its_local_commit():
    found, asked = facts_of("mine", None)
    assert (found.head, found.remote_head, found.checks, asked) == ("mine", None, "none", [])


def test_the_checks_of_a_local_commit_the_remote_lacks_are_not_asked_for():
    found, asked = facts_of("mine", "pushed", Pr(10, "open", "pushed", "main", BRANCH))
    assert (found.head, found.remote_head, found.checks, asked) == ("mine", "pushed", "none", [])


def test_the_checks_of_a_pushed_head_are_asked_for():
    found, asked = facts_of("mine", "mine")
    assert (found.head, found.remote_head, found.checks, asked) == ("mine", "mine", "passed", ["mine"])


def test_without_a_local_branch_the_head_is_the_remote_one():
    found, _ = facts_of(None, "pushed")
    assert (found.head, found.remote_head) == ("pushed", "pushed")


def test_a_merged_pull_request_names_the_head_pushed_though_its_branch_is_gone():
    found, _ = facts_of("mine", None, Pr(10, "merged", "mine", "main", BRANCH))
    assert found.remote_head == "mine"


def test_a_closed_pull_request_does_not_name_the_remote_head():
    found, _ = facts_of("mine", "newer", Pr(10, "closed", "old", "main", BRANCH))
    assert found.remote_head == "newer"


def test_a_reference_that_is_no_task_keeps_the_remote_head_as_its_head():
    found, _ = facts_of("mine", "pushed", local_head=False)
    assert found.head == "pushed"


def test_a_step_counts_while_the_remote_head_is_the_one_it_recorded():
    assert fact_registry.fact("remote_head").per is not None
    assert per.PER["remote_head"](SimpleNamespace(remote_head="pushed"), []) == "pushed"
    assert per.PER["remote_head"](SimpleNamespace(remote_head=None), []) is None
