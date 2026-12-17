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

  Rule: An update holds the repositories only while a step is in flight

    @target @task-daemon-1
    Scenario: The update waits for a step in flight and starts no other step
      Given the repositories alpha and beta each have a task in work
      And a step of task 1 of alpha is in flight
      When the code of the daemon moves
      Then no step starts in alpha or in beta
      When the step of task 1 of alpha ends
      Then the daemon exits to start again on the new code

    @target @task-daemon-1
    Scenario: A step that does not end in time does not hold the update
      Given a step of task 1 is in flight and does not end
      When the code of the daemon moves
      And daemon.update_wait seconds pass
      Then the daemon exits to start again on the new code

    @target @task-daemon-1
    Scenario: A check past its timeout is killed while no update is due
      Given task 1 is in work and its check runs longer than its timeout
      When the daemon takes a tick
      Then the check of task 1 is killed
      And the result of the check of task 1 is recorded as failed

  Rule: A daemon takes over the runs of the daemon before it

    @target @task-daemon-2
    Scenario: The daemon after an update records the result of a worker the daemon before it started
      Given task 1 is in work and its worker runs
      And the daemon exits for an update and a new daemon starts
      When the worker of task 1 finishes
      Then the new daemon records the result of the worker in the journal of task 1
      And no second worker was started for task 1

    @target @task-daemon-2
    Scenario: The state of a run written by the release before is read by this release
      Given the state folder of a running agent written by the release before this one
      When this release reads it
      Then it finds the handle, the folder and the state of the run

    @target @task-daemon-2
    Scenario: The state of a run written by a newer release is left alone
      Given the state folder of a running agent whose format is newer than this release knows
      When this release reads it
      Then it does not take the run over and names it in the log

  Rule: After a start the tasks with work step first, before anything is read

    @target @task-daemon-3
    Scenario: A finished worker is stepped before the tasks that wait for the owner
      Given tasks 3 and 4 wait for the owner and the worker of task 1 finished while the daemon was gone
      And only one step may run at a time
      When a new daemon starts
      Then the first step is a step of task 1
      And the steps of tasks 3 and 4 come last

    @target @task-daemon-3
    Scenario: Steps begin before the tracker is read
      Given the worker of task 1 finished while the daemon was gone
      And the tracker answers slowly
      When a new daemon starts
      Then task 1 is stepped before the tracker is read

  Rule: A stop of the daemon ends within its time

    @target @task-daemon-7
    Scenario: A stopping daemon waits for a step in flight no longer than daemon.stop_wait
      Given a step of task 1 is in flight and does not end
      When the daemon is told to stop
      And daemon.stop_wait seconds pass
      Then the daemon has exited
      And the worker of task 1 still runs

    @target @task-daemon-7
    Scenario: The unit the engine installs stops in time and outlives a killed agent
      When the engine writes the unit of its daemon
      Then the unit holds "TimeoutStopSec=90" and "OOMPolicy=continue"
      And it still holds "KillMode=process"
