Feature: A task starts on the work of its blockers
  A task whose blockers have open pull requests starts on the one that already holds the others; when none holds the
  others, it waits.

  Rule: A task starts on the blocker that holds the others

    @target @task-stack-2
    Scenario: A task with two blockers, one stacked on the other
      Given task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds the head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 starts on the branch of task 2

    @target @task-stack-2
    Scenario: Two blockers in an epic that stacks, one holding the other
      Given tasks 1, 2 and 3 are in epic 9, which stacks its tasks
      And task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds the head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 starts on the branch of task 2

  Rule: A task whose blockers do not hold each other waits

    @target @task-stack-2
    Scenario: Two blockers that hold nothing of each other
      Given task 3 is blocked by tasks 1 and 2
      And the pull requests of tasks 1 and 2 hold nothing of each other
      When the daemon reads task 3
      Then task 3 waits, blocked by tasks 1 and 2
      And no agent was started for task 3

    @target @task-stack-2
    Scenario: A blocker that holds an older head of the other does not hold it
      Given task 3 is blocked by tasks 1 and 2
      And the pull request of task 2 holds an older head of the pull request of task 1
      When the daemon reads task 3
      Then task 3 waits, blocked by tasks 1 and 2

  Rule: A part of a split can wait for an open task

    @target @task-stack-3
    Scenario: A part names an open task it depends on
      Given task 5 is open in epic 9
      And the splitter of task 1 in epic 9 gives two parts, the first after task 5
      When the engine splits task 1
      Then the first part is blocked by task 5 in the tracker

    @target @task-stack-3
    Scenario: A part that names a task the splitter was not shown is refused
      Given task 7 is open outside epic 9
      And the splitter of task 1 in epic 9 gives two parts, the first after task 7
      When the engine splits task 1
      Then the splitter is run again with the problem that task 7 is not an open task it was shown
