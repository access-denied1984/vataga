Feature: How many commands run at once
  A command run is a process the engine starts for a task from a repository's command: the action `setup`, the action
  `checks` (the `check` command) and a scheme's `command` node. It holds no slot of `queue.parallel`, which counts the
  agents. Five tasks that reached their checks together ran five test runs at once on a machine of 24 cores. Two settings of
  the machine bound them: `queue.commands_parallel`, how many command runs go at once on the machine, and
  `queue.commands_max_load`, the load of the machine past which no new one starts. A stand's `up` and `down` are not
  counted: `stands.<s>.slots` bounds them. A command run that may not start is not started and not journalled as started:
  its step waits, and the agents go on.

  Rule: No more command runs go at once than `queue.commands_parallel`

    @target @task-commands-at-once
    Scenario: A third check waits while two run
      Given the machine's queue.commands_parallel is 2
      And the checks of task 1 and task 2 run
      When the engine steps task 3 to its checks
      Then the checks of task 3 do not start
      And task 3 waits with "command runs: 2 of 2 running"
      And the journal of task 3 has no started checks

    @target @task-commands-at-once
    Scenario: Tasks woken together do not start more checks than the bound
      Given the machine's queue.commands_parallel is 2
      And task 1, task 2, task 3, task 4 and task 5 are at their checks
      When the engine steps the five tasks at once
      Then the checks of two tasks start
      And the other three wait for a command run

    @target @task-commands-at-once
    Scenario: A waiting check starts when a running one ends, without waiting for a poll
      Given the machine's queue.commands_parallel is 2 and daemon.poll_interval is 3600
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
    Scenario: A command node counts as a command run
      Given the machine's queue.commands_parallel is 1
      And the checks of task 1 run
      When the engine steps task 2 to a command node
      Then the command of task 2 does not start

    @target @task-commands-at-once
    Scenario: Zero is no bound
      Given the machine's queue.commands_parallel is 0
      And the checks of task 1, task 2 and task 3 run
      When the engine steps task 4 to its checks
      Then the checks of task 4 start

    @target @task-commands-at-once
    Scenario: A waiting command run holds no agent back
      Given the machine's queue.parallel is 1 and queue.commands_parallel is 1
      And the checks of task 1 run and task 3 waits for a command run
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
      And task 2 waits with "command runs: the machine's load is past 0.8 per core"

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

  Rule: The bounds are the machine's own

    @target @task-commands-at-once
    Scenario: The settings repository cannot set the bounds
      When the settings repository sets queue.commands_parallel
      Then the settings are refused, naming queue.commands_parallel as a key of the machine's engine.toml

    @target @task-commands-at-once
    Scenario: A hub does not send its bounds to a runner
      Given a hub machine "alpha" whose queue.commands_parallel is 4 and a runner "beta"
      When "alpha" sends its settings to "beta"
      Then the queue.commands_parallel of "beta" is its own
