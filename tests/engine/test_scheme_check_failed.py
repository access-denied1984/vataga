"""The scheme check and the result `failed` of a role node: an edge may read it, the limits of the answering node count, and a role
node without a failed edge is a warning (task 1135)."""
import pytest

from vataga.engine.scheme import parse
from vataga.engine.scheme_check import check

ANSWERING = "{setting:questions.answered_by}"


class Live:
    def __init__(self, answered_by="owner", rounds=None, repository="r"):
        self.answered_by, self._rounds, self.repository = answered_by, rounds or {}, repository

    def passes(self, role):
        return frozenset()

    def rounds(self, role):
        return self._rounds.get(role)

    def setting(self, key):
        return {"questions.answered_by": self.answered_by}.get(key)

    def setting_known(self, key):
        return key == "questions.answered_by"

    def verdicts(self, role):
        return {"worker": ("done", "ask_owner"), "orchestrator": ("answer", "escalate")}.get(role, ())

    def writes_code(self, role):
        return False

    def authorities(self):
        return {}


def table(failed=True, answering_failed=True):
    edges = {
        "worker: done": {"from": "worker", "to": "done", "when": "result == 'done'"},
        "worker: ask": {"from": "worker", "to": "orchestrator", "when": "result == 'ask_owner' && role_answers('worker') && visits('orchestrator') < 12"},
        "worker: rest": {"from": "worker", "to": "@owner"},
        "orchestrator: answer": {"from": "orchestrator", "to": "worker", "when": "result == 'answer'"},
        "orchestrator: rest": {"from": "orchestrator", "to": "@owner"},
    }
    if failed:
        edges["worker: failed"] = {"from": "worker", "to": "worker", "when": "result == 'failed'", "return": True}
    if answering_failed:
        edges["orchestrator: failed"] = {"from": "orchestrator", "to": "orchestrator", "when": "result == 'failed'", "return": True}
    return {
        "start": "worker",
        "nodes": {
            "worker": {"kind": "role", "role": "worker", "on_limit": "worker limit"},
            "orchestrator": {"kind": "role", "role": ANSWERING, "on_limit": "worker limit"},
            "worker limit": {"kind": "ask", "options": ["one more round", "stop"]},
            "done": {"kind": "end"},
            "stopped": {"kind": "end"},
        },
        "edges": {**edges,
                  "limit: answering": {"from": "worker limit", "to": "orchestrator", "when": "role_answers('worker limit') && visits('worker limit') < 2", "order": 0},
                  "limit: stop": {"from": "worker limit", "to": "stopped", "when": "result == 'stop'"},
                  "limit: more": {"from": "worker limit", "to": "worker"}},
    }


def run(t, live):
    return check(parse("task", t), live)


def errors(problems):
    return [p for p in problems if p.level == "error" and p.key != "interrupts"]      # no failure interrupt: test_scheme_check.py


def test_an_edge_reading_failed_of_a_role_node_is_accepted():
    assert errors(run(table(), Live(rounds={"worker": 3}))) == []


def test_an_edge_reading_failed_is_accepted_when_the_owner_answers():
    assert errors(run(table(), Live("owner", {"worker": 3}))) == []


def test_an_edge_reading_failed_is_accepted_when_a_role_with_rounds_answers():
    assert errors(run(table(), Live("orchestrator", {"worker": 3, "orchestrator": 5}))) == []


def test_a_role_result_that_is_not_a_verdict_is_still_refused():
    t = table()
    t["edges"]["worker: failed"]["when"] = "result == 'bogus'"
    assert [p for p in errors(run(t, Live(rounds={"worker": 3}))) if p.path.endswith("worker: failed")]


def test_the_answering_node_under_the_owner_needs_no_limit_to_close_a_cycle():
    # the owner answers: the node never runs, so its failed edge to itself is no cycle
    t = table()
    t["nodes"]["orchestrator"].pop("on_limit")
    assert not [p for p in errors(run(t, Live("owner", {"worker": 3}))) if p.message.startswith("cycle")]


def test_the_answering_role_with_rounds_closes_its_own_cycle():
    assert not [p for p in errors(run(table(), Live("orchestrator", {"worker": 3, "orchestrator": 5}))) if p.message.startswith("cycle")]


def test_the_answering_role_without_rounds_leaves_its_cycle_open():
    found = [p for p in errors(run(table(), Live("orchestrator", {"worker": 3}))) if p.message.startswith("cycle")]
    assert found


def test_a_role_node_without_a_failed_edge_is_a_warning():
    found = run(table(failed=False), Live(rounds={"worker": 3}))
    warned = [p for p in found if p.level == "warning" and p.path == "workflows.task.nodes.worker" and p.key == "edges"]
    assert len(warned) == 1 and "failed" in warned[0].message


def test_a_role_node_with_a_failed_edge_has_no_warning():
    assert [p for p in run(table(), Live(rounds={"worker": 3})) if p.level == "warning"] == []


def test_the_answering_node_under_the_owner_needs_no_failed_edge():
    found = run(table(answering_failed=False), Live("owner", {"worker": 3}))
    assert [p for p in found if p.level == "warning"] == []


def test_the_answering_node_under_a_role_without_a_failed_edge_is_a_warning():
    found = run(table(answering_failed=False), Live("orchestrator", {"worker": 3, "orchestrator": 5}))
    assert [p.path for p in found if p.level == "warning"] == ["workflows.task.nodes.orchestrator"]


def test_failed_guard_that_cannot_match_warns():
    for guard in ("!(result == 'failed')", "result == 'failed' && false"):
        t = table()
        t['edges']['worker: failed']['when'] = guard
        assert any(p.level == 'warning' and p.path.endswith('.worker') for p in run(t, Live(rounds={'worker': 3})))


def test_failed_guard_with_another_possible_condition_does_not_warn():
    t = table()
    t['edges']['worker: failed']['when'] = "result == 'failed' && result != 'done'"
    assert not any(p.level == 'warning' and p.path.endswith('.worker') for p in run(t, Live(rounds={'worker': 3})))


def test_equivalent_failed_guards_do_not_warn():
    for guard in ("'failed' == result", "result != 'done'"):
        t = table()
        t['edges']['worker: failed']['when'] = guard
        assert not any(p.level == 'warning' and p.path.endswith('.worker') for p in run(t, Live(rounds={'worker': 3})))


def test_guard_excluding_failed_warns():
    t = table()
    t['edges']['worker: failed']['when'] = "result != 'failed'"
    assert any(p.level == 'warning' and p.path.endswith('.worker') for p in run(t, Live(rounds={'worker': 3})))


def test_malformed_result_lists_report_errors_without_crashing():
    for role in ('worker', 'orchestrator'):
        t = table()
        t['edges'][f'{role}: failed']['when'] = "result in [['failed']]"
        assert any(p.path.endswith(f'{role}: failed') for p in errors(run(t, Live('orchestrator', {'worker': 3, 'orchestrator': 5}))))


@pytest.mark.parametrize("edge, guard", [("worker: ask", "result == 'ask_owner' && role_answers('worker')"),
                                         ("limit: answering", "role_answers('worker limit')")])
def test_a_route_to_the_answering_role_that_reads_no_visits_is_refused(edge, guard):
    scheme = table()
    scheme["edges"][edge]["when"] = guard
    found = [p for p in errors(run(scheme, Live(rounds={"worker": 3}))) if "visits" in p.message]
    assert [p.path for p in found] == [f"workflows.task.edges.{edge}"]
