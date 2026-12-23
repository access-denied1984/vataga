"""The orchestrator role answers the questions of a task before the owner (#409): `questions.answered_by` picks the route.

The workflow is the shipped `task` on the fakes of test_run.py; a repository's own settings are the `engine.toml` beside the machine file.
"""
from vataga import shipped
import pytest

from types import SimpleNamespace
from datetime import timezone

from vataga.engine import inbox, per, providers, report, run, settings
from vataga.engine.scheme_flow import SchemeFlow
from vataga.engine.decisions import Ask, Step
from vataga.engine.replay import replay
from vataga.engine import interpret
from vataga.engine.ports import Epic, Facts, PushRefused
from tests.engine.test_run import REPOSITORY, TASK, build, journal

QUESTION = {"question": "Cache the result?", "options": [{"id": "cache", "label": "Cache it", "recommended": True}, {"id": "plain", "label": "Do not"}]}
ANSWER = {"option": "cache", "reason": "the spec says repeated calls are common (task body)", "text": "Cache it, keyed by the arguments."}
ANALYSIS = {"reason": "the choice changes the price of the plan; I would take the cheaper one"}
ESCALATION_OUTPUT = "the choice changes the price of the plan; I would take the cheaper one"
NO_GO = ("no_go", {"findings": ["power(0, 0) is not defined"]})


def configure(engine, tmp_path, text="", name="demo"):
    """The settings with `text` as the repository's own table `[repositories.<name>]`."""
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{name}]\npath = "/x"\n{text}')
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


def orchestrated(tmp_path, script, text='[repositories.demo.questions]\nanswered_by = "orchestrator"\n'):
    world, agent, engine = build(tmp_path, script)
    configure(engine, tmp_path, text)
    return world, agent, engine


def entries(tmp_path):
    return journal(tmp_path).read()


def until(engine, tmp_path, found, limit=40):
    """Step until `found(decision)` is true; the decisions seen."""
    seen = []
    for _ in range(limit):
        seen.append(run.step(engine, TASK).decision)
        if found(seen[-1]):
            return seen
    raise AssertionError(f"not reached: {seen[-3:]} {entries(tmp_path)[-3:]}")


def roles(agent):
    return [started["role"] for started in agent.started]


def asked(tmp_path):
    return inbox.open_asks(entries(tmp_path))


# ---- the settings

def test_the_shipped_setting_leaves_every_question_to_the_owner():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    assert loaded.repository_value("demo", "questions.answered_by") == "owner"
    assert loaded.repository_value("demo", "questions.always_owner") == ["money", "keys", "product"]
    assert loaded.repository_value("demo", "questions.claims") == ["infrastructure"]


def test_the_setting_is_read_per_repository(tmp_path):
    world, agent, engine = build(tmp_path)
    configure(engine, tmp_path, '[repositories.demo.questions]\nanswered_by = "orchestrator"\n[repositories.other]\npath = "/y"\n')
    assert engine.loaded.repository_value("demo", "questions.answered_by") == "orchestrator"
    assert engine.loaded.repository_value("other", "questions.answered_by") == "owner"


def test_the_orchestrator_is_a_role_of_the_settings():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    base, reviewer = "roles.orchestrator", "roles.reviewer"
    assert loaded.value(f"{base}.verdicts") == ["answer", "escalate", "investigate", "drop"] and loaded.value(f"{base}.passes") == ["answer"]
    assert loaded.value(f"{base}.writes_code") is False
    assert [loaded.value(f"{base}.{key}") for key in ("models", "effort")] == [loaded.value(f"{reviewer}.{key}") for key in ("models", "effort")]


# ---- the owner answers (shipped)

@pytest.mark.parametrize("text", ["", '[repositories.demo.questions]\nanswered_by = "owner"\n'])
def test_with_the_owner_answering_a_question_reaches_the_inbox(tmp_path, text):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION)]}, text)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == ["worker"] and roles(agent) == ["worker"]


def test_with_the_owner_answering_a_round_limit_reaches_the_inbox(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 3}, "")
    seen = until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert seen[-1].step == "reviewer: round limit" and "orchestrator" not in roles(agent)


# ---- the orchestrator answers

def test_a_question_of_the_worker_reaches_the_orchestrator_not_the_inbox(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "orchestrator")
    run.step(engine, TASK)
    assert roles(agent) == ["worker", "orchestrator"] and asked(tmp_path) == []


def test_the_orchestrators_answer_reaches_the_workers_next_run_with_its_text(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert roles(agent)[:3] == ["worker", "orchestrator", "worker"] and asked(tmp_path) == []
    assert "Cache it, keyed by the arguments." in agent.started[2]["prompt"] and "Recorded since you last handed over" in agent.started[2]["prompt"]


def test_the_orchestrator_is_told_the_question_it_answers(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert "Cache the result?" in agent.started[1]["prompt"]


def test_the_answer_is_journalled_as_the_orchestrators(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    found = [e for e in entries(tmp_path) if e.get("step") == "orchestrator" and "result" in e]
    assert [(e["result"], e["source"], e["role"]) for e in found] == [("answer", "orchestrator", "orchestrator")] and found[0]["data"] == ANSWER


def test_the_orchestrator_runs_again_with_what_it_has_not_seen_yet(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("ask_owner", {**QUESTION, "question": "Second?"}), ("done", {})],
                                                   "orchestrator": [("answer", ANSWER), ("answer", {"text": "second text"})], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert roles(agent)[:5] == ["worker", "orchestrator", "worker", "orchestrator", "worker"]
    assert "Cache it, keyed" not in agent.started[3]["prompt"] and "Second?" in agent.started[3]["prompt"]


def test_an_escalation_of_the_reviewer_is_answered_by_the_orchestrator_and_the_reviewer_runs_again(tmp_path):
    script = {"worker": [("done", {})], "reviewer": [("escalate", QUESTION), ("go", {})], "orchestrator": [("answer", {"text": "the spec allows it"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert roles(agent) == ["worker", "reviewer", "orchestrator", "reviewer"] and asked(tmp_path) == []
    assert "the spec allows it" in agent.started[3]["prompt"]


def qid(tmp_path):
    return inbox.qid_of(f"{REPOSITORY}#{TASK.name()}", entries(tmp_path))


def test_an_escalation_opens_one_inbox_item_for_the_owner_with_the_analysis(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION)], "orchestrator": [("escalate", ANALYSIS)]})
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    found = asked(tmp_path)
    assert [a["asked"] for a in found] == ["worker"] and roles(agent) == ["worker", "orchestrator"]
    assert found[0]["shows"] == ESCALATION_OUTPUT


def test_the_owners_answer_to_an_escalation_reaches_the_worker(tmp_path):
    script = {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("escalate", ANALYSIS)], "reviewer": [("go", {})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    inbox.record_choice(engine, qid(tmp_path), "plain", "go plain")
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert roles(agent)[:3] == ["worker", "orchestrator", "worker"]
    assert "go plain" in agent.started[2]["prompt"] and asked(tmp_path) == []


@pytest.mark.parametrize("kind", ["money", "keys", "product"])
def test_a_question_marked_with_a_kind_of_always_owner_goes_straight_to_the_owner(tmp_path, kind):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", {**QUESTION, "kind": kind})]})
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == ["worker"] and roles(agent) == ["worker"]


def test_a_kind_outside_always_owner_goes_to_the_orchestrator(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", {**QUESTION, "kind": "technical"}), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert "orchestrator" in roles(agent)


def test_a_question_of_a_claimed_kind_goes_to_the_orchestrator_told_it_is_a_claim(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", {**QUESTION, "kind": "infrastructure"}), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    prompt = next(s["prompt"] for s in agent.started if s["role"] == "orchestrator")
    assert 'marked this question "infrastructure": a claim, not a fact' in prompt


def test_a_question_of_no_kind_has_no_claim_in_the_prompt_of_the_orchestrator(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert "a claim, not a fact" not in next(s["prompt"] for s in agent.started if s["role"] == "orchestrator")


def test_always_owner_is_a_setting(tmp_path):
    text = '[repositories.demo.questions]\nanswered_by = "orchestrator"\nalways_owner = ["design"]\n'
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", {**QUESTION, "kind": "design"})]}, text)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert roles(agent) == ["worker"]


def test_a_round_limit_of_the_reviewer_goes_to_the_orchestrator(tmp_path):
    script = {"worker": [("done", {})] * 4, "reviewer": [NO_GO] * 3 + [("go", {})], "orchestrator": [("answer", {"option": "one more round", "text": "fix the zero case"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert roles(agent) == ["worker", "reviewer"] * 3 + ["orchestrator", "worker", "reviewer"] and asked(tmp_path) == []
    assert "fix the zero case" in agent.started[7]["prompt"]


def test_the_orchestrator_may_accept_a_work_at_the_round_limit(tmp_path):
    script = {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 3, "orchestrator": [("answer", {"option": "accept", "text": "the findings are nits"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert roles(agent)[-1] == "orchestrator" and asked(tmp_path) == []


def test_the_orchestrator_may_stop_a_task_at_the_round_limit(tmp_path):
    script = {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 3, "orchestrator": [("answer", {"option": "stop", "text": "a dead end"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    seen = until(engine, tmp_path, lambda d: type(d).__name__ == "End")
    assert seen[-1].reason == "stop"


@pytest.mark.parametrize("data", [{"text": "fix the zero case"}, {"option": "merge it", "text": "go"}])
def test_an_answer_to_an_ask_that_names_no_option_of_it_runs_again_and_the_owner_gets_the_ask_when_it_never_does(tmp_path, data):
    script = {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 3, "orchestrator": [("answer", data)] * 5}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == ["reviewer: round limit"] and roles(agent).count("orchestrator") == 5
    prompts = [a["prompt"] for a in agent.started if a["role"] == "orchestrator"]
    assert "none of the options" in prompts[1]


def test_an_answer_to_an_ask_that_names_no_option_of_it_is_run_again_and_the_second_one_goes_on(tmp_path):
    script = {"worker": [("done", {})] * 4, "reviewer": [NO_GO] * 3 + [("go", {})],
              "orchestrator": [("answer", {"text": "fix the zero case"}), ("answer", {"option": "stop", "text": "a dead end"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    seen = until(engine, tmp_path, lambda d: type(d).__name__ == "End")
    assert roles(agent).count("orchestrator") == 2 and seen[-1].reason == "stop"


def test_an_orchestrator_that_escalates_a_round_limit_asks_the_owner(tmp_path):
    script = {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 3, "orchestrator": [("escalate", ANALYSIS)]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == ["reviewer: round limit"]


def test_the_orchestrators_rounds_do_not_limit_its_answers(tmp_path):
    questions = 7      # more than its rounds (5): every valid answer reaches the worker
    script = {"worker": [("ask_owner", QUESTION)] * questions + [("done", {})], "orchestrator": [("answer", ANSWER)] * questions, "reviewer": [("go", {})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: "reviewer" in roles(agent), 120)
    assert roles(agent).count("orchestrator") == questions and not asked(tmp_path)


# ---- the report

def test_the_report_counts_the_answers_of_the_orchestrator_apart_from_the_owners():
    at = "2026-12-07T10:00:00+00:00"
    found = report.week({"a/b#1": [{"step": "orchestrator", "result": "answer", "source": "orchestrator", "at": at},
                                   {"step": "worker", "result": "retry", "source": "owner", "at": at}]}, "2026-W50", timezone.utc)
    assert found["orchestrator_answers"] == 1 and found["owner_answers"] == 1


# ---- what a role is told

def test_the_history_of_the_orchestrator_starts_after_its_last_run():
    ran = {"step": "orchestrator", "role": "orchestrator", "result": "answer", "source": "orchestrator", "data": {"text": "old"}}
    later = {"step": "worker", "role": "worker", "result": "ask_owner", "source": "role", "data": {"question": "new?"}}
    ctx = SimpleNamespace(entries=[ran, later], loaded=settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR), engine=SimpleNamespace(repository="demo"))
    text = run.history(ctx, "orchestrator")
    assert "new?" in text and "old" not in text


# ---- any role of the settings may answer (#646)

ADVISOR = ('[repositories.demo.questions]\nanswered_by = "advisor"\n[roles.advisor]\ninstruction = "roles/orchestrator.md"\n'
             'models = ["claude:sonnet"]\neffort = "medium"\nwrites_code = false\nverdicts = ["answer", "escalate"]\n'
             'answers = ["answer"]\nescalates = ["escalate"]\ncheck = "answer"\npasses = ["answer"]\nrounds = 5\n')


def test_another_role_answers_the_questions_of_a_task(tmp_path):
    script = {"worker": [("ask_owner", QUESTION), ("done", {})], "advisor": [("answer", ANSWER)], "reviewer": [("go", {})]}
    world, agent, engine = orchestrated(tmp_path, script, ADVISOR)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    assert roles(agent)[:3] == ["worker", "advisor", "worker"] and asked(tmp_path) == []
    found = [e for e in entries(tmp_path) if e.get("step") == "orchestrator" and "result" in e]
    assert [(e["result"], e["source"], e["role"]) for e in found] == [("answer", "advisor", "advisor")]
    assert "Cache it, keyed by the arguments." in agent.started[2]["prompt"]


def test_the_report_counts_the_answers_by_the_role_the_source_carries():
    at = "2026-12-07T10:00:00+00:00"
    found = report.week({"a/b#1": [{"step": "orchestrator", "role": "advisor", "result": "answer", "source": "advisor", "at": at},
                                   {"step": "worker", "role": "worker", "result": "done", "source": "role", "at": at},
                                   {"step": "worker", "result": "retry", "source": "owner", "at": at}]}, "2026-W50", timezone.utc)
    assert found["orchestrator_answers"] == 1 and found["owner_answers"] == 1


@pytest.mark.parametrize("name", ["nobody", "Owner"])
def test_a_name_that_is_no_role_stops_the_load_naming_path_key_and_repository(tmp_path, name):
    world, agent, engine = build(tmp_path)
    with pytest.raises(settings.SettingsError) as error:
        configure(engine, tmp_path, f'[repositories.demo.questions]\nanswered_by = "{name}"\n')
    message = str(error.value)
    assert "questions.answered_by" in message and "demo" in message and name in message and "engine.toml" in message


def test_the_shipped_setting_loads_with_the_owner_answering():
    loaded = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
    assert loaded.value("repository_defaults.questions.answered_by") == "owner"


def test_the_orchestrator_prompt_holds_open_cards(tmp_path):
    from vataga.engine.ports import Task
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    engine.tracker.epic_of = lambda number: "E1"
    engine.tracker.epic_members = lambda id: [Task(3, "Add CSV", "open", "Queue"), Task(4, "Old", "closed", None)]
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    prompt = agent.started[1]["prompt"]
    assert "## open_cards\n#3 Add CSV (Queue)\n" in prompt and "#4" not in prompt


# ---- decisions go to the answering role (#886)

LIMIT = "reviewer: round limit"
LIMIT_OPTIONS = ["one more round", "accept", "stop"]


def at_the_limit(*answers):
    return {"worker": [("done", {})] * 4, "reviewer": [NO_GO] * 3 + [("go", {})], "orchestrator": list(answers)}


def closed_model(role, loaded, now, **_):
    return providers.Wait(None, ["closed"]) if role == "orchestrator" else providers.Pick("claude:sonnet")


def test_reviewer_round_limit_task_without_pr_goes_to_orchestrator(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "one more round"})))
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "orchestrator")
    assert world.pr_number is None and asked(tmp_path) == []


def test_untagged_round_limit_task_local_goes_to_orchestrator(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "accept"})))
    engine.git.main_checkout, engine.git.checkout_busy = lambda: str(tmp_path), lambda target, folder: False
    engine.workflow = SchemeFlow(engine.loaded.scheme(REPOSITORY, "task local"), settings.SettingsLive(engine.loaded, REPOSITORY), False)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert roles(agent)[-1] == "orchestrator" and asked(tmp_path) == []


def test_worker_ask_owner_goes_to_orchestrator_with_options(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION), ("done", {})], "orchestrator": [("answer", ANSWER)], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    prompt = agent.started[1]["prompt"]
    assert "## question\n" in prompt and "Cache the result?" in prompt and "- cache: Cache it" in prompt and "- plain: Do not" in prompt


def test_reviewer_round_limit_role_receives_the_asks_exact_options(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "accept"})))
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    block = agent.started[-1]["prompt"].split("## question\n")[1]
    assert block.startswith(f"{LIMIT}\n- one more round\n- accept\n- stop\n")


def test_decision_ask_answered_by_role_resumes_on_chosen_edge(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "accept", "text": "nits"})))
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    found = [e for e in entries(tmp_path) if e.get("step") == LIMIT and "result" in e]
    assert [(e["result"], e["source"]) for e in found] == [("accept", "orchestrator")]


def test_escalate_reaches_owner_with_same_options(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("escalate", ANALYSIS)))
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    found = asked(tmp_path)
    assert [a["asked"] for a in found] == [LIMIT] and found[0]["options"] == LIMIT_OPTIONS and found[0]["recommended"] == "one more round"
    inbox.record(engine, TASK, "accept", asked=found[0])
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")


def test_worker_structured_question_answer_and_escalate_keep_options(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION)], "orchestrator": [("escalate", ANALYSIS)]})
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    question = inbox.asked_question(engine.loaded, entries(tmp_path), asked(tmp_path)[0])
    assert question.text == QUESTION["question"] and [o.id for o in question.options] == ["cache", "plain"]


def test_escalation_shows_question_options_and_reason(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("ask_owner", QUESTION)], "orchestrator": [("escalate", ANALYSIS)]})
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    item = inbox.items_of(engine, TASK, entries(tmp_path))[0]
    assert item.question.text == QUESTION["question"] and [o.id for o in item.question.options] == ["cache", "plain"]
    assert item.output == ESCALATION_OUTPUT and item.step == "worker"


def test_money_subject_reaches_owner(tmp_path):
    script = {"worker": [("done", {})] * 3, "reviewer": [NO_GO] * 2 + [("no_go", {**NO_GO[1], "kind": "money"})]}
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == [LIMIT] and "orchestrator" not in roles(agent)


def test_approval_ask_never_goes_to_role(tmp_path):
    world, agent, engine = orchestrated(tmp_path, {"worker": [("done", {})], "reviewer": [("go", {})]})
    until(engine, tmp_path, lambda d: getattr(d, "step", "") == "owner yes on merge")
    run.step(engine, TASK)
    assert [a["asked"] for a in asked(tmp_path)] == ["owner yes on merge"] and "orchestrator" not in roles(agent)


def test_answering_role_without_open_model_puts_question_to_owner(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit())
    engine.choose = closed_model
    until(engine, tmp_path, lambda d: type(d).__name__ == "Wait" and d.step == "orchestrator")
    for _ in range(3):
        run.step(engine, TASK)
    assert [a["asked"] for a in asked(tmp_path)] == [LIMIT] and asked(tmp_path)[0]["options"] == LIMIT_OPTIONS
    assert len([e for e in entries(tmp_path) if e.get("asked")]) == 1
    inbox.record(engine, TASK, "accept", asked=asked(tmp_path)[0])
    engine.choose = lambda role, loaded, now, **_: providers.Pick("claude:sonnet")
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert "orchestrator" not in roles(agent)


def test_second_answer_refused_as_stale(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "stop"})))
    engine.choose = closed_model
    until(engine, tmp_path, lambda d: type(d).__name__ == "Wait" and d.step == "orchestrator")
    old = qid(tmp_path)
    agent.running = 1
    engine.choose = lambda role, loaded, now, **_: providers.Pick("claude:sonnet")
    run.step(engine, TASK)                  # the orchestrator starts: the owner's question stays open
    assert qid(tmp_path) == old
    run.step(engine, TASK)
    run.step(engine, TASK)                  # its answer comes first
    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.answer_qid(engine, old, "accept")


def test_the_owners_answer_given_while_the_role_runs_discards_the_roles(tmp_path):
    world, agent, engine = orchestrated(tmp_path, at_the_limit(("answer", {"option": "stop"})))
    engine.choose = closed_model
    until(engine, tmp_path, lambda d: type(d).__name__ == "Wait" and d.step == "orchestrator")
    agent.running = 1
    engine.choose = lambda role, loaded, now, **_: providers.Pick("claude:sonnet")
    run.step(engine, TASK)
    inbox.answer_qid(engine, qid(tmp_path), "accept")
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    assert not [e for e in entries(tmp_path) if e.get("result") in ("stop", "answer")]


def test_an_answering_role_missing_a_skill_leaves_the_asks_question_to_the_owner(tmp_path, monkeypatch):
    world, agent, engine = orchestrated(tmp_path, at_the_limit())
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "reviewer")
    monkeypatch.setattr(run, "skills_missing", lambda ctx, step: run.Pending("skills") if step == "orchestrator" else None)
    until(engine, tmp_path, lambda d: type(d).__name__ == "Wait" and d.step == "orchestrator")
    assert [a["asked"] for a in asked(tmp_path)] == [LIMIT]


def test_a_second_run_of_the_answering_role_keeps_the_path_walked_since_the_first(tmp_path):
    script = at_the_limit(("answer", ANSWER), ("answer", {"option": "accept"}))
    script["worker"] = [("ask_owner", QUESTION)] + [("done", {})] * 3
    world, agent, engine = orchestrated(tmp_path, script)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "rules")
    walked = replay(engine.loaded.scheme(REPOSITORY, "task"), entries(tmp_path), settings.SettingsLive(engine.loaded, REPOSITORY)).path_nodes()
    assert "worker" in walked and "reviewer" in walked and walked[-3:] == ["orchestrator", LIMIT, "rules"]


def members_limit(tmp_path, monkeypatch, members):
    """`reviewer: round limit` counted for the member set, as every ask of `epic close` is; `members` holds its value now."""
    monkeypatch.setitem(vars(per.PER["members"]), "value", lambda facts, journal: members[0])       # the object the interpreter holds too
    return orchestrated(tmp_path, at_the_limit(("answer", {"option": "accept"})),
                        '[repositories.demo.questions]\nanswered_by = "orchestrator"\n'
                        f'[repositories.demo.workflows.task.nodes."{LIMIT}"]\nper = ["members"]\n')


def test_the_roles_answer_counts_for_the_per_values_of_its_ask(tmp_path, monkeypatch):
    world, agent, engine = members_limit(tmp_path, monkeypatch, ["11:closed"])
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "checks")
    found = [e for e in entries(tmp_path) if e.get("step") == LIMIT and "result" in e]
    assert [(e["result"], e["per"]["members"]) for e in found] == [("accept", "11:closed")] and asked(tmp_path) == []


def test_the_roles_answer_is_stale_when_a_per_value_changed_while_it_ran(tmp_path, monkeypatch):
    members = ["11:closed"]
    world, agent, engine = members_limit(tmp_path, monkeypatch, members)
    until(engine, tmp_path, lambda d: isinstance(d, Step) and d.name == "orchestrator")
    agent.running = 1
    run.step(engine, TASK)                  # the orchestrator starts on the set as it is
    members[0] = "11:closed,14:open"
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == [LIMIT]


def test_the_report_counts_an_owners_answer_given_while_the_role_runs():
    at = "2026-01-01T10:{}:00+00:00"
    answer = {"step": LIMIT, "result": "accept", "source": "owner", "at": at.format("20")}
    log = [{"asked": LIMIT, "options": LIMIT_OPTIONS, "at": at.format("00")},
           {"started": "orchestrator", "answers": LIMIT, "source": "engine"},
           {"step": "orchestrator", "answers": LIMIT, "result": "escalate", "source": "role"}, answer]
    assert report.answers(log, timezone.utc) == [(answer, 20)]


@pytest.mark.parametrize("data, goes_to", [({}, "Step"), ({"kind": "money"}, "Ask")])
def test_the_kind_of_the_result_that_led_to_an_ask_is_read(data, goes_to):
    loaded = settings.load(None, machine_text='[repositories.demo]\npath = "/x"\n[repositories.demo.questions]\nanswered_by = "orchestrator"\n',
                           shipped=shipped.DIR)
    live = settings.SettingsLive(loaded, "demo")
    facts = Facts(task=None, head="t1", base="master", pr=None, checks="none", closed=False, target="master", members_open=(),
                  members_set="", subject=Epic("10", "an epic", "open", None, body="## QA\n\nScenario: s\n  Then t\n"))
    log = [{"step": "checkout target", "result": "ok", "head": "t1", "source": "engine", "per": {"members": ""},
            "data": {"head": "t1", "folder": "/w"}},
           {"step": "qa", "result": "fail", "head": "t1", "source": "role", "per": {"members": ""}, "data": data},
           {"step": "stands down", "result": "ok", "head": "t1", "source": "engine", "per": {"members": ""}}]
    found = interpret.decide(loaded.scheme("demo", "epic close"), facts, log, live)[0]
    assert type(found).__name__ == goes_to


def test_a_push_refused_again_and_again_is_the_orchestrators_twice_and_then_the_owners(tmp_path):
    """`push: refused` goes to the answering role at most twice in a round; `retry` pushes again and never runs the worker."""
    script = {"worker": [("done", {})], "reviewer": [("go", {})], "orchestrator": [("answer", {"option": "retry", "text": "push it again"})] * 3}
    world, agent, engine = orchestrated(tmp_path, script)

    def refusing(folder, expected):
        raise PushRefused("the remote refused the push: hook declined")
    engine.git.push = refusing
    until(engine, tmp_path, lambda d: isinstance(d, Ask))
    assert [a["asked"] for a in asked(tmp_path)] == ["push: refused"] and roles(agent) == ["worker", "reviewer", "orchestrator", "orchestrator"]


# ---- the refusal of an answer is shown for the question it answered only (#1438)

SECOND = {"question": "Log the misses?", "options": [{"id": "log", "label": "Log them", "recommended": True}, {"id": "quiet", "label": "Do not"}]}
NO_OPTION = ("answer", {"option": "merge it", "text": "go"})
ROUNDS = 5      # of the orchestrator: after them the owner gets the question


def refused_until_the_owner_is_asked(tmp_path, script):
    world, agent, engine = orchestrated(tmp_path, {**script, "orchestrator": [NO_OPTION] * ROUNDS + [("escalate", ANALYSIS)]})
    until(engine, tmp_path, lambda d: isinstance(d, Ask), 80)
    prompts = [a["prompt"] for a in agent.started if a["role"] == "orchestrator"]
    assert len(prompts) == ROUNDS and all("was refused" in p for p in prompts[1:])      # asked again at once: its problems
    return agent, engine


def next_prompt_of_the_orchestrator(tmp_path, agent, engine):
    until(engine, tmp_path, lambda d: roles(agent).count("orchestrator") > ROUNDS, 80)
    return [a["prompt"] for a in agent.started if a["role"] == "orchestrator"][-1]


def test_a_new_question_of_another_asker_holds_no_refusal(tmp_path):
    agent, engine = refused_until_the_owner_is_asked(tmp_path, {"worker": [("done", {})] * 4, "reviewer": [NO_GO] * 3 + [("escalate", SECOND)]})
    inbox.record(engine, TASK, "one more round", asked=asked(tmp_path)[0])
    prompt = next_prompt_of_the_orchestrator(tmp_path, agent, engine)
    assert "- log: Log them" in prompt and "was refused" not in prompt


def test_a_new_question_of_the_same_asker_holds_no_refusal(tmp_path):
    agent, engine = refused_until_the_owner_is_asked(tmp_path, {"worker": [("ask_owner", QUESTION), ("ask_owner", SECOND)]})
    inbox.record_choice(engine, qid(tmp_path), "plain", "go plain")
    prompt = next_prompt_of_the_orchestrator(tmp_path, agent, engine)
    assert "- log: Log them" in prompt and "was refused" not in prompt
