Feature: A test that fails on the base
  A test that fails without the task's change, or passes when run again, is not the task's. It does not send the task
  back to the worker; it is entered as a finding.

  Rule: Only the task's failed tests go back to the worker

    @target @task-plan-2
    Scenario Outline: A failed test is run again on the head and on the base
      Given the checks of the repository run its check command
      And the test "<test>" fails in the check command of task 1
      And run again alone it <on head> on the head and <on base> on the base
      When the engine steps task 1 until it waits
      Then the checks of task 1 <result>

      Examples:
        | test           | on head | on base | result                                         |
        | tests/a.py::t1 | fails   | passes  | failed with the test "tests/a.py::t1" as the task's |
        | tests/a.py::t2 | fails   | fails   | passed with the base failure "tests/a.py::t2"  |
        | tests/a.py::t3 | passes  | passes  | passed with the flaky test "tests/a.py::t3"    |

    @target @task-plan-2
    Scenario: One test of the task's among base failures sends the task back
      Given the checks of the repository run its check command
      And the tests "tests/a.py::t1" and "tests/a.py::t2" fail in the check command of task 1
      And run again alone "tests/a.py::t1" fails on the head and passes on the base
      And run again alone "tests/a.py::t2" fails on the head and fails on the base
      When the engine steps task 1 until it waits
      Then the worker of task 1 was started again with the failed test "tests/a.py::t1"
      And the second prompt of the worker of task 1 names "tests/a.py::t2" as a base failure

    @target @task-plan-2
    Scenario: A check with no test ids in its output fails as before
      Given the checks of the repository run its check command
      And the check command of task 1 exits 1 and prints no failed test
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed

    @target @task-plan-2
    Scenario: More failed tests than the limit fail as before
      Given the checks of the repository run its check command
      And the repository's checks.rerun_max is 1
      And the tests "tests/a.py::t1" and "tests/a.py::t2" fail in the check command of task 1
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed
      And no test of task 1 was run again

  Rule: A base failure and a flaky test are findings

    @target @task-plan-2
    Scenario: A base failure is entered once for two tasks
      Given the checks of the repository run its check command
      And the test "tests/a.py::t2" fails on the base and in the check commands of tasks 1 and 2
      When the engine steps task 1 until it waits
      And the engine steps task 2 until it waits
      Then the repository has one finding at "tests/a.py::t2"
      And the pull request of task 1 lists "tests/a.py::t2" as a base failure
