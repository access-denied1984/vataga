Feature: A task starts on the work of its blockers
  A task whose blockers have open pull requests starts on the one that already holds the others; when none holds the
  others, it waits. Once begun, it stays on that base while the pull request it is stacked on is open.

  Rule: A task starts on the blocker that holds the others

    @task-1129
    Scenario: A task with two blockers, one stacked on the other
      Given task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds the head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 starts on the branch of task 2

    @task-1129
    Scenario: Two blockers in an epic that stacks, one holding the other
      Given tasks 1, 2 and 3 are in epic 9, which stacks its tasks
      And task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds the head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 starts on the branch of task 2

  Rule: A task whose blockers do not hold each other waits

    @task-1129
    Scenario: Two blockers that hold nothing of each other
      Given task 3 is blocked by tasks 1 and 2
      And the pull requests of tasks 1 and 2 hold nothing of each other
      When the daemon reads task 3
      Then task 3 waits, blocked by tasks 1 and 2
      And no agent was started for task 3

    @task-1129
    Scenario: A blocker that holds an older head of the other does not hold it
      Given task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds an older head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 waits, blocked by tasks 1 and 2

  Rule: A begun task stays on the blocker it started on

    @task-1129
    Scenario: A new commit of another blocker does not move a begun task
      Given task 3 is blocked by tasks 1 and 2 and began on the branch of task 2
      And the pull request of task 3 is open on the branch of task 2
      When the pull request of task 1 gets a new commit that task 2 does not hold
      And the engine steps task 3
      Then the pull request of task 3 is still on the branch of task 2

    @task-1129
    Scenario: A begun task with no pull request yet opens it on the blocker it started on
      Given task 3 is blocked by tasks 1 and 2 and began on the branch of task 2
      And task 3 has no pull request yet
      When the pull request of task 1 gets a new commit that task 2 does not hold
      And the engine steps task 3 until it opens its pull request
      Then the pull request of task 3 is opened on the branch of task 2

  Rule: A begun task whose blocker's pull request is closed goes back to the target

    @target @task-1249
    Scenario: A begun task whose blocker's pull request is closed does not move to another blocker
      Given task 3 is blocked by tasks 1 and 2 and began on the branch of task 2
      And the pull request of task 2 is closed
      When the engine steps task 3
      Then task 3 is wanted on the target, blocked by tasks 1 and 2
