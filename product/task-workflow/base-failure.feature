Feature: A test that fails on the base
  A test that fails without the task's change, or passes when run again, is not the task's. It does not send the task
  back to the worker. On the target it is entered as a finding; on a blocker's branch the task waits for the blocker.

  Rule: Only the task's failed tests go back to the worker

    @target @task-plan-2
    Scenario Outline: A failed test is run again on the head and on the base
      Given the checks of the repository run its check command, and its rerun command
      And the test "<test>" fails in the check command of task 1
      And run again it is <on head> on the head and <on base> on the base
      When the engine steps task 1 until it waits
      Then the checks of task 1 <result>

      Examples:
        | test           | on head  | on base    | result                                              |
        | tests/a.py::t1 | failed   | passed     | failed with the test "tests/a.py::t1" as the task's |
        | tests/a.py::t2 | failed   | failed     | passed with the base failure "tests/a.py::t2"       |
        | tests/a.py::t3 | passed   | passed     | passed with the flaky test "tests/a.py::t3"         |
        | tests/a.py::t4 | failed   | not found  | failed with the test "tests/a.py::t4" as the task's |
        | tests/a.py::t5 | skipped  | passed     | failed with the test "tests/a.py::t5" as the task's |

    @target @task-plan-2
    Scenario: A test that passes again in a file the task changed is the task's
      Given the checks of the repository run its check command, and its rerun command
      And task 1 changes "tests/a.py"
      And the test "tests/a.py::t3" fails in the check command of task 1
      And run again it is passed on the head and passed on the base
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed with the test "tests/a.py::t3" as the task's

    @target @task-plan-2
    Scenario: One test of the task's among base failures sends the task back
      Given the checks of the repository run its check command, and its rerun command
      And the tests "tests/a.py::t1" and "tests/a.py::t2" fail in the check command of task 1
      And run again "tests/a.py::t1" is failed on the head and passed on the base
      And run again "tests/a.py::t2" is failed on the head and failed on the base
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed with the test "tests/a.py::t1" as the task's
      And the second prompt of the worker of task 1 names "tests/a.py::t2" as a base failure

    @target @task-plan-2
    Scenario Outline: A check the engine cannot look into fails as before
      Given the checks of the repository run its check command, and its rerun command
      And <case>
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed
      And no test of task 1 was run again

      Examples:
        | case                                                                                                      |
        | the check command of task 1 exits 1 and prints no failed test                                             |
        | the check command of task 1 prints 3 failed and names 2 failed tests                                      |
        | the repository's checks.rerun_max is 1 and the tests "tests/a.py::t1" and "tests/a.py::t2" fail in the check command of task 1 |

    @target @task-plan-2
    Scenario: Without a rerun command a failed check is as before
      Given the checks of the repository run its check command
      And the test "tests/a.py::t2" fails in the check command of task 1
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed
      And no test of task 1 was run again

    @target @task-plan-2
    Scenario: A base that cannot be set up leaves the failed tests the task's
      Given the checks of the repository run its check command, and its rerun command
      And the test "tests/a.py::t2" fails in the check command of task 1
      And the setup of the base of task 1 fails
      When the engine steps task 1 until it waits
      Then the checks of task 1 failed with the test "tests/a.py::t2" as the task's

  Rule: A failure on the target is a finding; on a blocker's branch it is the blocker's

    @target @task-plan-2
    Scenario: A base failure on the target is entered once for two tasks
      Given the checks of the repository run its check command, and its rerun command
      And the test "tests/a.py::t2" fails on the target and in the check commands of tasks 1 and 2
      When the engine steps task 1 until it waits
      And the engine steps task 2 until it waits
      Then the repository has one finding at "tests/a.py:1"
      And the pull request of task 1 names "tests/a.py::t2" as a base failure

    @target @task-plan-2
    Scenario: A stacked task whose blocker's branch fails the test waits for the blocker
      Given the checks of the repository run its check command, and its rerun command
      And task 2 is stacked on task 1
      And the test "tests/a.py::t2" fails on the branch of task 1 and in the check command of task 2
      When the engine steps task 2 until it waits
      Then task 2 waits at its checks for the branch of task 1
      And the repository has no finding
      And the worker of task 2 was run 1 time

    @target @task-plan-2
    Scenario: A stacked task that waits for its blocker is checked against the target once the blocker is delivered
      Given the checks of the repository run its check command, and its rerun command
      And task 2 is stacked on task 1
      And the test "tests/a.py::t2" fails on the branch of task 1 and in the check command of task 2
      And the engine stepped task 2 until it waits at its checks for the branch of task 1
      When the pull request of task 1 is merged and the test passes on the target
      And the engine steps task 2 until it waits
      Then the checks of task 2 passed
