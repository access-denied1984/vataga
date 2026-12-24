Feature: The core serves the repositories
  The core is the one process of the engine on a machine: it reads and steps every repository that is handed over to the engine, and
  answers the API, the bot and the chats. A repository is handed over with `engine = "new"`; nothing else chooses who serves it.

  Rule: The core serves every repository that is handed over

    @target @task-1298
    Scenario: A repository is served by the core with nothing said of it
      Given the repositories alpha and beta each have a queued task
      And alpha and beta are handed over and their settings do not say core
      When the core runs for a while
      Then the core found and stepped task 1 of alpha
      And the core found and stepped task 1 of beta

    @target @task-1298
    Scenario Outline: A key that went with the loop of the daemon is read and changes nothing
      Given the settings still say <key>
      When the core starts and later reads the settings again
      Then the settings load
      And the log of the core says once that <key> does nothing and can be removed

      Examples:
        | key                            |
        | repositories.alpha.core        |
        | daemon.orphan_grace            |

    @target @task-1298
    Scenario: A run goes on however long the core is gone
      Given task 1 is in work and its worker runs
      When the core is killed and none runs for 2 hours
      Then the worker of task 1 still runs
      When the worker ends and a new core starts
      Then the result of the worker of task 1 is recorded once
      And the journal of task 1 holds no stop

    @target @task-1298
    Scenario: The watcher an earlier release left stops no run
      Given the watcher of an earlier release still runs
      And task 1 is in work and its worker runs
      When the core starts and serves for longer than the watcher waited
      Then no watcher is left
      And the worker of task 1 still runs

  Rule: What the owner or a service says to a task is an event of the core

    @task-1295
    Scenario: A webhook reaching the API is an event of the core
      Given the core serves alpha
      When a delivery "issues" of alpha for task 1 reaches the API
      Then the API answers 204
      And the core's store holds a "hook" event of task 1 of alpha
      And the API made no request for alpha

    @task-1292
    Scenario: The owner's answer to a task steps it
      Given task 1 of the repository alpha asks the owner
      When the owner answers it in the inbox
      Then the core's store holds an "answered" event of task 1
      And no wake file of task 1 is left
      And the core steps task 1 with the answer

    @task-1292
    Scenario: The owner's stop of a task stops its worker
      Given task 1 of the repository alpha is in work and its worker runs
      When the owner stops task 1
      Then the core stops the worker of task 1
      And the journal of task 1 ends its round as stopped by the owner

    @task-1292
    Scenario: A message to a task is answered by the core
      Given task 1 of the repository alpha is in work
      When the owner writes to the chat of task 1
      Then the core's store holds a "chat" event of task 1
      And the core sends the message to the chat's agent once

    @task-1292
    Scenario: The queue shows a task and why it waits
      Given task 1 of the repository alpha is ready and no slot is free
      When the owner reads the queue
      Then it lists task 1 of alpha with its title
      And its hold is "ready since <time>: no free slot"

  Rule: A restart of the core stops nothing

    @task-1291
    Scenario: A worker goes on while the core is killed and started again
      Given task 1 is in work and its worker runs
      When the core is killed
      And a new core starts at once
      Then the worker of task 1 still runs
      And the new core holds the lease of task 1 without waiting for it to expire
      When the worker ends
      Then the result of the worker of task 1 is recorded once
      And the journal of task 1 holds no stop

    @task-1291
    Scenario: A core whose store is gone makes it again from the journals
      Given task 1 is in work and its worker has finished
      And task 2 has ended
      When the store of the core is removed
      And a new core starts
      Then task 1 is ready
      And task 2 is not ready
      And the result of the worker of task 1 is recorded

  Rule: An event makes a task ready once

    @task-1291
    Scenario: Events that come before the task is taken are one step
      Given task 1 is queued and no slot is free
      When three deliveries for task 1 come
      And a slot becomes free
      Then task 1 is stepped once

    @task-1291
    Scenario: A task that waits for a later time is ready at that time
      Given the step of task 1 returns a wait that is due in 120 seconds
      When 119 seconds pass
      Then task 1 is not ready
      When 1 more second passes
      Then task 1 is ready

  Rule: A step that hangs holds its task and frees its slot

    @task-1291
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

  Rule: The core does the duties of its repositories

    @task-1292
    Scenario: The safety sweep makes the begun tasks ready
      Given tasks 1 and 2 of the repository alpha are begun and wait
      When daemon.safety_interval passes
      Then tasks 1 and 2 are ready

    @task-1292
    Scenario: The scrub keeps a run whose result is not recorded yet
      Given the worker of task 1 of the repository alpha has finished and its result is not recorded yet
      When the leftovers of runs are scrubbed
      Then the run of the worker of task 1 is kept

    @task-1292
    Scenario: An open write is settled by the core
      Given a write of task 1 of the repository alpha is open since its answer was lost
      When writes.recheck_after passes
      Then the core reads the outcome of the write
      And the write is settled

  Rule: The end of a run is an event

    @task-1293
    Scenario: A worker that ends gets its next step at once
      Given task 1 is in work and its worker runs
      When the worker ends with "done"
      Then the step of task 1 that records the result starts within 2 seconds

    @task-1293
    Scenario: A finished check is no zombie after a settings change
      Given task 1 is in work and its check runs
      And the settings change, so the engine of the repository is made again
      When the check exits
      Then no process of the check is left as a zombie
      And the result of the check of task 1 is recorded

    @task-1293
    Scenario: The exit code of a step's own command is its own
      Given the step of task 1 pushes its branch and the push fails
      When the core reaps the leaders of the runs meanwhile
      Then the step sees the push fail

    @task-1293
    Scenario: A run whose leader is gone with no end is found by the run check
      Given task 1 is in work and its worker runs
      When the leader of the worker is killed and leaves no exit code
      And the run check comes
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again

  Rule: The core serves alone

    @target @task-1298
    Scenario: The core answers the API, the bot and the chats when every repository is pulled
      Given the machine serves the repositories alpha and beta
      When the machine's engine is installed and started
      Then the core answers the API, the bot and the chats

    @target @task-1298
    Scenario: The core updates its own code when it serves alone
      Given the core serves alone and a step of task 1 is in flight
      When the code of the engine moves
      Then the core updates the checkout after the step ends and exits to start again
      And it takes its leases back at once on the new code

    @target @task-1298
    Scenario: The core tends the machine when it serves alone
      Given the core serves alone
      And a stand is up that no round holds
      When the core's timed jobs run
      Then the stand is taken down
      And the local models and the leftovers of runs are tended as the daemon did

    @target @task-1298
    Scenario: No daemon loop is left
      Given the machine serves the repositories alpha and beta
      When the machine's engine is installed
      Then only the unit of the core is written
      And the command that ran the daemon's loop is gone

    @target @task-1298
    Scenario: An install takes away the unit of the daemon
      Given the machine has the unit of the daemon of an earlier release, enabled and running
      When the machine's engine is installed and started
      Then the unit of the daemon is stopped, disabled and removed
      And no run was stopped
