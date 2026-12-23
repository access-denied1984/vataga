Feature: A branch is pushed after its review
  The work of a task stays on the machine until its review passed. After a conflict only the resolution is reviewed
  (docs/adr/0023-a-branch-is-pushed-after-its-review.md).

  Rule: Nothing is pushed before the review passed

    @target @task-pushed
    Scenario: A task the reviewer sends back is pushed once
      Given task 1 is in a real git repository
      And the reviewer sends task 1 back 2 times
      When the engine steps task 1 until it waits
      Then the branch of task 1 was pushed 1 time
      And the checks of task 1 passed on a head that holds the target

    @target @task-pushed
    Scenario: The branch is not on the remote while the task is reviewed
      Given task 1 is in a real git repository
      When the reviewer of task 1 runs
      Then the remote has no branch of task 1

  Rule: After a conflict only its resolution is reviewed

    @target @task-resolution
    Scenario: The reviewer is given the resolution and not the task
      Given task 1 is in a real git repository
      And the target and task 1 change the same line
      And the target moves while the reviewer of task 1 runs
      When the engine steps task 1 until it waits
      Then the last review of task 1 was given only what the worker made of the conflict

    @target @task-resolution
    Scenario: A resolution that lost a change of the target goes back to the worker
      Given the worker of task 1 resolved a conflict and dropped the line of the target
      When the reviewer says "no_go" to the resolution
      Then the worker of task 1 is run again
      And nothing was pushed

    @target @task-resolution
    Scenario: A repository can go to the checks without that review
      Given the settings of the repository switch the review of a resolution off
      And the worker of task 1 resolved a conflict
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 1 time
      And the checks of task 1 passed on a head that holds the target

    @target @task-resolution
    Scenario: The owner's yes does not cover a resolution made after it
      Given the owner said yes to the merge of task 1
      And the worker of task 1 resolved a conflict since
      When the engine steps task 1 until it waits
      Then the owner was asked for the merge of task 1 2 times
