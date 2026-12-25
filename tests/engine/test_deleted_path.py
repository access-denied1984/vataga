"""What is left after the old decider and the step flags went (task 47d): a leftover journal, the shipped tags, `begun` with no `on_end`."""
import pytest

from vataga.engine import run

LEGACY = """
[workflows.legacy]
prefix = "old-"
works_on = "task"
id_pattern = "[0-9]+"
steps = ["take task", "worker", "checks"]
"""


def test_a_leftover_journal_of_a_workflow_without_nodes_breaks_no_listing(tmp_path, monkeypatch):
    """A user-layer workflow with only `steps` runs nothing; its journal is no workflow of the settings, for every reader."""
    from vataga.engine import daemon, inbox, refs, run
    from vataga.engine.journal import Journal
    from tests.engine.test_daemon import REPOSITORY, Machine
    from tests.engine.test_lists_read_nothing import rows_of
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = Machine(tmp_path, LEGACY)
    journal = Journal(REPOSITORY, "old-7", machine.state)
    journal.append({"workflow": "legacy"})
    journal.append({"started": "worker", "handle": "a", "source": "engine"})
    found = machine.core()
    engine = found.engines()[REPOSITORY]
    assert rows_of(found, machine) == []
    assert run.journals_of(engine) == []
    assert inbox.listing(machine.state, lambda repository: found.engines().get(repository)) == []
    ref = refs.Ref(REPOSITORY, "legacy", "7", "old-")
    found.tick()                                                    # starts nothing
    assert machine.calls == []
    assert run.worktree_keepers(engine, "b") == []
    with pytest.raises(inbox.AnswerError):
        inbox.stop_task(engine, ref)
    journal.append({"asked": "owner yes on merge", "options": {}, "head": "h1", "source": "daemon"})
    assert inbox.listing(machine.state, lambda repository: found.engines().get(repository)) == []


SHIPPED_TAGS = [("task", "take task", "takes"), ("task", "setup", "retries"), ("task", "close task", "closes"),
                ("task local", "take task", "takes"), ("task local", "setup", "retries"), ("task local", "close task", "closes"),
                ("epic", "setup", "retries"), ("epic", "close tasks", "closes"), ("epic", "close task", "closes"),
                ("epic local", "setup", "retries"), ("epic local", "close tasks", "closes"), ("epic local", "close task", "closes"),
                ("epic close", "close task", "closes")]


@pytest.mark.parametrize("workflow, node, tag", SHIPPED_TAGS)
def test_the_shipped_schemes_carry_the_tags_that_replace_the_step_flags(workflow, node, tag):
    """`takes`, `closes` and `retries` stand where the `StepSpec` flags stood: member_settled, the report's `taken` and the daemon's failures read them."""
    from tests.engine.test_run import LOADED
    assert tag in run.flow_of_settings(LOADED, workflow).tags(node)


def test_a_round_with_no_on_end_counts_every_step_as_begun():
    """`begun` has no default `on_end`: a scheme that names none exempts no step."""
    from vataga.engine import rounds
    assert rounds.begun([{"step": "cleanup", "result": "ok"}], None)
    assert not rounds.begun([{"step": "cleanup", "result": "ok"}], "cleanup")
