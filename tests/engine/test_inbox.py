"""`engine inbox`, `engine answer`, `engine chat`: the owner's side of an ask, read from the journal and the facts.

The outside is the fakes of test_run.py; the journal is a real one in a temporary folder.
"""
from tests.engine import held_leases
from vataga import shipped
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine.test_history import told
from vataga.engine import api_json, inbox, run, settings
from tests.engine.answering import answer as answer_of
from vataga.engine.decisions import Ask, End, Step, Wait
from vataga.engine.ports import read_facts
from vataga.dispatch.adapters import serve as core_serve

def shared_fakes():
    """The fakes of test_run.py, loaded by path: tests/engine is no package."""
    name = "engine_test_run_fakes"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_run.py"))
        sys.modules[name] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[name]


fakes = shared_fakes()
LOADED, NUMBER, TASK, REPOSITORY, SCRIPT = fakes.LOADED, fakes.NUMBER, fakes.TASK, fakes.REPOSITORY, fakes.SCRIPT
drive, engine_step, journal, label = fakes.drive, fakes.engine_step, fakes.journal, fakes.label
shipped_task = fakes.shipped_task


def build(tmp_path, script=None, **kw):
    """The fakes' engine over the shipped `task` scheme."""
    return fakes.build(tmp_path, script, **kw)

REF = f"{REPOSITORY}#{NUMBER}"
LIMIT_SCRIPT = {"worker": [("done", {"summary": "round %d" % i}) for i in range(4)],
                "reviewer": [("no_go", {"findings": ["still wrong"]})] * 3}


def at_round_limit(tmp_path):
    world, agent, engine = build(tmp_path, LIMIT_SCRIPT)
    for _ in range(40):
        if isinstance(engine_step(engine).decision, Ask):
            return world, agent, engine
    raise AssertionError("the workflow never asked")


def at_merge_question(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 19)
    assert engine_step(engine).decision == Wait("owner yes on merge")
    return world, agent, engine


def next_decision(tmp_path, engine):
    entries = journal(tmp_path).read()
    facts = read_facts(engine.tracker, engine.host, NUMBER, "feat/sp-7/calc-add-power", "main", engine.git)
    return shipped_task().decisions(facts, entries)[0]


def test_the_round_limit_is_an_entry_with_the_three_options_of_the_settings(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    item = inbox.find(engine, TASK)
    assert item.reference == f"{REPOSITORY}#{NUMBER}" and item.title == "calc: add power"
    assert item.step == "reviewer: round limit"
    assert item.options == ["one more round", "accept", "stop", "retry"]
    assert "still wrong" in item.output and item.output.startswith("reviewer: no_go")
    assert item.pr is None
    text = "\n".join(inbox.render([item]))
    assert "calc: add power" in text and "one more round, accept, stop" in text and item.reference in text


def test_an_entry_shows_the_pr_link(tmp_path):
    world, agent, engine = at_merge_question(tmp_path)
    item = inbox.find(engine, TASK)
    assert item.pr == "https://pr" and item.step == "owner yes on merge"
    assert item.options == ["yes", "no", "stop", "retry"]     # the routes of the settings, then the inbox actions


def test_one_more_round_sends_the_workflow_back_to_the_worker_at_once(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    assert isinstance(next_decision(tmp_path, engine), Ask)
    outcome = answer_of(engine, TASK, "one more round")
    assert label(outcome) == ("worker", "started")                  # one `step` ran right away
    entry = [e for e in journal(tmp_path).read() if e.get("source") == "owner"][0]
    assert (entry["step"], entry["result"], entry["source"]) == ("reviewer: round limit", "one more round", "owner")     # the ask node is the step
    assert next_decision(tmp_path, engine) == Step("worker")
    assert inbox.find(engine, TASK) is None                       # answered: no longer in the inbox


def test_an_unknown_option_is_an_error_that_lists_the_options(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    before = journal(tmp_path).read()
    with pytest.raises(inbox.AnswerError) as error:
        answer_of(engine, TASK, "give up")
    assert "one more round, accept, stop, retry" in str(error.value) and "give up" in str(error.value)
    assert journal(tmp_path).read() == before


def test_an_answer_with_nothing_asked_is_an_error(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    with pytest.raises(inbox.AnswerError) as error:
        answer_of(engine, TASK, "yes")
    assert "nothing" in str(error.value)


def test_yes_on_the_merge_question_merges_on_the_same_head(tmp_path):
    world, agent, engine = at_merge_question(tmp_path)
    outcome = answer_of(engine, TASK, "yes")
    assert label(outcome) == ("merge", "ok") and world.merged
    owner = [e for e in journal(tmp_path).read() if e.get("source") == "owner"][0]
    assert owner["step"] == "owner yes on merge" and owner["result"] == "yes" and owner["head"] == world.remote[world.branch]


def test_a_worker_that_failed_in_every_round_asks_the_owner_and_an_answer_is_the_steps_own_result(tmp_path):
    world, agent, engine = failed_worker(tmp_path)
    item = inbox.find(engine, TASK)
    assert item.step == "worker: round limit" and item.options == ["one more round", "stop", "retry"] and "failed" in item.output
    with pytest.raises(inbox.BadOption):                # the scheme's worker has no result `done` for the owner to give
        answer_of(engine, TASK, "done", "I fixed it by hand")
    outcome = answer_of(engine, TASK, "retry", "I fixed it by hand")
    entry = [e for e in journal(tmp_path).read() if e.get("source") == "owner"][0]
    assert (entry["step"], entry["result"], entry["data"]) == ("worker: round limit", "retry", {"text": "I fixed it by hand"})
    assert label(outcome) == ("worker", "started")


def test_no_with_a_text_goes_back_to_the_worker_who_is_told_the_text(tmp_path):
    world, agent, engine = at_merge_question(tmp_path)
    agent.script["worker"] = [("done", {})]
    outcome = answer_of(engine, TASK, "no", "rename the flag first")
    assert label(outcome) == ("worker", "started") and not world.merged
    assert "rename the flag first" in agent.started[-1]["prompt"]
    assert inbox.find(engine, TASK) is None


def test_stop_on_the_merge_question_ends_the_task_and_cleans_up(tmp_path):
    world, agent, engine = at_merge_question(tmp_path)
    outcome = answer_of(engine, TASK, "stop")
    assert outcome.decision == End("owner yes on merge: stop") and not world.merged and world.cleanups == 1


def failed_worker(tmp_path):
    """A worker that leaves no result in the three rounds it has: the owner is asked at its round limit."""
    world, agent, engine = build(tmp_path, {"worker": [("failed", {"reason": "x"}), ("failed", {"reason": "x"}), ("failed", {"reason": "x"}), ("done", {})], "reviewer": [("go", {})]})
    for _ in range(14):
        engine_step(engine)
    return world, agent, engine


def test_retry_runs_the_asked_step_again(tmp_path):
    world, agent, engine = failed_worker(tmp_path)
    assert inbox.find(engine, TASK).step == "worker: round limit"
    outcome = answer_of(engine, TASK, "retry")
    assert label(outcome) == ("worker", "started") and len(agent.started) == 4
    assert inbox.find(engine, TASK) is None


def test_retry_on_a_round_limit_runs_the_routed_step_again_with_fresh_rounds(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    agent.script["reviewer"].append(("go", {}))
    assert label(answer_of(engine, TASK, "retry"))[0] == "reviewer"     # the scheme runs the node that hit the limit again
    assert inbox.find(engine, TASK) is None


def test_stop_ends_any_ask_and_cleans_up(tmp_path):
    world, agent, engine = failed_worker(tmp_path)
    outcome = answer_of(engine, TASK, "stop")
    assert isinstance(outcome.decision, End) and world.cleanups == 1
    assert next_decision(tmp_path, engine) == outcome.decision


def test_the_actions_every_entry_gets_are_a_setting(tmp_path):
    world, agent, engine = failed_worker(tmp_path)
    assert LOADED.value("inbox.actions") == ["retry", "stop", "repin"]
    engine.loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    engine.loaded.values["inbox.actions"] = (["stop"], "machine")
    assert inbox.find(engine, TASK).options == ["one more round", "stop"]
    with pytest.raises(inbox.AnswerError):
        answer_of(engine, TASK, "retry")


def test_a_closed_since_the_question_is_not_in_the_inbox(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    world.closed = True
    assert inbox.find(engine, TASK) is None


def test_the_inbox_lists_the_asks_of_every_task_in_the_journal(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    run.Journal("other/repo", 3, tmp_path / "state").append({"step": "worker", "result": "done", "head": "x", "source": "role"})
    items = inbox.listing(tmp_path / "state", lambda repository: engine if repository == REPOSITORY else None)
    assert [i.reference for i in items] == [f"{REPOSITORY}#{NUMBER}"]


def test_chat_resumes_the_session_of_the_last_role_with_the_chosen_adapter(tmp_path):
    world, agent, engine = at_round_limit(tmp_path)
    workers = [m["handle"] for m in agent.started if m["role"] == "reviewer"]
    assert inbox.chat_argv(engine, TASK) == ["claude", "--resume", "s-" + workers[-1]]
    engine.loaded.values["agent.adapter"] = ("hermes", "machine")          # Hermes: under the profile of the provider
    assert inbox.chat_argv(engine, TASK) == ["hermes", "-p", "claude", "--resume", "s-" + workers[-1]]


def test_chat_without_an_agent_session_is_an_error(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    with pytest.raises(inbox.AnswerError):
        inbox.chat_argv(engine, TASK)


def test_the_commands_are_wired(tmp_path, monkeypatch, capsys):
    from vataga import cli
    world, agent, engine = at_round_limit(tmp_path)
    monkeypatch.setattr(run, "connect", lambda loaded, repository: engine)
    monkeypatch.setattr(cli.settings if hasattr(cli, "settings") else __import__("vataga.engine.settings", fromlist=["x"]),
                        "load", lambda repository, config=None, **kw: LOADED)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr("vataga.engine.journal.state_root", lambda: tmp_path / "state")
    assert cli.main(["engine", "inbox"]) == 0
    assert "one more round, accept, stop, retry" in capsys.readouterr().out
    assert cli.main(["engine", "answer", f"{REPOSITORY}#{NUMBER}", "give up"]) == 2
    assert "one more round, accept, stop, retry" in capsys.readouterr().err
    assert cli.main(["engine", "answer", f"{REPOSITORY}#{NUMBER}", "one more round"]) == 0
    assert capsys.readouterr().out.startswith("step worker")


def test_a_notice_of_journal_zero_is_listed_and_answered_seen_only(tmp_path):
    from vataga.engine import api_json
    from vataga.engine.journal import Journal
    Journal(REPOSITORY, "0", tmp_path / "state").append({"asked": "not updated", "options": {}, "reason": "dirty", "source": "daemon"})
    found = inbox.listing(tmp_path / "state", lambda repository: None)
    assert [(i.reference, i.id, i.title, i.options, i.output) for i in found] == [(f"{REPOSITORY}#0", "0", "daemon", ["seen"], "dirty")]
    (notice,) = api_json.items(tmp_path / "state", lambda repository: None)       # listed as a notice, answered `seen` only
    assert notice["kind"] == "notice" and notice["options"] == ["seen"]


def test_an_ask_is_open_until_a_step_or_a_start_follows_it():
    asked = {"asked": "owner yes on merge", "options": {}}
    assert inbox.open_ask([asked]) is asked and inbox.qid_of("a#1", [asked]) == "a#1@0"
    for later in ({"step": "owner yes on merge", "result": "yes"}, {"started": "worker"}):
        assert inbox.open_ask([asked, later]) is None and inbox.qid_of("a#1", [asked, later]) is None


# ---- structured questions and choices (C3)

OPTIONS = [{"id": "worker-runs", "label": "The worker runs the check itself", "recommended": True},
           {"id": "owner-runs", "label": "You run the check by hand", "detail": "It needs the production key."},
           {"id": "skip", "label": "The check is dropped from the card"}]
ASK = {"question": "Who runs the live check of the card?", "done": ["the code is written"], "not_done": ["the live check"], "options": OPTIONS}


def ask_data(**changes):
    return {**ASK, **changes}


def loaded_with(**values):
    found = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    for key, value in values.items():
        found.values[key.replace("__", ".")] = (value, "machine")
    return found


def unchecked_build(tmp_path, script):
    """The fakes' engine whose worker has no result check: what an ask the check would refuse looks like once it is in a journal."""
    world = fakes.World(tmp_path)
    loaded = settings.load(None, machine_file=fakes.no_skills_machine(), shipped=shipped.DIR)
    loaded.values["roles.worker.check"] = ("", "machine")
    engine = run.Engine(loaded, fakes.REPOSITORY, fakes.Tracker(world), fakes.Host(world), fakes.Git(world), fakes.Agent(world, script, 0),
                        state=tmp_path / "state", choose=fakes.PICK)
    return world, engine.agent, engine


def at_worker_question(tmp_path, data=None):
    """The worker asks `data` (the valid ASK when None); any other data is one the check would refuse, so the worker has no check."""
    script = {"worker": [("ask_owner", ASK if data is None else data), ("done", {})], "reviewer": [("go", {})]}
    world, agent, engine = build(tmp_path, script) if data is None else unchecked_build(tmp_path, script)
    for _ in range(8):
        if isinstance(engine_step(engine).decision, Ask):
            break
    return world, agent, engine


def test_question_over_bounds():
    found = loaded_with()
    assert inbox.question_of(found, ask_data(options=[{"id": "a", "label": "x" * 65}])) is None
    assert inbox.question_of(found, ask_data(options=[{"id": "a", "label": "x" * 64}])) is not None
    assert inbox.question_of(found, ask_data(question="q" * 1001)) is None
    assert inbox.question_of(found, ask_data(question="q" * 1000)) is not None
    assert inbox.question_of(found, ask_data(options=[{"id": "a", "label": "x", "detail": "d" * 301}])) is None
    assert inbox.question_of(found, ask_data(options=[{"id": "a", "label": "x", "detail": "d" * 300}])) is not None
    assert inbox.question_of(found, ask_data(done=["d" * 301])) is None
    assert inbox.question_of(found, ask_data(not_done=["d" * 301])) is None
    assert inbox.question_of(found, ask_data(done=["d" * 300], not_done=["d" * 300])) is not None
    assert inbox.question_of(loaded_with(inbox__line_max=400), ask_data(done=["d" * 301])) is not None


def test_question_of_valid():
    found = inbox.question_of(loaded_with(), ASK)
    assert found.text == ASK["question"] and found.done == ("the code is written",) and found.not_done == ("the live check",)
    assert [o.id for o in found.options] == ["worker-runs", "owner-runs", "skip"]
    assert [o.recommended for o in found.options] == [True, False, False]
    assert found.options[1].detail == "It needs the production key." and found.options[0].detail == ""


def test_question_of_refuses():
    found = loaded_with()
    one = lambda **kw: {"id": "a", "label": "A", **kw}
    for options in ([one(), one(label="B")],                                  # duplicate ids
                    [one(recommended=True), {**one(recommended=True), "id": "b"}],      # two recommended
                    [],                                                                  # none
                    [{**one(), "id": f"o{i}"} for i in range(7)],                      # seven
                    [one(id="Stop!")], [one(label=5)]):
        assert inbox.question_of(found, ask_data(options=options)) is None, options
    assert inbox.question_of(found, None) is None and inbox.question_of(found, {"question": "x"}) is None
    assert inbox.question_of(found, ask_data(question=3)) is None


def test_question_limits_are_settings():
    seven = [{"id": f"o{i}", "label": "L"} for i in range(7)]
    assert inbox.question_of(loaded_with(), ask_data(options=seven)) is None
    assert len(inbox.question_of(loaded_with(inbox__options_max=8), ask_data(options=seven)).options) == 7


def test_asked_question_found(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    entries = journal(tmp_path).read()
    found = inbox.asked_question(engine.loaded, entries, inbox.open_ask(entries))
    assert found.text == ASK["question"] and len(found.options) == 3
    item = inbox.find(engine, TASK)
    assert item.question == found and item.recommended == "worker-runs"


def test_asked_question_stale(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    entries = journal(tmp_path).read()
    asked = inbox.open_ask(entries)
    later = entries + [{"step": "worker", "result": "done", "head": None, "source": "role"}]
    assert inbox.asked_question(engine.loaded, later, asked) is None


def test_an_invalid_question_shows_as_today(tmp_path):
    world, agent, engine = at_worker_question(tmp_path, {"question": "free text only"})
    item = inbox.find(engine, TASK)
    assert item.question is None and item.recommended is None and item.options == ["retry", "stop"]


def test_choice_is_retry_with_data(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    inbox.record_choice(engine, inbox.qid_of(REF, journal(tmp_path).read()), "worker-runs", None)
    entries = journal(tmp_path).read()
    assert next_decision(tmp_path, engine) == Step("worker")
    assert entries[-1] == {**entries[-1], "step": "worker", "result": "retry", "action": "retry", "source": "owner",
                           "data": {"option": "worker-runs", "label": "The worker runs the check itself"}}
    history = told(entries, "worker")
    assert '"option": "worker-runs"' in history and "The worker runs the check itself" in history
    assert inbox.find(engine, TASK) is None


def test_an_option_named_like_an_action_is_no_option_of_the_role(tmp_path):
    stop = ask_data(options=[{"id": "stop", "label": "Nobody does it"}, {"id": "go", "label": "Carry on"}])
    world, agent, engine = at_worker_question(tmp_path, stop)
    item = inbox.find(engine, TASK)
    assert item.question is None and '"stop" is an option of the engine' in item.reason


def test_own_answer_text_only(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    inbox.record_choice(engine, inbox.qid_of(REF, journal(tmp_path).read()), None, "Use the staging key")
    last = journal(tmp_path).read()[-1]
    assert last["data"] == {"text": "Use the staging key"} and last["action"] == "retry"
    assert next_decision(tmp_path, engine) == Step("worker")


def test_choice_with_text_keeps_both(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    inbox.record_choice(engine, inbox.qid_of(REF, journal(tmp_path).read()), "skip", "but note it")
    assert journal(tmp_path).read()[-1]["data"] == {"option": "skip", "label": "The check is dropped from the card", "text": "but note it"}


def test_bad_choice_refused(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    before = journal(tmp_path).read()
    with pytest.raises(inbox.BadOption) as error:
        inbox.record_choice(engine, inbox.qid_of(REF, before), "nope", None)
    assert error.value.options == ["worker-runs", "owner-runs", "skip"]
    with pytest.raises(inbox.AnswerError):
        inbox.record_choice(engine, inbox.qid_of(REF, before), None, "")
    assert journal(tmp_path).read() == before


def test_choice_for_a_question_that_holds_none_is_refused(tmp_path):
    world, agent, engine = at_worker_question(tmp_path, {"question": "free text only"})
    before = journal(tmp_path).read()
    with pytest.raises(inbox.AnswerError):
        inbox.record_choice(engine, inbox.qid_of(REF, before), "worker-runs", None)
    assert journal(tmp_path).read() == before


def test_choice_for_replaced_question_refused(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    old = inbox.qid_of(REF, journal(tmp_path).read())
    inbox.record_choice(engine, old, "worker-runs", None)
    journal(tmp_path).append({"step": "worker", "result": "ask_owner", "head": None, "source": "role", "data": ASK})
    journal(tmp_path).append({"asked": "worker", "options": {}, "head": None, "commit": "c0", "source": "engine"})
    before = journal(tmp_path).read()
    assert inbox.qid_of(REF, before) != old
    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.record_choice(engine, old, "worker-runs", None)
    assert journal(tmp_path).read() == before


def test_choice_after_new_head_refused(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    qid = inbox.qid_of(REF, journal(tmp_path).read())
    world.local = "c-other"
    before = journal(tmp_path).read()
    with pytest.raises(inbox.AnswerError, match="stale: head changed"):
        inbox.record_choice(engine, qid, "worker-runs", None)
    assert journal(tmp_path).read() == before


# ---- choices everywhere an answer starts (C4)

def notice_state(tmp_path):
    from vataga.engine.journal import Journal
    state = tmp_path / "state"
    Journal(REPOSITORY, "0", state).append({"asked": "daemon: cannot update", "options": {}, "reason": "dirty", "source": "daemon"})
    return state


def test_notice_item(tmp_path):
    from vataga.engine import api_json
    (found,) = api_json.items(notice_state(tmp_path), lambda repository: None)
    assert (found["kind"], found["qid"], found["step"]) == ("notice", f"{REPOSITORY}#0@0", "daemon: cannot update")
    assert found["choices"] == [{"key": "e:seen", "label": "seen", "recommended": False}] and found["question"] is None


def test_notice_seen_closes(tmp_path):
    from vataga.engine import api_json
    from vataga.engine.journal import Journal
    state = notice_state(tmp_path)
    engine = SimpleNamespace(repository=REPOSITORY, state=state, loaded=LOADED)
    inbox.answer_qid(engine, f"{REPOSITORY}#0@0", "seen")
    assert Journal(REPOSITORY, "0", state).read()[-1] | {"at": 0} == {"step": "daemon: cannot update", "result": "seen", "source": "owner", "at": 0}
    assert api_json.items(state, lambda repository: None) == []
    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.answer_qid(engine, f"{REPOSITORY}#0@0", "seen")
    Journal(REPOSITORY, "0", state).append({"asked": "again", "options": {}, "source": "daemon"})
    with pytest.raises(inbox.BadOption):
        inbox.answer_qid(engine, f"{REPOSITORY}#0@2", "yes")


def test_parse_qid_notice():
    from vataga.engine import refs
    assert inbox.parse_qid("a/b#0@3") == ("a/b", "0", 3)
    assert inbox.parse_qid("a/b#T5@12") == ("a/b", "T5", 12)
    with pytest.raises(ValueError):
        refs.parse(LOADED, "a/b#0")
    for bad in ("a/b#0", "a/b@3", "#0@3", "a/b#0@x"):
        with pytest.raises(ValueError):
            inbox.parse_qid(bad)


def test_the_kind_of_an_item(tmp_path):
    world, agent, engine = at_merge_question(tmp_path)
    assert inbox.find(engine, TASK).kind == "merge"
    world, agent, engine = at_round_limit(tmp_path / "limit")
    assert inbox.find(engine, TASK).kind == "question"


def test_tap_engine_choice(tmp_path):
    from vataga.engine import daemon
    world, agent, engine = at_round_limit(tmp_path)
    fake = SimpleNamespace(engine=lambda repository: engine)
    assert daemon.Daemon.answer_tap(fake, inbox.qid_of(REF, journal(tmp_path).read()), "e:one more round", 42) == "ok"
    assert [e["result"] for e in journal(tmp_path).read() if e.get("source") == "owner"] == ["one more round"]


# The shapes a role's ask comes in: the stored ones of tests/fixtures/ask_shapes, and the other ways a role writes the same.
STORED = sorted((Path(__file__).parents[1] / "fixtures" / "ask_shapes").glob("*.json"))
PLAIN = [{"id": "worker-runs", "label": "The worker runs it"}, {"id": "owner-runs", "label": "You run it"}]
ASKED = {"question": "Who runs it?", "options": PLAIN}
SHAPES = {
    "json text in summary": {"summary": json.dumps(ASKED)},
    "fenced json after prose": {"summary": f"I need a decision.\n```json\n{json.dumps(ASKED)}\n```"},
    "whole result under data": {"verdict": "ask_owner", "data": ASKED},
    "question holds the ask": {"question": ASKED},
    "options beside the question": {"question": "Who runs it?", "data": {"options": PLAIN}},
    "other key names": {"text": "Who runs it?", "choices": [{"key": "worker-runs", "title": "The worker runs it"}, {"value": "owner-runs", "name": "You run it"}]},
    "options as a table": {"question": "Who runs it?", "options": {"worker-runs": "The worker runs it", "owner-runs": {"label": "You run it"}}},
    "options as texts": {"question": "Who runs it?", "options": ["The worker runs it", "You run it"]},
    "done as one text": {**ASKED, "done": "the code is written"},
    "braces in the prose before it": {"summary": f"The {{qa}} part is missing. {json.dumps(ASKED)}"},
}


def test_every_stored_ask_shape_reads_as_question():
    loaded = loaded_with()
    assert len(STORED) == 3
    for path in STORED:
        data = json.loads(path.read_text())
        found = inbox.question_of(loaded, data)
        assert found is not None and [o.id for o in found.options] == [o["id"] for o in data["options"]], path.name
    for name, data in SHAPES.items():
        found = inbox.question_of(loaded, data)
        assert found is not None and found.text == "Who runs it?", name
        assert [o.label for o in found.options] == ["The worker runs it", "You run it"], name
    assert inbox.question_of(loaded, SHAPES["done as one text"]).done == ("the code is written",)
    named = inbox.question_of(loaded, {**ASKED, "recommendation": "owner-runs"})
    assert [o.recommended for o in named.options] == [False, True]


@pytest.mark.parametrize("data, reason", [
    ({"summary": "Which of the two should I do?"}, "no `question`"),
    ({"question": "Which?"}, "no `options`"),
    ({"question": 3, "options": PLAIN}, "`question` is not a text"),
    ({"question": "q" * 1001, "options": PLAIN}, "inbox.question_max"),
    ({"question": "Which?", "options": [{"id": "a", "label": "x" * 65}]}, "inbox.label_max"),
    ({"question": "Which?", "options": [{"id": "Fix Here", "label": "Fix here"}]}, "inbox.option_id"),
])
def test_unreadable_ask_has_reason_and_actions(tmp_path, data, reason):
    world, agent, engine = at_worker_question(tmp_path, data)
    item = inbox.find(engine, TASK)
    assert item.question is None and reason in item.reason
    assert item.options == ["retry", "stop"]
    sent = api_json.item(item, "q")
    assert sent["question"] is None and sent["reason"] == item.reason
    assert {"e:retry", "e:stop"} <= {c["key"] for c in sent["choices"]}


def test_an_ask_of_the_settings_and_a_readable_one_have_no_reason(tmp_path):
    world, agent, engine = at_round_limit(tmp_path / "limit")
    assert inbox.find(engine, TASK).reason is None
    world, agent, engine = at_worker_question(tmp_path / "read")
    assert inbox.find(engine, TASK).reason is None and inbox.find(engine, TASK).custom == ()


CUSTOM = {"question": "Which?", "options": [{"id": "Fix Here", "label": "Fix it here", "recommended": True}, {"id": "later"}]}


def test_custom_option_sent_as_text_with_action(tmp_path):
    from vataga.engine import daemon
    world, agent, engine = at_worker_question(tmp_path, CUSTOM)
    sent = api_json.item(inbox.find(engine, TASK), "q")
    custom = [c for c in sent["choices"] if c["key"].startswith("c:")]
    assert [(c["label"], c["action"], c["text"], c["recommended"]) for c in custom] == [
        ("Fix it here", "retry", "Fix Here: Fix it here", True), ("later", "retry", "later", False)]
    fake = SimpleNamespace(engine=lambda repository: engine)
    qid = inbox.qid_of(REF, journal(tmp_path).read())
    assert daemon.Daemon.answer_tap(fake, qid, "c:0", 42) == "ok"
    last = journal(tmp_path).read()[-1]
    assert (last["step"], last["action"], last["data"]) == ("worker", "retry", {"text": "Fix Here: Fix it here"})


def test_the_action_of_a_custom_option_is_a_setting(tmp_path, monkeypatch):
    world, agent, engine = at_worker_question(tmp_path, CUSTOM)
    assert engine.loaded.value("inbox.custom_option_action") == "retry"
    monkeypatch.setitem(engine.loaded.values, "inbox.custom_option_action", ("stop", "machine"))
    assert [c.action for c in inbox.find(engine, TASK).custom] == ["stop", "stop"]
    monkeypatch.setitem(engine.loaded.values, "inbox.custom_option_action", ("no such", "machine"))
    assert inbox.find(engine, TASK).custom == ()       # no button for an action the question does not offer


def test_a_long_custom_label_is_cut_and_sent_whole(tmp_path):
    long = "word " * 30
    world, agent, engine = at_worker_question(tmp_path, {"question": "Which?", "options": [{"id": "a", "label": long}]})
    (found,) = inbox.find(engine, TASK).custom
    assert len(found.label) == 64 and found.label.endswith("…") and long.strip() in found.text


class Untouchable:
    """A host, tracker or git whose every method raises: a replica is listed from its journal and the stored facts only."""

    def __getattr__(self, name):
        raise AssertionError(f"the host was asked: {name}")


def to_replica(state, machine, name=str(NUMBER)):
    """The journal `name` of this machine as the replica of `machine` holds it."""
    from vataga.engine.fleet import replica
    from vataga.engine.journal import Journal
    path = Journal(REPOSITORY, name, replica.root_of(state, machine)).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(Journal(REPOSITORY, name, state).path.read_bytes())
    return path


def remote_question(tmp_path, *machines, data=None):
    """A worker's question held only by the replicas of `machines`; the engine's host raises on every call."""
    from vataga.engine.journal import Journal
    engine = at_worker_question(tmp_path, data)[2]
    paths = [to_replica(engine.state, machine) for machine in machines]
    Journal(REPOSITORY, str(NUMBER), engine.state).path.unlink()
    engine.host = engine.tracker = engine.git = Untouchable()
    return engine, paths


def listed(engine, read=None):
    return inbox.listing(engine.state, lambda repository: engine if repository == REPOSITORY else None, read)


def stored(closed=False):
    entry = SimpleNamespace(facts=SimpleNamespace(closed=closed, title="Remote work", mention=None), pr=None)
    return {REF: entry}.get


def index_of_ask(path):
    return [i for i, line in enumerate(path.read_text().splitlines()) if '"asked"' in line][-1]


def test_a_remote_question_is_listed_with_its_machine_and_qid(tmp_path):
    engine, (path,) = remote_question(tmp_path, "alpha")
    before = path.read_bytes()
    (item,) = listed(engine, stored())
    assert (item.reference, item.machine, item.title) == (REF, "alpha", "Remote work")
    assert item.qid == f"{REF}@{index_of_ask(path)}~alpha"
    assert item.question is not None and item.options
    assert path.read_bytes() == before


def test_a_remote_question_needs_no_host_without_stored_facts(tmp_path):
    engine, _ = remote_question(tmp_path, "alpha")
    (item,) = listed(engine)
    assert item.machine == "alpha" and item.title.endswith(f"({inbox.NOT_READ})")


def test_a_closed_remote_task_is_not_listed(tmp_path):
    engine, _ = remote_question(tmp_path, "alpha")
    assert listed(engine, stored(closed=True)) == []


def test_one_ref_and_index_on_two_machines_gives_two_qids_and_the_local_one_is_unchanged(tmp_path):
    from vataga.engine.fleet import store
    engine = at_worker_question(tmp_path)[2]
    (local,) = listed(engine)
    to_replica(engine.state, "alpha")
    assert listed(engine) == [local]        # no lease: the local journal is the selected one
    held_leases.hold(engine.state, REF, "alpha", (1, "alpha"))
    first, second = listed(engine, stored())
    assert first.qid == local.qid and first.machine == ""
    assert (second.qid, second.machine) == (f"{local.qid}~alpha", "alpha")


def test_a_lease_of_this_machine_selects_no_replica(tmp_path):
    from vataga.engine.fleet import store
    engine = at_worker_question(tmp_path)[2]
    to_replica(engine.state, "alpha")
    held_leases.hold(engine.state, REF, settings.machine_name(engine.loaded), (1, "hub"))
    assert [item.machine for item in listed(engine)] == [""]


def test_one_replica_of_a_reference_is_listed(tmp_path):
    from vataga.engine.fleet import store
    engine, _ = remote_question(tmp_path, "beta", "alpha")
    assert [item.machine for item in listed(engine)] == ["alpha"]       # equal times: the first by name
    held_leases.hold(engine.state, REF, "beta", (1, "beta"))
    assert [item.machine for item in listed(engine)] == ["beta"]


def test_every_replica_notice_of_journal_zero_is_listed(tmp_path):
    state = notice_state(tmp_path)
    (local,) = inbox.listing(state, lambda repository: None)
    to_replica(state, "alpha", "0")
    to_replica(state, "beta", "0")
    found = inbox.listing(state, lambda repository: None)
    assert found[0] == local
    assert [(i.machine, i.qid) for i in found] == [("", local.qid), ("alpha", f"{local.qid}~alpha"), ("beta", f"{local.qid}~beta")]


def test_a_remote_notice_of_a_task_is_listed_and_asks_nothing(tmp_path):
    from vataga.engine.fleet import replica
    from vataga.engine.journal import Journal
    engine = build(tmp_path)[2]
    Journal(REPOSITORY, str(NUMBER), replica.root_of(engine.state, "alpha")).append({"notice": "checkout busy"})
    engine.host = engine.tracker = engine.git = Untouchable()
    (item,) = listed(engine, stored())
    assert (item.machine, item.step, item.qid) == ("alpha", "checkout busy", "")
    assert inbox.render([item])[-1] == "  on alpha: it cannot be answered from here"


def test_split_machine():
    assert inbox.split_machine("a/b#T5@12") == ("", "a/b#T5@12")
    assert inbox.split_machine("a/b#T5@12~alpha") == ("alpha", "a/b#T5@12")
    for bad in ("a/b#1@2~", "a/b#1@2~Alpha", "a/b#1@2~a~b", "a/b#1@2~alpha\n"):
        with pytest.raises(ValueError):
            inbox.split_machine(bad)


def test_an_answer_to_a_remote_question_is_refused_and_nothing_is_written(tmp_path):
    from vataga.engine.journal import Journal
    engine = at_worker_question(tmp_path)[2]
    (local,) = listed(engine)
    remote = f"{local.qid}~alpha"
    before = Journal(REPOSITORY, str(NUMBER), engine.state).path.read_bytes()
    for answer in (lambda: inbox.answer_qid(engine, remote, "stop"), lambda: inbox.answer_qid(engine, remote, inbox.REPIN),
                   lambda: inbox.record_choice(engine, remote, None, "text"), lambda: inbox.record_custom(engine, remote, "c:0"),
                   lambda: inbox.answer_qid(engine, f"{REPOSITORY}#0@0~alpha", "seen")):
        with pytest.raises(inbox.AnswerError, match="the question is on alpha"):
            answer()
    assert Journal(REPOSITORY, str(NUMBER), engine.state).path.read_bytes() == before


def test_a_remote_question_stays_open_for_the_notifications(tmp_path):
    from vataga.engine import daemon
    engine, _ = remote_question(tmp_path, "alpha")
    (item,) = listed(engine)
    holder = SimpleNamespace(state=engine.state)
    assert daemon.Daemon.still_open(holder, item.qid)
    assert not daemon.Daemon.still_open(holder, item.qid.replace("~alpha", "~beta"))
    assert not daemon.Daemon.still_open(holder, item.qid.partition("~")[0])


def test_render_offers_no_local_answer_for_a_remote_question(tmp_path):
    engine = at_worker_question(tmp_path)[2]
    (local,) = listed(engine)
    remote = inbox.replace(local, machine="alpha", qid=f"{local.qid}~alpha")
    text = inbox.render([local, remote])
    assert text[:len(inbox.render([local]))] == inbox.render([local])
    assert text[-1] == f"  question: {remote.qid} (on alpha: it cannot be answered from here)"


def test_open_ask_of_finds_by_token_then_by_the_kind_of_an_ask_without_one():
    old = {"asked": "daemon: cannot update: x", "options": {}}
    new = {"asked": "a newer release started runs here", "token": "newer runs", "options": {}}
    entries = [old, new]
    assert inbox.open_ask_of(entries, "newer runs", "a newer") is new
    assert inbox.open_ask_of(entries, "update", "daemon: cannot update") is old
    assert inbox.open_ask_of(entries, "update") is None
    assert inbox.open_ask_of(entries, "idle", "the queue") is None
    # a step of one token closes that notice only
    closed = entries + [inbox.closing_step(new, "daemon", "taken over")]
    assert closed[-1]["token"] == "newer runs"
    assert inbox.open_ask_of(closed, "newer runs", "a newer") is None
    assert inbox.open_ask_of(closed, "update", "daemon: cannot update") is old
    assert "token" not in inbox.closing_step(old, "daemon", "updated")


def test_the_listing_shows_the_options_the_role_offered(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    text = inbox.render([inbox.find(engine, TASK)])
    assert "  options of the role: worker-runs (recommended), owner-runs, skip" in text
    assert "  options of the engine: retry, stop" in text


def test_the_listing_of_a_running_daemon_shows_the_options_the_role_offered(tmp_path, monkeypatch, capsys):
    from vataga import cli
    from vataga.engine import api, daemon
    world, agent, engine = at_worker_question(tmp_path)
    found = inbox.find(engine, TASK)
    sent = json.loads(json.dumps([api_json.item(found, found.qid)]))       # what /api/inbox carries over the wire
    monkeypatch.setattr(daemon, "Daemon", lambda config, log=None: SimpleNamespace(loaded=engine.loaded, state=tmp_path))
    monkeypatch.setattr(core_serve, "running", lambda state: True)
    monkeypatch.setattr(api, "ask_local", lambda loaded, path, *a, **k: sent)
    assert cli.run_engine_lists(SimpleNamespace(action="inbox", config=None)) == 0
    out = capsys.readouterr().out.splitlines()
    assert "  options of the role: worker-runs (recommended), owner-runs, skip" in out
    assert "  options of the engine: retry, stop" in out


def test_a_refused_option_lists_the_role_options_too(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    with pytest.raises(inbox.BadOption) as refused:
        inbox.answer_qid(engine, inbox.qid_of(REF, journal(tmp_path).read()), "nope")
    assert "worker-runs" in refused.value.options and "retry" in refused.value.options


def test_answer_accepts_an_option_the_role_offered(tmp_path, monkeypatch, capsys):
    from vataga import cli
    from vataga.engine import daemon, refs
    world, agent, engine = at_worker_question(tmp_path)
    monkeypatch.setattr(cli, "engine_of", lambda args: (engine, refs.parse(engine.loaded, args.reference)))
    monkeypatch.setattr(core_serve, "running", lambda state: True)
    before = journal(tmp_path).read()
    assert cli.main(["engine", "answer", REF, "nope"]) == 2
    assert "worker-runs" in capsys.readouterr().err
    assert journal(tmp_path).read() == before
    assert cli.main(["engine", "answer", REF, "worker-runs", "go"]) == 0
    last = journal(tmp_path).read()[-1]
    assert last["action"] == "retry" and last["source"] == "owner"
    assert last["data"] == {"option": "worker-runs", "label": "The worker runs the check itself", "text": "go"}
    assert next_decision(tmp_path, engine) == Step("worker")


def test_answer_still_refuses_what_is_no_option(tmp_path):
    world, agent, engine = at_worker_question(tmp_path)
    with pytest.raises(inbox.BadOption):
        inbox.answer_qid(engine, inbox.qid_of(REF, journal(tmp_path).read()), "nope")
