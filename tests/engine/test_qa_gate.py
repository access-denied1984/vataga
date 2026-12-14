"""The QA gate of the shipped schemes `task` and `task local` reads the label from `qa.label`, per repository."""
import pytest

from vataga import shipped
from vataga.engine import interpret, settings
from vataga.engine.ports import Task
from tests.engine.cases import CHECKED, EARLY, PR, e, facts, through_stands

LOADED = settings.load(None, shipped=shipped.DIR, machine_text='[repositories."o/r".qa]\nlabel = "needs walk"\n')
LOCAL = EARLY[:3] + [e("worker", "done", "h1"), e("reviewer", "go", "h1"), e("checks", "passed", "h1")]


def decide(repository, label, journal, workflow, **kw):
    task = Task(1, "a task", "open", None, labels=(label,))
    live = settings.SettingsLive(LOADED, repository)
    scheme, found = LOADED.scheme(repository, workflow), facts(task=task, **kw)
    decision = through_stands(lambda log: interpret.decide(scheme, found, log, live)[0], journal, found.head)
    return getattr(decision, "name", None) or getattr(decision, "step", None) or getattr(decision, "reason", None)


@pytest.mark.parametrize("repository, label, step", [
    ("o/r", "needs walk", "qa"), ("o/r", "qa", "owner yes on merge"),
    ("o/other", "qa", "qa"), ("o/other", "needs walk", "owner yes on merge")])
def test_qa_gate_reads_configured_label_task(repository, label, step):
    assert decide(repository, label, CHECKED, "task", **PR) == step


@pytest.mark.parametrize("repository, label, step", [
    ("o/r", "needs walk", "qa"), ("o/r", "qa", "owner yes on merge"),
    ("o/other", "qa", "qa"), ("o/other", "needs walk", "owner yes on merge")])
def test_qa_gate_reads_configured_label_task_local(repository, label, step):
    assert decide(repository, label, LOCAL, "task local") == step


@pytest.mark.parametrize("role", ["reviewer", "pr reviewer"])
def test_reviewer_skills_exclude_receiving_code_review(role):
    assert LOADED.value(f"roles.{role}.skills") == []


def test_an_empty_qa_label_is_refused():
    with pytest.raises(settings.SettingsError) as error:
        settings.load(None, shipped=shipped.DIR, machine_text='[repository_defaults.qa]\nlabel = ""\n')
    assert error.value.path == "repository_defaults.qa.label"
