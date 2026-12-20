Feature: The hub sends a task to a machine
  A hub sends a task to a runner when the runner may run the repository and can run the task; otherwise it keeps the task or says why it waits.

  Rule: The hub sends a task to a machine on for the repository

    Scenario: Placement
      Given the hub and the runner beta are on for a repository
      When a task of the repository is queued
      Then the hub sends beta one start with the lease of the task
      And later wakes of the task are sent to beta as wakes
      And a repository only the hub is on for keeps its task on the hub
      And a runner with no model for a role is named as the reason the task waits
