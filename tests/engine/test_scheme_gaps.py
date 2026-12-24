"""Every result of a step of a shipped workflow has a written edge: none is left to the hidden edge to the owner (#1424)."""
import pytest

from vataga import shipped
from vataga.engine import interpret, scheme_check, settings
from vataga.engine.decisions import Ask, End, Step
from tests.engine import schemes
from tests.engine.cases import e, facts

LOADED = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
LIVE = settings.SettingsLive(LOADED, None)
NEVER_GIVEN = {"no question asked"}      # no code gives it


def left_to_the_hidden_edge(scheme):
    """`(node, result)` of every result a node with the hidden edge (`<node>: else`) has that neither passes it nor is named by a guard."""
    found = []
    for edge in scheme.edges:
        if edge.id != f"{edge.from_}: else" or edge.to != scheme_check.OWNER:
            continue
        node = scheme.nodes[edge.from_]
        guards = [scheme_check._parsed(e.when) for e in scheme.edges if e.from_ == node.id and e.when and e.when != "passed()"]
        passes = set(node.passes or ()) or set(LIVE.passes(scheme_check.role_of(node, LIVE)))
        skipped = passes | NEVER_GIVEN | ({"failed"} if node.id == "setup" else set())      # `setup: failed` outside its interrupt is never given
        found += [(node.id, result) for result in scheme_check._domain(scheme, LIVE, node)
                  if result not in skipped and not any(scheme_check._covers(guard, result) for guard in guards)]
    return found


@pytest.mark.parametrize("workflow", sorted(LOADED.names("workflows")))
def test_every_result_of_a_shipped_workflow_has_a_written_edge(workflow):
    assert left_to_the_hidden_edge(LOADED.scheme(None, workflow)) == []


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
