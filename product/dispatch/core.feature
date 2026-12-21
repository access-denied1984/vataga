Feature: The core serves the repositories that are pulled
  The core is a process of its own beside the daemon. A repository whose settings say `core = "pull"` is served by the
  core alone; the others by the daemon, until none is left to it (docs/adr/0015-work-is-pulled-under-a-lease.md).

  Rule: A repository is served by the core when its settings say so

    @target @task-core-serve
    Scenario: A pulled repository is stepped by the core and read by nobody else
      Given the repositories alpha and beta each have a queued task
      And the settings of alpha say core = "pull"
      When the daemon and the core each run for a while
      Then the core stepped task 1 of alpha
      And the daemon stepped task 1 of beta
      And the daemon made no request for alpha and stepped nothing of it

    @target @task-core-serve
    Scenario: A repository taken back from the core is served by the daemon from its journal
      Given task 1 of alpha was begun by the core and waits for its worker
      When the owner removes core = "pull" from the settings of alpha
      And the core and the daemon each run for a while
      Then the daemon steps task 1 of alpha from its journal
      And the core steps nothing of alpha

    @target @task-intake-events
    Scenario: A webhook of a pulled repository reaching the daemon is an event of the core
      Given the settings of alpha say core = "pull"
      When a delivery "issues" of alpha for task 1 reaches the API of the daemon
      Then the API answers 204
      And the core's store holds a "hook" event of task 1 of alpha
      And the daemon made no request for alpha

  Rule: A restart of the core stops nothing

    @target @task-core-serve
    Scenario: A worker goes on while the core is killed and started again
      Given task 1 is in work and its worker runs
      When the core is killed
      And a new core starts at once
      Then the worker of task 1 still runs
      And the new core holds the lease of task 1 without waiting for it to expire
      When the worker ends
      Then the result of the worker of task 1 is recorded once
      And the journal of task 1 holds no stop

    @target @task-core-serve
    Scenario: A core whose store is gone makes it again from the journals
      Given task 1 is in work and its worker has finished
      And task 2 has ended
      When the store of the core is removed
      And a new core starts
      Then task 1 is ready
      And task 2 is not ready
      And the result of the worker of task 1 is recorded

  Rule: An event makes a task ready once

    @target @task-core-serve
    Scenario: Events that come before the task is taken are one step
      Given task 1 is queued and no slot is free
      When three deliveries for task 1 come
      And a slot becomes free
      Then task 1 is stepped once

    @target @task-core-serve
    Scenario: A step that does not end holds only its own slot
      Given the repositories alpha and beta each have a queued task
      And the step of task 1 of alpha does not end
      When the core runs for a while
      Then task 1 of beta was stepped
      And the log names the step of task 1 of alpha as slow after core.step_timeout
      And the lease of task 1 of alpha is still renewed

    @target @task-core-serve
    Scenario: A task that waits for a later time is ready at that time
      Given the step of task 1 returns a wait that retries in 120 seconds
      When 119 seconds pass
      Then task 1 is not ready
      When 1 more second passes
      Then task 1 is ready

  Rule: The end of a run is an event

    @target @task-core-runs
    Scenario: A worker that ends gets its next step at once
      Given task 1 is in work and its worker runs
      When the worker ends with "done"
      Then the step of task 1 that records the result starts within 2 seconds

    @target @task-core-runs
    Scenario: A finished check is no zombie after a settings change
      Given task 1 is in work and its check runs
      And the settings change, so the engine of the repository is made again
      When the check exits
      Then no process of the check is left as a zombie
      And the result of the check of task 1 is recorded

    @target @task-core-runs
    Scenario: A run whose leader is gone with no end is found by the run check
      Given task 1 is in work and its worker runs
      When the leader of the worker is killed and leaves no exit code and no end mark
      And the run check comes
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again

  Rule: The core serves alone when no repository is left to the daemon

    @target @task-core-alone
    Scenario: A machine whose repositories are all pulled runs no daemon loop
      Given every repository of the machine says core = "pull"
      When the machine's engine is installed and started
      Then the core answers the API, the bot and the chats
      And no daemon loop runs
      And a move of the code updates the core, which takes its leases back at once
