Feature: An update of the daemon
  The daemon runs the code of its checkout and starts again on new code. A run is not the daemon's: it goes on
  while the daemon is replaced, and the new daemon takes it over.

  Rule: An update does not wait for a run

    @target @task-daemon-1
    Scenario: A running worker does not hold the update
      Given task 1 is in work and its worker runs
      When the code of the daemon moves
      And the daemon takes a tick
      Then the daemon exits to start again on the new code
      And the worker of task 1 still runs

    @target @task-daemon-1
    Scenario: A chat turn in flight does not hold the update, and the next daemon records its reply
      Given the owner's message to task 1 is being answered by a chat turn
      When the code of the daemon moves
      And the daemon takes a tick
      Then the daemon exits to start again on the new code
      When the chat turn ends and a new daemon starts
      Then the reply of the turn is recorded once
      And the message was sent once

  Rule: An update holds the repositories only while a step is in flight

    @target @task-daemon-1
    Scenario: The update waits for a step in flight and starts no new run meanwhile
      Given the repositories alpha and beta each have a task whose next step starts a worker
      And the worker of task 2 of beta has finished
      And a step of task 1 of alpha is in flight
      When the code of the daemon moves
      Then no worker is started in alpha or in beta
      And the result of the worker of task 2 of beta is recorded
      When the step of task 1 of alpha ends
      Then the daemon exits to start again on the new code

    @target @task-daemon-1
    Scenario: A step that does not end in time does not hold the update
      Given a step of task 1 is in flight and does not end
      When the code of the daemon moves
      And daemon.update_wait seconds pass
      Then the daemon exits to start again on the new code

  Rule: A daemon takes over the runs of the daemon before it

    @target @task-daemon-2
    Scenario: The state of a run written by the release before is read by this release
      Given the state folder of a running agent written by the release before this one, with no format
      When this release reads it
      Then it finds the handle, the folder and the state of the run

    @target @task-daemon-2
    Scenario: A task whose run was written by a newer release waits and nothing else is started in its worktree
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      When the daemon steps task 1 until it waits
      Then no second worker was started for task 1
      And task 1 waits because a newer release started its run
      And the inbox holds one notice that names the run

  Rule: After a start the results of finished runs are recorded first, before the queue is read

    @target @task-daemon-3
    Scenario: A finished worker is recorded before the queue is read
      Given the worker of task 1 finished while the daemon was gone
      And the tracker answers the queue slowly
      When a new daemon starts
      Then the result of the worker of task 1 is recorded before the queue of the tracker is read
      And no new run was started before the queue was read

    @target @task-daemon-3
    Scenario: More finished runs than free slots are all recorded before the queue is read
      Given only two steps may run at a time
      And the workers of tasks 1, 2, 3 and 4 finished while the daemon was gone
      And the tracker answers the queue slowly
      When a new daemon starts
      Then the results of the workers of tasks 1, 2, 3 and 4 are recorded before the queue of the tracker is read

    @target @task-daemon-3
    Scenario: A task with work steps before the tasks that wait for the owner
      Given tasks 3 and 4 wait for the owner and the worker of task 1 has finished
      And only one step may run at a time
      When the daemon dispatches
      Then the first step is a step of task 1
      And the steps of tasks 3 and 4 come last

  Rule: A stop of the daemon ends within its time

    @target @task-daemon-7
    Scenario: A stopping daemon waits for a step in flight no longer than daemon.stop_wait
      Given task 1 is in work and its worker runs
      And a step of task 2 is in flight and does not end
      When the daemon is told to stop
      And daemon.stop_wait seconds pass
      Then the daemon has exited
      And the worker of task 1 still runs

    @target @task-daemon-7
    Scenario: The unit the engine installs gives the daemon its stop time and outlives a killed agent
      Given daemon.stop_wait is 120
      When the engine writes the unit of its daemon
      Then the unit holds "TimeoutStopSec=150" and "OOMPolicy=continue"
      And it still holds "KillMode=process"
