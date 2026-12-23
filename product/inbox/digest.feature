Feature: The digest
  What needs no answer now is told to the owner once a day
  (docs/adr/0021-the-scheme-says-what-a-failure-does.md, decisions 6 to 9).

  Rule: What the settings put into the digest sends no message of its own

    @target @task-digest
    Scenario: The filed tasks of a finding are told once a day
      Given the tasks of 5 findings were filed today
      When the time of the digest comes
      Then the owner's phone got 1 message, and it names the 5 findings

    @target @task-digest
    Scenario: A decision is sent at once
      Given the worker of task 1 asks a question of the kind "money"
      When the owner is notified
      Then the owner's phone got that question before the digest

    @target @task-digest
    Scenario: A day with nothing to tell sends nothing
      When the time of the digest comes
      Then the owner's phone got no message

  Rule: One cause that holds several tasks is told at once

    @target @task-digest
    Scenario: Three tasks held for one cause give one notice
      Given 3 tasks are held because the step "push" raised the same error
      When the owner is notified
      Then the owner's phone got 1 message, and it names the 3 tasks and the error

  Rule: The engine enters a finding for its own failure

    @target @task-repairs
    Scenario: Two tasks held by one error of the engine give one finding
      Given failures of the engine are entered in the repository "acme/engine"
      And 2 tasks are held because the step "push" raised the same error in the engine's code
      Then "acme/engine" has 1 finding, at the line of the engine that raised

    @target @task-repairs
    Scenario: A failure while a finding is looked into enters no finding
      Given failures of the engine are entered in the repository "acme/engine"
      And a finding is held because its step raised in the engine's code
      Then "acme/engine" has no new finding

    @target @task-repairs
    Scenario: The tasks of a repair join the queue where the settings say
      Given the queue takes tasks in the owner's order and repairs stand first
      When the finding of a failure of the engine files a task
      Then that task is the first of the queue

  Rule: Every approval of the owner has a setting

    @target @task-approvals
    Scenario Outline: The setting says whether a write waits for the owner
      Given the approval of "push target" is set to "<approval>"
      When the workflow comes to the step "push target"
      Then the inbox <holds> the approval of "push target"

      Examples:
        | approval | holds         |
        | owner    | holds         |
        | none     | does not hold |

    @target @task-approvals
    Scenario: An answer of a role is no approval
      Given the approval of "push target" is set to "owner"
      When a role answers yes to the approval of "push target"
      Then the target is not pushed
