"""The action `comment` (`run.run_comment`): one comment on the task of the reference, `args.text` and the reasons `args.why_from` names."""
import contextlib
from dataclasses import replace
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import guard, run, scheme_check, settings
from vataga.engine.scheme import parse
from vataga.engine.scheme_flow import SchemeFlow
from vataga.engine.works_on import WORKS_ON
from vataga.engine.writes import gate, verify
from vataga.intake.domain.budget import RateLimited
from tests.engine.test_run import TASK, Tracker, build, journal

REASONS = ("the task has no plan", "the task has no size label, or more than one")
ARGS = {"text": "This task is not started yet:", "why_from": "filing_problems"}
WRITTEN = "This task is not started yet:\n\n- the task has no plan\n- the task has no size label, or more than one"


class Commented(Tracker):
    def __init__(self, world):
        super().__init__(world)
        self.comments = []

    def comment(self, number, text):
        self.comments.append((number, text))
        return len(self.comments)

    def find_comment(self, number, marker):
        return next((at for at, (one, text) in enumerate(self.comments, 1) if one == number and marker in text), None)


def scheme(args):
    return parse("task", {"start": "tell", "nodes": {"tell": {"kind": "action", "do": "comment", "args": args, "passes": ["ok"], "next": "done"},
                                                    "done": {"kind": "end", "reason": "done"}}})


def context(args=ARGS, problems=REASONS, works="task"):
    written = []
    tracker = SimpleNamespace(comment=lambda number, text: written.append((number, text)) or 1)
    facts = SimpleNamespace(filing_problems=problems, task=SimpleNamespace(number=7))
    entries = []
    ctx = SimpleNamespace(args=args, facts=facts, tracker=tracker, works=WORKS_ON[works], entries=entries,
                          journal=SimpleNamespace(append=entries.append))
    return ctx, written


def test_the_comment_is_the_text_and_then_each_reason():
    ctx, written = context()
    done = run.run_comment(ctx, "tell")
    assert (done.result, done.data) == ("ok", {"comment": 1})
    assert written == [(7, WRITTEN)]


@pytest.mark.parametrize("args, problems, text", [
    ({"text": "Look."}, REASONS, "Look."),
    ({"why_from": "filing_problems"}, REASONS[:1], "- the task has no plan"),
    (ARGS, (), "This task is not started yet:"),
], ids=["no why_from", "no text", "no reasons"])
def test_a_part_that_is_not_there_is_left_out(args, problems, text):
    ctx, written = context(args, problems)
    assert run.run_comment(ctx, "tell").result == "ok"
    assert written == [(7, text)]


@pytest.mark.parametrize("args, problems, works", [({}, REASONS, "task"), (ARGS, REASONS, "pr")], ids=["no args", "no task"])
def test_a_node_with_nothing_to_write_or_no_task_is_refused(args, problems, works):
    ctx, written = context(args, problems, works)
    assert isinstance(run.run_comment(ctx, "tell"), run.Aborted)
    assert written == []


def test_no_reasons_and_no_text_write_nothing_and_the_step_passes():      # the reasons may be gone when a recovered step runs again
    ctx, written = context({"why_from": "filing_problems"}, ())
    done = run.run_comment(ctx, "tell")
    assert (done.result, done.data, written) == ("ok", {"skipped": True}, [])


@pytest.mark.parametrize("why_from", ["nothing", "title", "filing_kept", 3, ["filing_problems"]])
def test_a_why_from_that_names_no_list_of_strings_is_refused_with_the_settings(why_from):
    found = scheme_check.check_semantic(scheme({"text": "Look.", "why_from": why_from}), live(), None)
    assert any(problem.key == "args.why_from" and "is no fact of a list of texts" in problem.message for problem in found), found


def test_a_why_from_that_names_a_list_of_strings_is_taken_and_its_fact_is_read():
    taken = scheme({"why_from": "filing_problems"})
    assert not [p for p in scheme_check.check_semantic(taken, live(), None) if p.key == "args.why_from"]
    assert SchemeFlow(taken, None, False).reads("filing_problems")      # no condition names it: the action alone has it read


def live():
    loaded = settings.load(None, machine_text="", shipped=shipped.DIR)
    return settings.SettingsLive(loaded, None)


def engine_of(tmp_path, args={"text": "Look."}):
    world, _agent, engine = build(tmp_path, {}, workflow=SchemeFlow(scheme(args), None, False))
    engine.tracker = tracker = Commented(world)
    return engine, tracker


def killed(*args):
    raise KeyboardInterrupt


@pytest.mark.parametrize("dies_in", ["record", "settle"], ids=["before the step is recorded", "before the write is settled"])
def test_a_recovered_step_writes_no_second_comment(tmp_path, monkeypatch, dies_in):
    engine, tracker = engine_of(tmp_path)
    writer = gate.LocalWriter(engine.state)
    gate.protect(engine, writer)
    with monkeypatch.context() as patched:      # the engine dies with the comment written
        patched.setattr(*((run, "record") if dies_in == "record" else (writer, "settle")), killed)
        with pytest.raises(KeyboardInterrupt):
            run.step(engine, TASK)
    assert len(tracker.comments) == 1 and not [e for e in journal(tmp_path).read() if "step" in e]
    run.step(engine, TASK)      # an unsettled write holds the step: nothing is sent
    assert len(tracker.comments) == 1
    verify.recheck(engine, engine.state, engine.repository)      # as the daemon does: the comment is found by its marker
    run.step(engine, TASK)
    assert len(tracker.comments) == 1
    assert [(e["step"], e["result"]) for e in journal(tmp_path).read() if "step" in e][:1] == [("tell", "ok")]


@pytest.mark.parametrize("changed", [REASONS[1:], ()], ids=["other reasons", "no reasons left"])
@pytest.mark.parametrize("dies_in", ["record", "settle"], ids=["before the step is recorded", "before the write is settled"])
def test_a_step_recovered_after_the_reasons_changed_is_finished(tmp_path, monkeypatch, dies_in, changed):
    problems = [REASONS]
    monkeypatch.setitem(run.FACTS, "filing_problems", replace(run.FACTS["filing_problems"], read=lambda facts: problems[0]))
    engine, tracker = engine_of(tmp_path, {"why_from": "filing_problems"})
    writer = gate.LocalWriter(engine.state)
    gate.protect(engine, writer)
    with monkeypatch.context() as patched:      # the engine dies with the comment written
        patched.setattr(*((run, "record") if dies_in == "record" else (writer, "settle")), killed)
        with pytest.raises(KeyboardInterrupt):
            run.step(engine, TASK)
    problems[0] = changed
    verify.recheck(engine, engine.state, engine.repository)
    run.step(engine, TASK)
    assert len(tracker.comments) == 1
    assert [(e["step"], e["result"]) for e in journal(tmp_path).read() if "step" in e][:1] == [("tell", "ok")]


def test_a_text_that_was_never_written_is_made_anew(tmp_path, monkeypatch):
    problems = [REASONS]
    monkeypatch.setitem(run.FACTS, "filing_problems", replace(run.FACTS["filing_problems"], read=lambda facts: problems[0]))
    engine, tracker = engine_of(tmp_path, {"why_from": "filing_problems"})
    send = tracker.comment

    def refused(number, text):
        raise RateLimited("github", 0)      # refused before anything was sent

    tracker.comment = refused
    gate.protect(engine, gate.LocalWriter(engine.state))
    with contextlib.suppress(RateLimited):
        run.step(engine, TASK)
    tracker.comment, problems[0] = send, REASONS[1:]
    run.step(engine, TASK)
    assert [text.split("\n\n<!--")[0] for _, text in tracker.comments] == [f"- {REASONS[1]}"]


def test_a_comment_with_a_forbidden_word_is_not_written_and_the_owner_is_asked(tmp_path):
    engine, tracker = engine_of(tmp_path)
    guard.protect(engine, terms=lambda: ["Look"])
    run.step(engine, TASK)
    assert tracker.comments == []
    assert [e["asked"] for e in journal(tmp_path).read() if "asked" in e] == [f"tell: {guard.ASK}"]
