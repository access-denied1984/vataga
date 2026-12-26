"""The steps of `product/contract/`: they change the outside, let time pass and look at what can be seen."""
import pytest
from pytest_bdd import given, parsers, then, when

from tests.contract.stand import Engine, Outside


@pytest.fixture
def outside(tmp_path):
    found = Outside(tmp_path / "contract")
    yield found
    found.close()


@pytest.fixture
def serving(implementation, outside):
    """The engine, started at the first step that lets time pass."""
    started = []

    def engine(again=False):
        if again:
            started.pop().close()
        if not started:
            started.append(Engine(outside, implementation))
        return started[0]
    yield engine
    for one in started:
        one.close()


@given(parsers.parse("task {waiting:d} waits for task {blocker:d}, and the worker of task {blocker:d} is at work"))
def _waits(outside, serving, waiting, blocker):
    outside.task(blocker)
    outside.task(waiting, blocked_by=[blocker])
    outside.keeps_at_work("worker", blocker)
    assert serving().pass_time(600, until=lambda: outside.runs("worker", blocker)), "the worker of the blocker did not start"
    serving().pass_time(300)
    assert outside.runs("worker", waiting) == 0, "the task did not wait for its blocker"


@given(parsers.parse("task {number:d} has been in work and its record on the disk is damaged"))
def _damaged(outside, serving, number):
    outside.task(number)
    outside.keeps_at_work("worker", number)
    assert serving().pass_time(600, until=lambda: outside.runs("worker", number)), "the worker did not start"
    outside.damage_record(number)


@given(parsers.parse("task {number:d} can be started"))
def _startable(outside, number):
    outside.task(number)


@when("the engine starts again")
def _again(serving):
    serving(again=True)


@when(parsers.parse("the worker of task {number:d} finishes and task {number:d} opens its pull request"))
def _finishes(outside, serving, number):
    outside.finishes("worker", number)
    assert serving().pass_time(1800, until=lambda: outside.pull_request(number)), "the task opened no pull request"


@then(parsers.parse("within {minutes:d} minutes task {number:d} is in work"))
def _starts(outside, serving, minutes, number):
    assert serving().pass_time(minutes * 60, until=lambda: outside.runs("worker", number)), \
        f"task {number} still stands after {minutes} minutes; {serving().says()}"


@then(parsers.parse("within {minutes:d} minutes task {number:d} is in work, on top of the work of task {blocker:d}"))
def _in_work(outside, serving, minutes, number, blocker):
    assert serving().pass_time(minutes * 60, until=lambda: outside.runs("worker", number)), \
        f"task {number} still stands after {minutes} minutes; {serving().says()}"
    assert outside.started_from(number) == outside.pull_request(blocker).branch


@then(parsers.parse("task {number:d} is not worked on"))
def _stands(outside, serving, number):
    assert outside.runs("worker", number) == 1 and serving().up()


@then(parsers.parse("the owner's inbox holds one notice that names task {number:d}"))
def _one_notice(serving, number):
    [notice] = [entry for entry in serving().inbox() if f"#{number}" in str(entry)] or [None]
    assert notice is not None, f"the inbox holds {serving().inbox()}"


@then("the owner was asked nothing")
def _asked_nothing(serving):
    assert serving().inbox() == []


# ---- the test of a bug

@given("a finding is looked into, and triage confirms it with a test")
def _confirmed(outside):
    outside.finding()


@given("a finding is looked into, and triage confirms it without a test")
def _confirmed_without(outside):
    outside.finding(with_test=False)


@given(parsers.re("the test (?P<outcome>fails|passes|does not run) on the target"))
def _on_target(outside, outcome):
    outside.test_on_target(outcome)


@given("the text of task 1 holds the test of a bug")
def _bug_task():
    """The next step says what its worker does with the test."""


@given(parsers.re("the worker of task 1 (?P<does>keeps|changes|leaves out) the test"))
def _worker_and_test(outside, does):
    outside.bug_task(1, does)


@given("task 1 has an example that is not built yet")
def _example():
    """The next step says what its worker does with it."""


@given(parsers.re(r"the worker of task (?P<number>\d+) (?P<does>turns|leaves) the example (on|off)"))
def _worker_and_example(outside, number, does):
    outside.example_task(int(number), does)


@given("task 1 was split into tasks 2 and 3, and has an example that is not built yet")
def _split(outside):
    outside.split(1, [2, 3])


@given("task 3 is done")
def _part_done(outside):
    outside.is_done(3)


@given("the repository names no command that runs one test")
def _no_rerun(outside):
    outside.names_no_rerun()


@then("the owner is asked about the finding")
def _asked_about_finding(serving):
    assert any("finding-" in str(entry) and entry["options"] for entry in serving().inbox()), f"the inbox holds {serving().inbox()}"


@when(parsers.parse("the engine works for {minutes:d} minutes"))
def _works(serving, minutes):
    serving().pass_time(minutes * 60)


@then("one task is filed for the finding, and its text holds the test")
def _filed_with_test(outside):
    [text] = outside.filed()
    assert "assert total([]) == 0" in text and "tests/bugs/test_total.py" in text, f"the text of the task holds no test: {text}"


@then("no task is filed for the finding")
def _nothing_filed(outside):
    assert outside.filed() == []


@then(parsers.parse('triage was started again and told "{problem}"'))
def _triage_told(outside, problem):
    told = outside.told("triage", "finding")
    assert len(told) > 1 and problem in told[1]


@then(parsers.parse("the work of task {number:d} is delivered"))
def _merged(outside, number):
    assert outside.merged(number)


@then(parsers.parse("the work of task {number:d} is not delivered"))
def _not_merged(outside, number):
    assert outside.runs("worker", number) and not outside.merged(number)


@then(parsers.parse('the worker of task {number:d} was started again and told "{problem}"'))
def _worker_told(outside, number, problem):
    told = outside.told("worker", number)
    assert len(told) > 1 and problem in told[1]


# ---- the filing contract

@given("the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits")
def _filing_contract(outside):
    outside.filing_contract()


@given(parsers.re(r'task (?P<number>\d+) is filed with (?P<steps>\d+) steps?, (?P<tests>the second without a test|a test for each|a test for it), and (the size "(?P<size>\w)"|no size)'))
def _filed(outside, number, steps, tests, size):
    outside.files(int(number), int(steps), tests != "the second without a test", [size] if size else [])


@given(parsers.parse("task {number:d} is filed without a plan"))
def _filed_without(outside, number):
    outside.files(number, 0, True, ["s"])


@given(parsers.parse("the engine has left task {number:d} alone for {minutes:d} minutes"))
def _left_alone(serving, number, minutes):
    serving().pass_time(minutes * 60)


@when(parsers.parse('task {number:d} is given a plan of {steps:d} steps, a test for each, and the size "{size}"'))
def _mended(outside, number, steps, size):
    outside.mends(number, steps, size)


@then(parsers.parse("task {number:d} was not started before it was mended"))
def _not_before(outside, number):
    assert outside.started_unmended(number) == 0


@given("one task is worked on at a time")
def _one_at_a_time(outside):
    outside.one_at_a_time()


@given("the repository names no parser")
def _no_parser(outside):
    outside.names_parser("")


@given("the workflow leaves a broken filing contract to the queue")
def _in_the_queue(outside):
    outside.leaves_it_to_the_queue()


@given(parsers.parse('the repository names the parser "{name}"'))
@when(parsers.parse('the repository names the parser "{name}"'))
def _names_parser(outside, name):
    outside.names_parser(name)


@given(parsers.parse('a package adds the parser "{name}", which takes each open checkbox for a step'))
def _adds_parser(outside, name):
    outside.adds_parser(name)


@given(parsers.parse("the text of task {number:d} holds {count:d} open checkboxes"))
def _checkboxes(outside, number, count):
    outside.checkboxes(number, count)


@when(parsers.re("the filing contract asks for (?P<what>a plan|an estimate)"))
def _asks_for(outside, what):
    outside.filing_rule({"a plan": "steps > 0", "an estimate": "estimate > 0"}[what])


@given("the workflow writes a broken filing contract on the task, and not into the inbox")
def _on_the_task(outside):
    outside.writes_on_the_task()


@given("the workflow asks the owner about a broken filing contract")
def _asks_owner(outside):
    outside.asks_about_filing()


@then(parsers.parse("task {number:d} was not started"))
def _not_started(outside, serving, number):
    assert outside.runs("worker", number) == 0, f"the worker of task {number} was started"
    assert serving().up(), serving().says()


@then(parsers.parse('the owner\'s inbox says of task {number:d} "{text}"'))
def _inbox_says(serving, number, text):
    found = [str(entry) for entry in serving().inbox() if f"#{number}" in str(entry)]
    assert any(text in entry for entry in found), f"the inbox holds {found}"


@then(parsers.parse("the owner's inbox says nothing of task {number:d}"))
def _inbox_silent(serving, number):
    assert [entry for entry in serving().inbox() if f"#{number}" in str(entry)] == []


@then(parsers.parse('the owner\'s queue says of task {number:d} "{text}"'))
def _queue_says(serving, number, text):
    assert text in str(serving().task_row(number)), f"the row is {serving().task_row(number)}"


@then(parsers.parse('the owner is asked about task {number:d}, and the question says "{text}"'))
def _asked_about(serving, number, text):
    found = [entry for entry in serving().inbox() if f"#{number}" in str(entry) and entry["kind"] != "notice" and entry["options"]]
    assert any(text in str(entry) for entry in found), f"the inbox holds {serving().inbox()}"


@then(parsers.parse("nothing was written on task {number:d}"))
def _nothing_written(outside, number):
    assert outside.comments_on(number) == []


@then(parsers.parse('one comment was written on task {number:d}, and it says "{text}"'))
def _one_comment(outside, number, text):
    found = outside.comments_on(number)
    assert len(found) == 1 and text in found[0], f"the comments are {found}"


@then(parsers.parse("the worker of task {number:d} was given the whole task"))
def _whole(outside, number):
    told = outside.told("worker", number)
    assert len(told) == 1 and "one step of the task's plan" not in told[0], f"the worker was started {len(told)} times, first with {told[:1]}"


@then(parsers.parse("the worker of task {number:d} was given one checkbox at a time"))
def _boxes(outside, number):
    goals = outside.goals_given("worker", number)
    assert goals == ["Box 1", "Box 2"], f"the worker was given {goals}"


@then(parsers.parse('the settings are refused, and the refusal says "{text}"'))
def _refused(outside, text):
    assert text in outside.refused(), f"the refusal is {outside.refused()!r}"


# ---- the filing contract at the door of the queue

@given(parsers.re(r"the agents take tasks by (?P<what>the owner's order|the tracker's status)"))
def _taken_by(outside, what):
    outside.taken_by("order" if what == "the owner's order" else "status")


@given(parsers.re(r'task (?P<number>\d+) stands outside of the queue with (?P<steps>\d+) steps?, (?P<tests>the second without a test|a test for each|a test for it), and the size "(?P<size>\w)"'))
def _outside_of_the_queue(outside, number, steps, tests, size):
    outside.stands_outside(int(number), int(steps), tests != "the second without a test", [size])


@given(parsers.parse("task {number:d} stands outside of the queue without a plan"))
def _outside_without(outside, number):
    outside.stands_outside(number, 0, True, ["s"])


@given(parsers.parse("task {number:d} stands in the queue without a plan"))
def _stands_in_queue(outside, number):
    outside.stands_outside(number, 0, True, ["s"])
    outside.stands_in_queue(number)


@given(parsers.parse("epic {epic:d} holds task {number:d}, which has no plan"))
def _epic_holds(outside, epic, number):
    outside.stands_outside(number, 0, True, ["s"])
    outside.holds(epic, [number])


@given("the repository only tells of a broken filing contract")
def _only_tells(outside):
    outside.only_tells()


@when(parsers.re(r"somebody puts (task|epic) (?P<number>\d+) into the queue"))
def _puts(serving, number):
    serving().puts([number])


@when(parsers.parse("somebody puts tasks {one} and {other} into the queue"))
def _puts_both(serving, one, other):
    serving().puts([one, other])


@when(parsers.re(r"the owner's order becomes task (?P<first>\d+)(, then task (?P<second>\d+))?"))
def _new_order(serving, first, second):
    serving().orders([first, second] if second else [first])


@when(parsers.parse('somebody has a text checked that has 2 steps, the second without a test, and the size "{size}"'))
def _checked(outside, size):
    outside.checks_text(2, False, size)


@when("somebody has the text checked that the parser shows")
def _shown_checked(outside):
    outside.checks_shown_text()


@when(parsers.parse("somebody saves settings whose order names task {number}"))
def _saves_order(serving, number):
    serving().saves_order([number])


@when(parsers.parse("a chat runs the command that puts task {number} into the queue"))
def _command_puts(serving, number):
    serving().command_puts([number])


@then("triage was shown how a task is written")
def _triage_shown(outside):
    shown = outside.form_shown("triage", "finding")
    assert "## Steps" in shown and "Green:" in shown, "triage was not shown the form"


@then("the answer is yes")
def _yes(outside):
    assert outside.said_yes(), f"the answer is {outside.answer()}"


@then(parsers.parse('the answer is yes, and it says "{text}"'))
def _yes_says(outside, text):
    assert outside.said_yes() and text in outside.answer(), f"the answer is {outside.answer()}"


@then(parsers.parse('the answer is no, and it says "{text}"'))
def _no_says(outside, text):
    assert not outside.said_yes() and text in outside.answer(), f"the answer is {outside.answer()}"


@then("the answer shows how a task is written")
def _shows_form(outside):
    assert "## Steps" in outside.answer() and "Green:" in outside.answer(), f"the answer is {outside.answer()}"


@then(parsers.re(r"(task|epic) (?P<number>\d+) is not in the queue"))
def _not_in_queue(outside, number):
    assert not outside.in_queue(int(number))


@then(parsers.parse("task {number:d} is in the queue"))
def _in_queue(outside, number):
    assert outside.in_queue(number)


@then(parsers.parse("the owner's order is task {first:d}, then task {second:d}"))
def _order_is(outside, first, second):
    assert outside.order() == [first, second]


@then("no task is filed")
def _none_filed(outside):
    assert outside.filed() == []


@given("triage gives its task a plan once it is told")
def _triage_mends(outside):
    outside.triage_mends()


@then("one task is filed for the finding, and its text holds a plan")
def _filed_with_plan(outside):
    assert len(outside.filed()) == 1 and "## Steps" in outside.filed()[0], f"filed: {outside.filed()}"
