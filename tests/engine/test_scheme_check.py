"""The scheme check and what a scheme says of a failing step: a workflow that runs steps has an interrupt that reads `failures_in_row`,
and such an interrupt of the phase `first` reads only what the journal alone tells."""
import pytest

from vataga.engine.scheme import parse
from vataga.engine.scheme_check import check


class Live:
    def passes(self, role):
        return frozenset()

    def rounds(self, role):
        return None

    def setting(self, key):
        return "x"

    def setting_known(self, key):
        return True

    def verdicts(self, role):
        return ("done",)

    def writes_code(self, role):
        return False


def table(when="failures_in_row >= 3", phase="first"):
    nodes = {"work": {"kind": "role", "role": "worker", "next": "done"},
             "repair": {"kind": "wait", "until": "false", "next": "done"},
             "done": {"kind": "end"}}
    interrupts = {"step fails": {"phase": phase, "when": when, "to": "repair"}} if when else {}
    if not interrupts:
        del nodes["repair"]
    return {"start": "work", "nodes": nodes, "edges": {"work: rest": {"from": "work", "to": "@owner"}}, "interrupts": interrupts}


def errors(t):
    return [(p.path, p.key, p.message) for p in check(parse("task", t), Live()) if p.level == "error"]


@pytest.mark.parametrize("when", ["", "aborts_in_row >= 5"])
def test_a_scheme_that_runs_steps_and_reads_no_failures_is_refused(when):
    found = errors(table(when))
    assert [(path, key) for path, key, _ in found] == [("workflows.task", "interrupts")], found
    assert "failures_in_row" in found[0][2]


def test_a_scheme_that_runs_no_step_needs_no_failure_interrupt():
    assert errors({"start": "done", "nodes": {"done": {"kind": "end"}}}) == []


@pytest.mark.parametrize("read, name", [("closed", "closed"), ("visits('work') < 2", "visits"), ("setting('a') == 'x'", "setting")])
def test_a_failure_interrupt_that_reads_another_fact_is_refused(read, name):
    found = errors(table(f"failures_in_row >= 3 && ({read})"))
    assert [(path, key) for path, key, _ in found] == [("workflows.task.interrupts.step fails", "when")], found
    assert found[0][2].endswith(f": {name}"), found


def test_a_failure_interrupt_reads_every_fact_of_the_journal():
    assert errors(table("(failures_in_row >= 3 || aborts_in_row >= 5) && failure_cause != 'x' && failure_age < 3600"
                        " && failed_on == engine_commit && words_in_row('work') < 2")) == []


def test_an_interrupt_of_another_phase_may_read_other_facts():
    assert errors(table("failures_in_row >= 3 && closed", phase="before")) == []
