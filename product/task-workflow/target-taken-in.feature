Feature: The target is taken in once
  A task does not follow its target while it is worked and reviewed. When the review and the rules passed, the target is
  merged into the task's branch once, before the checks. It is merged in again only when the merge of the task finds that
  the target has moved since.

  Rule: The target is taken in after the review and before the checks

    @target @task-base-once
    Scenario: A target that moves while a task is worked and reviewed is taken in once
      Given task 1 is in a real git repository
      And the target moves while the worker of task 1 runs
      And the target moves while the reviewer of task 1 runs
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time
      And the reviewer of task 1 was run 1 time
      And the branch of task 1 was pushed 2 times
      And the checks of task 1 passed on a head that holds the target
      And the pull request of task 1 says "go" of its review

    @target @task-base-once
    Scenario: A target that moves while the checks of a task run changes nothing
      Given task 1 is in a real git repository
      And task 1 waits for its checks
      When the target moves
      And the engine steps task 1 until it waits
      Then the branch of task 1 was pushed 1 time

    @target @task-base-once
    Scenario: A task merged locally takes its target in the same way
      Given task 1 is in a real git repository, in the workflow "task local"
      And the target moves while the reviewer of task 1 runs
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 1 time
      And the checks of task 1 passed on a head that holds the target

    @target @task-base-once
    Scenario: A conflict goes to the worker, however often the worker was run before
      Given task 1 is in a real git repository
      And the target and task 1 change the same line
      And the reviewer sends task 1 back 2 times
      And the target moves while the last of 3 reviews of task 1 runs
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 4 times
      And the last review of task 1 is of a head that holds the target

  Rule: When the target has moved at the merge, the checks run again and the review does not

    @target @task-base-once
    Scenario: A target that moved during the checks is taken in before the merge
      Given task 1 is in a real git repository, which merges without the owner
      And task 1 waits for its checks
      When the target moves
      And the checks of task 1 end green
      And the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the worker of task 1 was run 1 time
      And the reviewer of task 1 was run 1 time
      And the branch of task 1 was pushed 2 times
      And the checks of task 1 passed on 2 heads

    @target @task-push-refused
    Scenario: A target that refuses the merge has not moved
      Given task 1 is in a real git repository, which merges without the owner by its own push
      And the remote refuses every push to the target
      When the engine steps task 1 until it waits
      Then the inbox holds a question about the merge of task 1

  Rule: A new head waits for its checks

    @target @task-checks-appear
    Scenario: A code host that shows no checks yet is asked again
      Given task 1 is in a real git repository
      And the code host shows no checks for a head just pushed
      When the engine steps task 1 until it waits
      Then the inbox holds no question about the checks of task 1
      And task 1 goes on to its pull request once its checks appear and pass

    @task-checks-appear
    Scenario: A code host that never shows checks is asked about
      Given task 1 is in a real git repository
      And the code host shows no checks for a head just pushed
      When the engine steps task 1 until it waits
      And two minutes pass
      And the engine steps task 1 until it waits
      Then the inbox holds a question about the checks of task 1

    @target @task-base-once
    Scenario: A pull request that shows the pushed head late is waited for
      Given task 1 is in a real git repository, which merges without the owner
      And task 1 waits for its checks
      And the pull request of task 1 shows a pushed head a minute late
      When the target moves
      And the checks of task 1 end green
      And the engine steps task 1 until it waits
      And a minute passes
      And the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the reviewer of task 1 was run 1 time
      And the branch of task 1 was pushed 2 times

    @target @task-base-once
    Scenario: A pull request that does not show the pushed head is asked about
      Given task 1 is in a real git repository, which merges without the owner
      And task 1 waits for its checks
      And the pull request of task 1 never shows a pushed head
      When the target moves
      And the checks of task 1 end green
      And the engine steps task 1 until it waits
      And two minutes pass
      And the engine steps task 1 until it waits
      Then the inbox holds a question about the pushed head of task 1
      And the worker of task 1 was run 1 time
