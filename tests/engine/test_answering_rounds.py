"""The rounds of the answering role bound the runs of one question that gave no valid answer, not the answers of a round (interpret.py)."""
from vataga.engine import journal_facts  # noqa: F401  (registers the facts)
from vataga.engine.decisions import Ask, Step
from vataga.engine.interpret import decide
from vataga.engine.ports import Facts, Task
from vataga.engine.scheme import parse


class Live:
    ROUNDS = {"worker": 3, "orchestrator": 2}
    ANSWERS = {"orchestrator": ("answer",), "worker": (), "orchestrator": ("answer",)}

    def passes(self, role):
        return frozenset({"worker": ["done"]}.get(role, ()))

    def rounds(self, role):
        return self.ROUNDS.get(role)

    def answers(self, role):
        return self.ANSWERS.get(role, ())

    def setting(self, key):
        return {"questions.answered_by": "orchestrator"}.get(key)

    def setting_known(self, key):
        return False


def scheme():
    return parse("task", {
        "start": "worker",
        "nodes": {
            "worker": {"kind": "role", "role": "worker", "next": "done"},
            "orchestrator": {"kind": "role", "role": "{setting:questions.answered_by}"},
            "done": {"kind": "end", "reason": "done"},
        },
        "edges": {
            "ask": {"from": "worker", "to": "orchestrator", "when": "result == 'ask_owner'", "order": 0},
            "answer": {"from": "orchestrator", "to": "worker", "when": "result == 'answer' && came_from('orchestrator', 'worker')", "order": 1},
            "again": {"from": "orchestrator", "to": "orchestrator", "when": "result in ['failed', 'changed', 'invalid answer']", "order": 1},
            "owner": {"from": "orchestrator", "to": "@owner"},
        },
    })


def decision(entries):
    facts = Facts(task=Task(1, "a task", "open", None), head="h1", base="master", pr=None, checks="none", closed=False)
    return decide(scheme(), facts, entries, Live())


def e(step, result, **more):
    return {"step": step, "result": result, **more}


def test_six_questions_in_one_round_are_each_answered_to_the_worker():
    journal = []
    for _ in range(6):
        journal += [e("worker", "ask_owner"), e("orchestrator", "answer", answers="worker")]
        assert decision(journal) == [Step("worker")]


def test_runs_of_one_question_without_an_answer_reach_the_limit_then_the_owner_is_asked():
    journal = [e("worker", "ask_owner"), e("orchestrator", "answer", answers="worker"), e("worker", "ask_owner"),
               e("orchestrator", "failed", answers="worker")]
    assert decision(journal) == [Step("orchestrator", answers="worker")]
    journal.append(e("orchestrator", "failed", answers="worker"))
    assert isinstance(decision(journal)[0], Ask)


def test_a_new_question_after_a_spent_limit_starts_with_a_fresh_count():
    journal = [e("worker", "ask_owner"), e("orchestrator", "failed", answers="worker"), e("orchestrator", "failed", answers="worker"),
               e("worker", "ask_owner")]
    assert decision(journal) == [Step("orchestrator", answers="worker")]


def test_an_ask_asked_again_after_the_walk_went_back_past_it_starts_with_a_fresh_count():
    two_rounds = parse("task", {
        "start": "worker",
        "nodes": {
            "worker": {"kind": "role", "role": "worker", "next": "round limit"},
            "round limit": {"kind": "ask", "options": ["one more round", "stop"]},
            "orchestrator": {"kind": "role", "role": "{setting:questions.answered_by}"},
            "done": {"kind": "end", "reason": "done"},
        },
        "edges": {
            "ask": {"from": "round limit", "to": "orchestrator", "when": "role_answers('round limit')", "order": 0},
            "more": {"from": "round limit", "to": "worker", "when": "result == 'one more round'", "return": True, "order": 1},
            "owner": {"from": "orchestrator", "to": "@owner"},
        },
    })
    journal = [e("worker", "done"), e("orchestrator", "failed", answers="round limit"), e("orchestrator", "failed", answers="round limit"),
               e("round limit", "one more round", source="owner"), e("worker", "done")]
    facts = Facts(task=Task(1, "a task", "open", None), head="h1", base="master", pr=None, checks="none", closed=False)
    assert decide(two_rounds, facts, journal, Live()) == [Step("orchestrator", answers="round limit")]
