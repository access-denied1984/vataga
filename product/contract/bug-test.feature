Feature: A bug starts with its test
  Who finds the cause of a bug writes the test that shows it. The engine sees it fail before it files the task, and
  the worker who mends the bug cannot change it.

  Rule: A finding is a task only with a test that fails

    @target @task-1527
    Scenario: The test of a bug fails on the target
      Given a finding is looked into, and triage confirms it with a test
      And the test fails on the target
      When the engine works for 20 minutes
      Then one task is filed for the finding, and its text holds the test

    @target @task-1527
    Scenario Outline: A test that does not show the bug goes back to triage
      Given a finding is looked into, and triage confirms it with a test
      And the test <outcome> on the target
      When the engine works for 20 minutes
      Then no task is filed for the finding
      And triage was started again and told "<problem>"

      Examples:
        | outcome       | problem                      |
        | passes        | passes without the change    |
        | does not run  | was not reported             |

    @target @task-1527
    Scenario: A finding confirmed without a test is not filed
      Given a finding is looked into, and triage confirms it without a test
      When the engine works for 20 minutes
      Then no task is filed for the finding

    @target @task-1527
    Scenario: A test that cannot be run is for the owner to decide
      Given the repository names no command that runs one test
      And a finding is looked into, and triage confirms it with a test
      When the engine works for 20 minutes
      Then no task is filed for the finding
      And the owner is asked about the finding

  Rule: The worker of a bug does not change its test

    Scenario: A head that changes the test of its bug is not merged
      Given the text of task 1 holds the test of a bug
      And the worker of task 1 changes the test
      When the engine works for 20 minutes
      Then the work of task 1 is not delivered
      And the worker of task 1 was started again and told "tests/bugs/test_total.py"

    @target @task-1528
    Scenario: A head without the test of its bug is not merged
      Given the text of task 1 holds the test of a bug
      And the worker of task 1 leaves out the test
      When the engine works for 20 minutes
      Then the work of task 1 is not delivered
      And the worker of task 1 was started again and told "tests/bugs/test_total.py"

    @target @task-1528
    Scenario: A head that holds the test of its bug as it was written is merged
      Given the text of task 1 holds the test of a bug
      And the worker of task 1 keeps the test
      When the engine works for 20 minutes
      Then the work of task 1 is delivered
