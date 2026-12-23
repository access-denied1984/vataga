Feature: The digest
  What needs no answer is told to the owner at the times the settings name
  (docs/adr/0022-what-the-owner-is-told-and-what-waits-for-his-yes.md).

  Rule: What the settings put into the digest sends no message of its own

    @target @task-digest
    Scenario: The filed tasks of findings are one message
      Given the tasks of 5 findings were filed today
      When the time of the digest comes
      Then the owner's phone got 1 message, and it names the 5 findings

    @target @task-digest
    Scenario: A decision is sent at once
      Given the worker of task 1 asks a question of the kind "money"
      When the owner is notified
      Then the owner's phone got that question before the digest

    @target @task-digest
    Scenario: The digest is sent at each time the settings name
      Given the digest is sent at "09:00" and "18:00"
      And the tasks of a finding were filed at 08:00 and those of another at 12:00
      When the day ends
      Then the owner's phone got 2 messages, and each names one finding

    @target @task-digest
    Scenario: An empty digest list sends each notice by itself
      Given the settings put nothing into the digest
      When the tasks of 2 findings are filed
      Then the owner's phone got 2 messages before the time of the digest

    @target @task-digest
    Scenario: A digest with nothing to tell is not sent
      When the time of the digest comes
      Then the owner's phone got no message

  Rule: One cause that stops several tasks is told at once

    @target @task-digest
    Scenario: Three tasks that wait for one cause give one notice
      Given 3 tasks wait for repair because the step "push" raised the same error
      When the owner is notified
      Then the owner's phone got 1 message at once, and it names the 3 tasks and the error

    @target @task-digest
    Scenario: A task that waits alone is told in the digest
      Given task 1 waits for repair
      Then the owner's phone got no message before the time of the digest
      And the digest names task 1

    @target @task-digest
    Scenario: A try that fails again tells nothing new
      Given 3 tasks wait for repair because the step "push" raised the same error
      And the owner was told of it
      When each of them was tried again and failed
      Then the owner's phone got no other message

  Rule: The engine enters a finding for its own failure

    @target @task-repairs
    Scenario: Two tasks stopped by one error of the engine give one finding
      Given failures of the engine are entered in the repository "acme/engine"
      And 2 tasks wait for repair because the step "push" raised the same error in the engine's code
      Then "acme/engine" has 1 finding, at the line of the engine that raised

    @target @task-repairs
    Scenario: Two failed git commands of different steps are two causes
      Given failures of the engine are entered in the repository "acme/engine"
      And task 1 waits for repair because git failed in "push", and task 2 because git failed in "merge base"
      Then "acme/engine" has 2 findings

    @target @task-repairs
    Scenario: Without a repository for repairs nothing is entered
      Given a task waits for repair because the step "push" raised in the engine's code
      Then no repository has a new finding

    @target @task-repairs
    Scenario: A failure while a finding is looked into enters no finding
      Given failures of the engine are entered in the repository "acme/engine"
      And a finding waits for repair because its step raised in the engine's code
      Then "acme/engine" has no new finding

    @target @task-repairs
    Scenario Outline: The tasks of a repair join the queue where the settings say
      Given the queue takes tasks in the owner's order and repairs stand "<place>"
      When the finding of a failure of the engine files a task
      Then that task is <where>
      And the owner's order in the settings is as he wrote it

      Examples:
        | place | where                 |
        | first | the first of the queue |
        | last  | the last of the queue  |
        | none  | not in the queue       |

  Rule: Every approval of the owner has a setting

    @target @task-approvals
    Scenario Outline: The setting says whether a write waits for the owner
      Given the approval of "<write>" is set to "<approval>"
      When the workflow comes to the step "<write>"
      Then the inbox <holds> the approval of "<write>"

      Examples:
        | write            | approval | holds         |
        | push target      | owner    | holds         |
        | push target      | none     | does not hold |
        | reply in threads | owner    | holds         |
        | reply in threads | none     | does not hold |

    @target @task-approvals
    Scenario: An answer of a role is no approval
      Given the approval of "push target" is set to "owner"
      When a role answers yes to the approval of "push target"
      Then the target is not pushed
