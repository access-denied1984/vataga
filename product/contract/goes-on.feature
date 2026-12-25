Feature: A task goes on by itself
  Nobody has to push a task that can go on: once what it waited for is there, it is in work again.

  Rule: A task starts by itself once its blocker has a pull request

    Scenario: The task starts on the pull request of its blocker
      Given task 2 waits for task 1, and the worker of task 1 is at work
      When the worker of task 1 finishes and task 1 opens its pull request
      Then within 5 minutes task 2 is in work, on top of the work of task 1
      And the owner was asked nothing

  Rule: A task that fails stops no other task

    @target @task-1529
    Scenario: The record of one task is damaged when the engine starts
      Given task 1 has been in work and its record on the disk is damaged
      And task 2 can be started
      When the engine starts again
      Then within 5 minutes task 2 is in work
      And task 1 is not worked on
      And the owner's inbox holds one notice that names task 1
