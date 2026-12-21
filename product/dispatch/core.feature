Feature: The core serves the repositories that are pulled
  The core is a process of its own beside the daemon. A repository whose settings say `core = "pull"` is stepped and
  read by the core alone; the daemon stays its front door until no repository is left to it
  (docs/adr/0015-work-is-pulled-under-a-lease.md).

  Rule: A repository is served by the core when its settings say so

    @target @task-core-serve
    Scenario: A pulled repository is stepped by the core and read by nobody else
      Given the repositories alpha and beta each have a queued task
      And the settings of alpha say core = "pull"
      When the daemon and the core each run for a while
      Then the core found and stepped task 1 of alpha
      And the daemon stepped task 1 of beta
      And the daemon made no request for alpha and stepped nothing of it

    @target @task-core-serve
    Scenario: A repository taken back from the core is served by the daemon from its journal
      Given task 1 of alpha was begun by the core and waits for its worker
      When the owner removes core = "pull" from the settings of alpha
      And the core and the daemon each run for a while
      Then the daemon steps task 1 of alpha from its journal
      And the core steps nothing of alpha

    @target @task-core-serve
    Scenario: A repository a runner is on for cannot be pulled before the leases of the hub
      Given the hub alpha and the runner beta are on for the repository app
      When the settings of app say core = "pull"
      Then they are refused with "repositories.app.core = \"pull\" needs the leases of the hub (docs/adr/0015-work-is-pulled-under-a-lease.md decision 10)"

    @target @task-core-serve
    Scenario: The daemon's death does not stop the runs of a pulled repository
      Given task 1 of the pulled repository alpha is in work and its worker runs
      When the daemon dies and nobody holds its lock for longer than daemon.orphan_grace
      Then the worker of task 1 still runs
      And the journal of task 1 holds no stop

    @target @task-core-serve
    Scenario: A pulled repository that is not handed over is refused
      Given the settings of alpha say core = "pull" and do not say engine = "new"
      When the settings are loaded
      Then they are refused with "repositories.alpha.core = \"pull\" needs repositories.alpha.engine = \"new\""

  Rule: The daemon is the front door of a pulled repository

    @target @task-intake-events
    Scenario: A webhook of a pulled repository reaching the daemon is an event of the core
      Given the settings of alpha say core = "pull"
      When a delivery "issues" of alpha for task 1 reaches the API of the daemon
      Then the API answers 204
      And the core's store holds a "hook" event of task 1 of alpha
      And the daemon made no request for alpha

    @target @task-core-door
    Scenario: The owner's answer to a task of a pulled repository steps it
      Given task 1 of the pulled repository alpha asks the owner
      When the owner answers it in the inbox
      Then the core's store holds an "answered" event of task 1
      And no wake file of task 1 is left
      And the core steps task 1 with the answer

    @target @task-core-door
    Scenario: The owner's stop of a task of a pulled repository stops its worker
      Given task 1 of the pulled repository alpha is in work and its worker runs
      When the owner stops task 1
      Then the core stops the worker of task 1
      And the journal of task 1 ends its round as stopped by the owner

    @target @task-core-door
    Scenario: A message to a task of a pulled repository is answered by the core
      Given task 1 of the pulled repository alpha is in work
      When the owner writes to the chat of task 1
      Then the core's store holds a "chat" event of task 1
      And the core sends the message to the chat's agent once

    @target @task-core-door
    Scenario: The queue shows a task of a pulled repository and why it waits
      Given task 1 of the pulled repository alpha is ready and no slot is free
      When the owner reads the queue
      Then it lists task 1 of alpha with its title
      And its hold is "ready since <time>: no free slot"

    @target @task-core-door
    Scenario: The core starts again on the code the daemon updated
      Given the core runs and a step of task 1 is in flight
      When the daemon updates the checkout to a new commit
      Then the core starts no new step
      And when the step of task 1 ends the core exits to start again on the new code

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
    Scenario: A task that waits for a later time is ready at that time
      Given the step of task 1 returns a wait that is due in 120 seconds
      When 119 seconds pass
      Then task 1 is not ready
      When 1 more second passes
      Then task 1 is ready

  Rule: A step that hangs holds its task and frees its slot

    @target @task-core-serve
    Scenario: A step that does not end is hung and the owner is told
      Given the repositories alpha and beta each have a queued task
      And queue.parallel is 1
      And the step of task 1 of alpha does not end
      When core.step_timeout passes
      Then the inbox holds the notice "step <node> of alpha#1 hung for 30 min"
      And task 1 of beta is stepped
      And no other executor takes task 1 of alpha
      When the step of task 1 of alpha ends
      Then its outcome is recorded and the notice is closed

  Rule: The core does the duties of the loop for its repositories

    @target @task-core-door
    Scenario: The safety sweep makes the begun tasks of a pulled repository ready
      Given tasks 1 and 2 of the pulled repository alpha are begun and wait
      When daemon.safety_interval passes
      Then tasks 1 and 2 are ready

    @target @task-core-door
    Scenario: The daemon's scrub keeps the runs of a pulled repository
      Given the worker of task 1 of the pulled repository alpha has finished and its result is not recorded yet
      When the daemon scrubs the leftovers of runs
      Then the run of the worker of task 1 is kept

    @target @task-core-door
    Scenario: An open write of a pulled repository is settled by the core
      Given a write of task 1 of the pulled repository alpha is open since its answer was lost
      When writes.recheck_after passes
      Then the core reads the outcome of the write
      And the write is settled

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
    Scenario: The exit code of a step's own command is its own
      Given the step of task 1 pushes its branch and the push fails
      When the core reaps the leaders of the runs meanwhile
      Then the step sees the push fail

    @target @task-core-runs
    Scenario: A run whose leader is gone with no end is found by the run check
      Given task 1 is in work and its worker runs
      When the leader of the worker is killed and leaves no exit code and no end mark
      And the run check comes
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again

  Rule: The core serves alone when no repository is left to the daemon

    @target @task-core-alone
    Scenario: The core answers the API, the bot and the chats when every repository is pulled
      Given every repository of the machine says core = "pull"
      When the machine's engine is installed and started
      Then the core answers the API, the bot and the chats

    @target @task-core-alone
    Scenario: The core updates its own code when it serves alone
      Given the core serves alone and a step of task 1 is in flight
      When the code of the engine moves
      Then the core updates the checkout after the step ends and exits to start again
      And it takes its leases back at once on the new code

    @target @task-core-alone
    Scenario: The core tends the machine when it serves alone
      Given the core serves alone
      And a stand is up that no round holds
      When the core's timed jobs run
      Then the stand is taken down
      And the local models and the leftovers of runs are tended as the daemon did

    @target @task-core-alone
    Scenario: No daemon loop is left
      Given every repository of the machine says core = "pull"
      When the machine's engine is installed
      Then only the unit of the core is written
      And the command that ran the daemon's loop is gone
