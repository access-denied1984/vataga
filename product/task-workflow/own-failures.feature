Feature: A task answers only for its own failures
  When the checks of a head fail, the engine sorts the failed tests before the worker hears of them. A test that passes
  when run again on the same commit is flaky; a test that fails on the base commit too is red on the base. Both are
  excused, and only the rest go back to the worker. A repository turns this on by saying how its check names a failed
  test (`failures.pattern`), how to run some tests (`failures.run`) and how to skip one (`failures.skip`).

  Rule: A repository that names no failed test sends a failed check to the worker

    @target @task-own-failures-1
    Scenario: The shipped settings sort no failures
      When the shipped settings are loaded
      Then a repository with no settings of its own has an empty "failures.pattern"

    @target @task-own-failures-1
    Scenario: A failed check of a repository without a pattern goes to the worker
      Given the checks of the repository run its check command
      And the check command fails naming "tests/a.py::test_one" in every run
      When the engine steps task 1 until the worker is started again
      Then the failures of task 1 were not sorted because "no failures.pattern"
      And the worker of task 1 was run 2 times

    @target @task-own-failures-1
    Scenario: A pattern without a place to skip a test stops the load
      Given the repository names a failed test by "^FAILED (?P<test>\S+)"
      And its check command has no "{skip}"
      When the settings are loaded
      Then the load stops naming "check has no {skip} while failures.pattern is set"

  Rule: A failure that names no test is the task's

    @target @task-own-failures-1
    Scenario: A check that fails before any test goes to the worker
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails with the output "lint: 3 errors" in every run
      When the engine steps task 1 until the worker is started again
      Then the failures of task 1 were not sorted because "no failed test named"
      And no test was run again

  Rule: A failed test that passes when run again on the same commit is flaky

    @target @task-own-failures-1
    Scenario: A test that passes when run again lets the task go on
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in its first run only
      And the test "tests/a.py::test_one" passes when run again on the head of task 1
      When the engine steps task 1 until it waits
      Then the checks of task 1 passed
      And the failures of task 1 name "tests/a.py::test_one" as flaky
      And the worker of task 1 was run 1 time

    @target @task-own-failures-1
    Scenario: The check runs once more in full without the excused tests
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in its first run only
      And the test "tests/a.py::test_one" passes when run again on the head of task 1
      When the engine steps task 1 until it waits
      Then the check command ran 2 times on the head of task 1
      And its second run skipped "tests/a.py::test_one"

    @target @task-own-failures-1
    Scenario: A run again that ends with an error and names nothing makes no test flaky
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in every run
      And running "tests/a.py::test_one" again on the head of task 1 ends with an error and names no test
      When the engine steps task 1 until the worker is started again
      Then the failures of task 1 name "tests/a.py::test_one" as the task's

    @target @task-own-failures-1
    Scenario: A failure of the full run that is new is sorted too
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in its first run
      And the check command fails naming "tests/b.py::test_two" in its second run
      And every test passes when run again on the head of task 1
      When the engine steps task 1 until it waits
      Then the checks of task 1 passed
      And the failures of task 1 name "tests/a.py::test_one" and "tests/b.py::test_two" as flaky

    @target @task-own-failures-1
    Scenario: A head is excused at most twice
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming a new test in every run
      And every test passes when run again on the head of task 1
      When the engine steps task 1 until the worker is started again
      Then the check command ran 3 times on the head of task 1
      And the failures of task 1 were not sorted because "excused twice already on this head"

  Rule: A failed test that fails on the base commit too is red on the base

    @target @task-own-failures-2
    Scenario: A test red on the base commit lets the task go on
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" unless it skips it
      And the test "tests/a.py::test_one" fails when run again on the head of task 1
      And the test "tests/a.py::test_one" fails on the base commit of task 1
      When the engine steps task 1 until it waits
      Then the checks of task 1 passed
      And the failures of task 1 name "tests/a.py::test_one" as red on the base
      And the worker of task 1 was run 1 time

    @target @task-own-failures-2
    Scenario: A test that passes on the base commit is the task's
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in every run
      And the test "tests/a.py::test_one" fails when run again on the head of task 1
      And the test "tests/a.py::test_one" passes on the base commit of task 1
      When the engine steps task 1 until the worker is started again
      Then the failures of task 1 name "tests/a.py::test_one" as the task's
      And the history of the worker's second run names "tests/a.py::test_one" as its own

    @target @task-own-failures-2
    Scenario: A test the base commit does not have is the task's
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the branch of task 1 adds the test "tests/a.py::test_new"
      And the check command fails naming "tests/a.py::test_new" in every run
      And the test "tests/a.py::test_new" fails when run again on the head of task 1
      When the engine steps task 1 until the worker is started again
      Then the failures of task 1 name "tests/a.py::test_new" as the task's

    @target @task-own-failures-2
    Scenario: The base commit of a head is the commit of the target it holds
      Given the target of task 1 moved after its step "merge base"
      And the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in every run
      And the test "tests/a.py::test_one" fails when run again on the head of task 1
      When the engine steps task 1 until the worker is started again
      Then the base commit the failures of task 1 name is the target's commit that "merge base" merged

    @target @task-own-failures-2
    Scenario: A base commit runs a test once for every task built on it
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And tasks 1 and 2 are built on the same base commit
      And the check command fails naming "tests/a.py::test_one" unless it skips it
      And the test "tests/a.py::test_one" fails when run again on the heads of tasks 1 and 2
      And the test "tests/a.py::test_one" fails on that base commit
      When the engine steps task 1 until it waits
      And the engine steps task 2 until it waits
      Then the test "tests/a.py::test_one" ran on that base commit 1 time

    @target @task-own-failures-2
    Scenario: A test known red on the base commit is skipped at once
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the test "tests/a.py::test_one" is known to fail on the base commit of task 1
      When the engine steps task 1 until it waits
      Then the first run of the check command on the head of task 1 skipped "tests/a.py::test_one"

    @target @task-own-failures-2
    Scenario: A flaky test is never skipped in advance
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the test "tests/a.py::test_one" was flaky on an earlier head of task 1
      When the worker of task 1 hands over a new head
      And the engine steps task 1 until it waits
      Then the first run of the check command on the new head skipped no test

    @target @task-own-failures-2
    Scenario: Two sorts do not share the base worktree at once
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the base worktree of the repository is in use by task 2
      And the failures of task 1 wait for a run on the base commit
      When the engine steps task 1
      Then task 1 waits with "the base worktree of the repository is in use"

  Rule: The worker is told only its own failures

    @target @task-own-failures-1
    Scenario: The worker hears which failed tests are its own
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" and "tests/b.py::test_two" in every run
      And the test "tests/a.py::test_one" passes when run again on the head of task 1
      And the test "tests/b.py::test_two" fails when run again on the head of task 1
      When the engine steps task 1 until the worker is started again
      Then the history of the worker's second run names "tests/b.py::test_two" as its own
      And it names "tests/a.py::test_one" as flaky and not its own

    @target @task-own-failures-1
    Scenario: The body of the pull request names the excused tests
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the check command fails naming "tests/a.py::test_one" in its first run only
      And the test "tests/a.py::test_one" passes when run again on the head of task 1
      When the engine steps task 1 until it waits
      Then the body of the pull request of task 1 names "tests/a.py::test_one" as excused, flaky

  Rule: Only the failures that go back to the worker count its rounds

    @target @task-own-failures-1
    Scenario: The shipped schemes count a return from the checks only when it is the task's
      When the shipped settings are loaded
      Then the edge "checks: failed" of the workflow "task" leads to "sort failures" and counts no rounds
      And the edge "sort failures: mine" of the workflow "task" leads to "worker" and counts the rounds of "worker"
      And the same holds for the workflow "task local"

  Rule: The repository hears of a red base commit

    @target @task-own-failures-3
    Scenario: Red tests on the base open one notice of the repository
      Given the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And the tests "tests/a.py::test_one" and "tests/b.py::test_two" fail on the base commit of tasks 1 and 2
      When the engine steps task 1 until it waits
      And the engine steps task 2 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "base red" of the repository
      And its output names the target, its base commit, "tests/a.py::test_one" and "tests/b.py::test_two"

    @target @task-own-failures-3
    Scenario: The notice closes when its tests pass on a newer base commit
      Given the notice "base red" of the repository lists "tests/a.py::test_one" on the target
      And the target moved to a commit on which "tests/a.py::test_one" passes
      And a check of task 3, built on that commit, fails naming "tests/c.py::test_three"
      When the engine steps task 3 until it waits
      Then the inbox holds no notice "base red" of the repository

    @target @task-own-failures-3
    Scenario: A test red on the base becomes one finding
      Given the repository runs the workflows "task" and "finding"
      And the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And "def test_one" is line 12 of "tests/a.py"
      And the test "tests/a.py::test_one" fails on the base commits of tasks 1 and 2, which differ
      When the engine steps task 1 until it waits
      And the engine steps task 2 until it waits
      Then one finding at "tests/a.py:12" was entered with task 1 as its origin
      And its seen says "tests/a.py::test_one fails on the target master without the task's changes"

    @target @task-own-failures-3
    Scenario: A flaky test becomes a finding
      Given the repository runs the workflows "task" and "finding"
      And the repository sorts its failures by "^FAILED (?P<test>\S+)"
      And "def test_one" is line 12 of "tests/a.py"
      And the check command fails naming "tests/a.py::test_one" in its first run only
      And the test "tests/a.py::test_one" passes when run again on the head of task 1
      When the engine steps task 1 until it waits
      Then a finding at "tests/a.py:12" was entered with task 1 as its origin
      And its seen says "tests/a.py::test_one failed and then passed on the same commit"

  Rule: A failed check of the code host is run again once

    @target @task-own-failures-4
    Scenario: A code host check that passes when run again lets the task go on
      Given the checks of the repository are the code host's
      And the code host's checks of the head of task 1 fail in their first run only
      When the engine steps task 1 until it waits
      Then the code host was asked to run the failed checks of that head again 1 time
      And the checks of task 1 passed

    @target @task-own-failures-4
    Scenario: A code host check that fails again goes to the worker
      Given the checks of the repository are the code host's
      And the code host's checks of the head of task 1 fail in every run
      When the engine steps task 1 until the worker is started again
      Then the code host was asked to run the failed checks of that head again 1 time
      And the worker of task 1 was run 2 times

    @target @task-own-failures-4
    Scenario: A code host that cannot run checks again keeps today's route
      Given the checks of the repository are the code host's
      And the code host does not run failed checks again
      And the code host's checks of the head of task 1 fail in every run
      When the engine steps task 1 until the worker is started again
      Then the code host was asked nothing again
