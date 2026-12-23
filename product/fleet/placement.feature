Feature: A machine takes its tasks
  A runner that is on for a repository takes its tasks from the hub under a lease when it may run the repository and can run the
  task; otherwise the task stays on the hub or says why it waits.

  Rule: A machine that is on for a repository takes its task itself

    @target @task-1297
    Scenario: Placement
      Given the hub and the runner beta are on for a repository
      And the settings of the repository say core = "pull"
      When a task of the repository is queued and only beta has a free slot
      Then beta takes the task under a lease
      And the hub sends beta no start
      And later wakes of the task are sent to beta as wakes
      And a repository only the hub is on for keeps its task on the hub
      And a runner with no model for a role is named as the reason the task waits

    @target @task-1297
    Scenario: A repository that is not pulled has no runner
      Given the hub's settings have the runner beta on for the repository app
      And they do not say core = "pull" for app
      When the hub loads its settings
      Then they are refused with "repositories.app.on: a runner takes tasks only of a repository that says core = \"pull\""

    @target @task-1297
    Scenario: A task cannot be moved to another machine by hand
      Given the hub and the runner beta are on for a repository
      And beta holds the lease of a task
      When the owner runs "vataga machine move" for the task
      Then there is no such command
      And beta still holds the lease of the task

  Rule: The hub keeps a task for the machine of `prefer`

    @target @task-1297
    Scenario: The hub refuses another machine while the preferred one is free
      Given the hub and the runner beta are on for a pulled repository that prefers beta
      And beta has a free slot
      When a task of the repository is queued and the hub's executor asks for work first
      Then the hub's executor is given nothing
      And beta takes the task under a lease when it asks

    @target @task-1297
    Scenario Outline: A preferred machine that cannot take the task does not hold it
      Given the hub and the runner beta are on for a pulled repository that prefers beta
      And beta <cannot>
      When a task of the repository is queued and the hub's executor asks for work
      Then the hub's executor takes the task under a lease

      Examples:
        | cannot                |
        | has no free slot      |
        | cannot reach the hub  |
