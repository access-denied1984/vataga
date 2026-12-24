"""Every result of a step of a shipped workflow has a written edge, and a scheme with a gap is refused (#1424)."""
import pytest

from vataga import shipped
from vataga.engine import interpret, scheme_check, settings
from vataga.engine.decisions import Ask, End, Step
from vataga.engine.scheme import parse
from tests.engine import schemes
from tests.engine.cases import e, facts

LOADED = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
LIVE = settings.SettingsLive(LOADED, None)
class Roles:
    """The live settings of a small scheme: one role `worker` whose verdicts are `done` and `ask_owner`, of which `done` passes."""

    def __init__(self, rounds=None):
        self.bound = rounds

    def passes(self, role):
        return frozenset({"done"})

    def rounds(self, role):
        return self.bound

    def verdicts(self, role):
        return ("done", "ask_owner")

    def writes_code(self, role):
        return False

    def setting(self, key):
        return None

    def setting_known(self, key):
        return True


def problems(edges, live=None, node=None, **top):
    """The errors the check finds in a scheme of one role node `work` with `edges` as `(to, when)` after its `next`."""
    nodes = {"work": {"kind": "role", "role": "worker", "next": "done", **(node or {})}, "done": {"kind": "end"}}
    edges = {f"e{n}": {"from": "work", "to": to, **({"when": when} if when else {})} for n, (to, when) in enumerate(edges)}
    scheme = parse("task", {"start": "work", "nodes": nodes, "edges": edges, **top})
    return [p for p in scheme_check.check(scheme, live or Roles()) if p.level == "error" and p.key != "interrupts"]      # test_scheme_check.py


def untaken(found):
    return sorted(p.message for p in found if p.message.startswith("no edge takes"))


def gap(*results, node="work"):
    return sorted(f"no edge takes the result '{result}' of {node}" for result in results)


REST = "result in ['ask_owner', 'failed', 'changed']"


def test_next_adds_no_edge_to_the_owner():
    scheme = parse("task", {"start": "work", "nodes": {"work": {"kind": "role", "role": "worker", "next": "done"}, "done": {"kind": "end"}}})
    assert [(e.to, e.when) for e in scheme.edges] == [("done", "passed()")]


def test_each_result_no_edge_takes_is_named():
    assert untaken(problems([])) == gap("ask_owner", "failed", "changed")


@pytest.mark.parametrize("edges", [[("@owner", REST)], [("@owner", "")], [("@owner", "!passed()")]])
def test_a_written_edge_or_a_default_takes_the_rest(edges):
    assert problems(edges) == []


def test_an_edge_that_holds_only_sometimes_leaves_its_result_untaken():
    found = problems([("done", f"{REST} && visits('work') < 2")])
    assert untaken(found) == gap("ask_owner", "failed", "changed")


def test_guards_need_no_default_once_they_take_every_result():
    assert problems([("done", "result == 'failed'"), ("@owner", "result != 'failed' && !passed()")]) == []


def test_a_node_without_a_result_still_needs_a_default():
    nodes = {"hold": {"kind": "xor"}, "done": {"kind": "end"}}
    scheme = parse("task", {"start": "hold", "nodes": nodes, "edges": {"e": {"from": "hold", "to": "done", "when": "false"}}})
    assert [p.key for p in scheme_check.check(scheme, Roles())] == ["edges"]


def test_a_limit_without_on_limit_is_refused():
    for found in (problems([("@owner", "")], node={"max_visits": 2}), problems([("@owner", "")], live=Roles(rounds=3))):
        assert [(p.path, p.key) for p in found] == [("workflows.task.nodes.work", "on_limit")]


def test_a_setup_that_only_an_interrupt_enters_needs_no_edge_for_failed():
    nodes = {"setup": {"kind": "action", "do": "setup", "passes": ["ok"], "next": "done"}, "done": {"kind": "end"}}
    interrupt = {"setup": {"phase": "first", "when": "false", "to": "setup"}}
    scheme = parse("task", {"start": "done", "nodes": nodes, "interrupts": interrupt})
    assert untaken(scheme_check.check(scheme, Roles())) == []
    inline = parse("task", {"start": "setup", "nodes": nodes})
    assert untaken(scheme_check.check(inline, Roles())) == gap("failed", node="setup")


def test_an_ask_names_the_option_no_edge_takes():
    nodes = {"q": {"kind": "ask", "options": ["retry", "stop"]}, "done": {"kind": "end"}}
    scheme = parse("task", {"start": "q", "nodes": nodes, "edges": {"e": {"from": "q", "to": "done", "when": "result == 'stop'"}}})
    assert untaken(scheme_check.check(scheme, Roles())) == gap("retry", node="q")


def decide(scheme, journal, **known):
    return interpret.decide(scheme, facts(**known), journal, LIVE)[0]


@pytest.mark.parametrize("answer, expected", [("stop", End), ("retry", Step)])
def test_a_stop_at_a_new_ask_ends_the_round_before_the_setup_takes_the_token(answer, expected):
    task = schemes.cut(LOADED.scheme(None, "task"), ("branch", "merge"), nodes=("merge: refused", "setup", "stop"), edges=("merge: refused",),
                       interrupts=("setup", "stop answered"))
    journal = [e("branch", "ok", "h1", "engine"), e("setup", "ok", "h1", "engine"), e("merge", "refused", "h1", "engine"),
               e("merge: refused", answer, "h1", "owner")]
    assert isinstance(decide(task, journal, no_setup=False), expected)


def test_the_retries_of_a_finding_are_bounded():
    finding = LOADED.scheme(None, "finding")
    cut = schemes.cut(finding, ("comment on task",), nodes=("comment on task", "comment on task: no task", "comment on task: round limit", "stopped"))
    turn = [e("comment on task", "no task", source="engine"), e("comment on task: no task", "retry", source="owner")]
    assert decide(cut, turn) == Step("comment on task")
    assert decide(cut, turn * 3).step == "comment on task: round limit"


@pytest.mark.parametrize("result, ask", [("failed", "stands up: failed"), ("no tool", "stands up: no tool"), ("no scenario", "qa: no scenario")])
def test_a_stand_brought_up_again_without_qa_asks_as_the_first_try_does(result, ask):
    task = LOADED.scheme(None, "task")
    cut = schemes.cut(task, ("stands up again",), nodes=("stands up again", ask))
    decision = decide(cut, [e("stands up again", result, "h1", "engine")])
    assert isinstance(decision, (Ask, Step))
    assert (decision.step if isinstance(decision, Ask) else decision.answers) == ask


def test_an_ask_option_named_no_question_asked_needs_an_edge():
    nodes = {"q": {"kind": "ask", "options": ["no question asked", "stop"]}, "done": {"kind": "end"}}
    scheme = parse("task", {"start": "q", "nodes": nodes, "edges": {"e": {"from": "q", "to": "done", "when": "result == 'stop'"}}})
    assert untaken(scheme_check.check(scheme, Roles())) == gap("no question asked", node="q")
