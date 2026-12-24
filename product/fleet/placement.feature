Feature: A machine takes its tasks
  A runner that is on for a repository takes its tasks from the hub under a lease when it may run the repository and can run the
  task; otherwise the task stays on the hub or says why it waits.

  Rule: A machine that is on for a repository takes its task itself

    @task-1297
    Scenario: Placement
      Given the hub and the runner beta are on for a repository
      When a task of the repository is queued and only beta has a free slot
      Then beta takes the task under a lease
      And the hub sends beta no start
      And later wakes of the task are sent to beta as wakes
      And a repository only the hub is on for keeps its task on the hub
      And a runner with no model for a role is named as the reason the task waits

    @target @task-1298
    Scenario: A runner takes the tasks of a repository whose settings do not say core
      Given the hub and the runner beta are on for the repository app, whose settings do not say core
      When the hub loads its settings
      Then the settings load
      When task 1 of app is ready and only beta has a free slot
      Then beta holds the lease of task 1 and steps it
      And a write of beta for task 1 is admitted

    @task-1297
    Scenario: A task cannot be moved to another machine by hand
      Given the hub and the runner beta are on for a repository
      And beta holds the lease of a task
      When the owner runs "vataga machine move" for the task
      Then there is no such command
      And beta still holds the lease of the task

  Rule: The hub keeps a task for the machine of `prefer`

    @task-1297
    Scenario: The hub refuses another machine while the preferred one is free
      Given the hub and the runner beta are on for a repository that prefers beta
      And beta has a free slot
      When a task of the repository is queued and the hub's executor asks for work first
      Then the hub's executor is given nothing
      And beta takes the task under a lease when it asks

    @task-1297
    Scenario Outline: A preferred machine that cannot take the task does not hold it
      Given the hub and the runner beta are on for a repository that prefers beta
      And beta <cannot>
      When a task of the repository is queued and the hub's executor asks for work
      Then the hub's executor takes the task under a lease

      Examples:
        | cannot                |
        | has no free slot      |
        | cannot reach the hub  |
