"""The steps of `product/contract/`: they change the outside, let time pass and look at what can be seen."""
import pytest
from pytest_bdd import given, parsers, then, when

from tests.contract.stand import Engine, Outside


@pytest.fixture
def outside(tmp_path):
    return Outside(tmp_path / "contract")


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


@given(parsers.re("the worker of task 1 (?P<does>turns|leaves) the example (on|off)"))
def _worker_and_example(outside, does):
    outside.example_task(1, does)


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


@then("the work of task 1 is delivered")
def _merged(outside):
    assert outside.merged(1)


@then("the work of task 1 is not delivered")
def _not_merged(outside):
    assert outside.runs("worker", 1) and not outside.merged(1)


@then(parsers.parse('the worker of task 1 was started again and told "{problem}"'))
def _worker_told(outside, problem):
    told = outside.told("worker", 1)
    assert len(told) > 1 and problem in told[1]
