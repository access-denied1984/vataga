Feature: How many commands run at once
  A command run is a run of a repository's command the engine starts for a task: its `setup` and its `check` (and any later
  command step). It runs as a process of its own and holds no slot of `queue.parallel`, which counts the agents. Five tasks
  that reached their checks together ran five test runs at once on a machine of 24 cores. Two settings of the machine
  bound them: `queue.commands_parallel`, how many command runs go at once, and `queue.commands_max_load`, the load of the
  machine past which no new one starts. A command run that may not start waits, and its task waits with it; the agents
  are not held by it.

  Rule: No more command runs go at once than `queue.commands_parallel`

    @target @task-commands-at-once
    Scenario: A third check waits while two run
      Given the machine's queue.commands_parallel is 2
      And the checks of task 1 and task 2 run
      When the engine steps task 3 to its checks
      Then the checks of task 3 do not start
      And task 3 waits with "command runs: 2 of 2 running"

    @target @task-commands-at-once
    Scenario: A waiting check starts when a running one ends
      Given the machine's queue.commands_parallel is 2
      And the checks of task 1 and task 2 run and task 3 waits for a command run
      When the checks of task 1 end
      Then the checks of task 3 start

    @target @task-commands-at-once
    Scenario: A setup counts as a command run
      Given the machine's queue.commands_parallel is 1
      And the setup of task 1 runs
      When the engine steps task 2 to its checks
      Then the checks of task 2 do not start

    @target @task-commands-at-once
    Scenario: Zero is no bound
      Given the machine's queue.commands_parallel is 0
      And the checks of task 1, task 2 and task 3 run
      When the engine steps task 4 to its checks
      Then the checks of task 4 start

    @target @task-commands-at-once
    Scenario: A waiting command run holds no agent back
      Given the machine's queue.parallel is 1 and queue.commands_parallel is 1
      And the checks of task 1 run
      When the engine steps task 2, whose next step is its worker
      Then the worker of task 2 starts

  Rule: No new command run starts while the machine's load is past `queue.commands_max_load`

    @target @task-commands-at-once
    Scenario: A check waits while the machine is busy
      Given the machine's queue.commands_max_load is 0.8
      And the machine has 24 cores and a load of 22 over the last minute
      And the checks of task 1 run
      When the engine steps task 2 to its checks
      Then the checks of task 2 do not start
      And task 2 waits with "command runs: the load 0.92 per core is past 0.8"

    @target @task-commands-at-once
    Scenario: One command run always may go, so a busy machine does not stop the queue
      Given the machine's queue.commands_max_load is 0.8
      And the machine has 24 cores and a load of 22 over the last minute
      And no command run goes
      When the engine steps task 1 to its checks
      Then the checks of task 1 start

    @target @task-commands-at-once
    Scenario: Zero is no bound on the load
      Given the machine's queue.commands_max_load is 0
      And the machine has 24 cores and a load of 30 over the last minute
      And the checks of task 1 run
      When the engine steps task 2 to its checks
      Then the checks of task 2 start

  Rule: The bounds are the machine's

    @target @task-commands-at-once
    Scenario: A repository cannot set the bounds
      When a repository's settings set queue.commands_parallel
      Then the settings are refused, naming queue.commands_parallel as a key of the machine
