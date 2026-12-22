Feature: An update of the daemon
  The daemon runs the code of its checkout and starts again on new code. A run is not the daemon's: it goes on
  while the daemon is replaced, and the new daemon takes it over.

  Rule: An update does not wait for a run

    @task-1121
    Scenario: A running worker does not hold the update
      Given task 1 is in work and its worker runs
      When the code of the daemon moves
      And the daemon takes a tick
      Then the daemon exits to start again on the new code
      And the worker of task 1 still runs

    @task-1121
    Scenario: A chat turn in flight does not hold the update, and the next daemon records its reply
      Given the owner's message to task 1 is being answered by a chat turn
      When the code of the daemon moves
      And the daemon takes a tick
      Then the daemon exits to start again on the new code
      When the chat turn ends and a new daemon starts
      Then the reply of the turn is recorded once
      And the message was sent once

  Rule: An update holds the repositories only while a step is in flight

    @task-1121
    Scenario: The update waits for a step in flight and starts no new run meanwhile
      Given the repositories alpha and beta each have a task whose next step starts a worker
      And the worker of task 2 of beta has finished
      And a step of task 1 of alpha is in flight
      When the code of the daemon moves
      Then no worker is started in alpha or in beta
      And the result of the worker of task 2 of beta is recorded
      When the step of task 1 of alpha ends
      Then the daemon exits to start again on the new code

    @task-1121
    Scenario: A step that does not end in time does not hold the update
      Given a step of task 1 is in flight and does not end
      When the code of the daemon moves
      And daemon.update_wait seconds pass
      Then the daemon exits to start again on the new code

  Rule: A daemon takes over the runs of the daemon before it

    @task-1122
    Scenario: The state of a run written by the release before is read by this release
      Given the state folder of a running agent written by the release before this one, with no format
      When this release reads it
      Then it finds the handle, the folder and the state of the run

    @task-1122
    Scenario: A task whose run was written by a newer release waits and nothing else is started in its worktree
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      When the daemon steps task 1 until it waits
      Then no second worker was started for task 1
      And task 1 waits because a newer release started its run
      And the inbox holds one notice that names the run

  Rule: Each notice of the daemon is listed and closed on its own

    @target @task-1240
    Scenario Outline: A refused update and the runs of a newer release are two notices
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of <first> and then the notice of <second>
      Then the inbox shows the notice of a refused update and the notice of newer runs
      And each notice of the daemon carries a token of its own

      Examples:
        | first            | second           |
        | a refused update | newer runs       |
        | newer runs       | a refused update |

    @target @task-1240
    Scenario Outline: An update that goes through closes only its notice
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of <first> and then the notice of <second>
      When the update of the daemon goes through
      Then the inbox shows only the notice of newer runs
      When no task waits on a run of a newer release any more
      Then the inbox shows no notice of the daemon

      Examples:
        | first            | second           |
        | a refused update | newer runs       |
        | newer runs       | a refused update |

    @task-1240
    Scenario Outline: The end of the newer runs closes only their notice
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of <first> and then the notice of <second>
      When no task waits on a run of a newer release any more
      Then the inbox shows only the notice of a refused update
      When the update of the daemon goes through
      Then the inbox shows no notice of the daemon

      Examples:
        | first            | second           |
        | a refused update | newer runs       |
        | newer runs       | a refused update |

    @target @task-1240
    Scenario: The owner's seen closes one notice of the daemon and leaves the other
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of a refused update and then the notice of newer runs
      When the owner answers the notice of newer runs with "seen"
      Then the inbox shows only the notice of a refused update

    @target @task-1240
    Scenario Outline: The end of each cause closes its notice, also under the notice of newer runs
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of <kind> and then the notice of newer runs
      Then the inbox shows the notice of <kind> and the notice of newer runs
      When the cause of the notice of <kind> is over
      Then the inbox shows only the notice of newer runs

      Examples:
        | kind                      |
        | a refused update          |
        | a paused read             |
        | a queue that stands still |

    @target @task-1240
    Scenario: The hub's refusal asked again under the notice of newer runs stays one notice
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And the daemon gave the notice of a refused machine and then the notice of newer runs
      When the hub refuses the machine again
      Then the inbox shows the notice of a refused machine and the notice of newer runs

    @task-1240
    Scenario: A notice an earlier release gave without a token is asked again as one notice
      Given the worker of task 1 runs with a state whose format is newer than this release knows
      And an earlier release gave the notice of newer runs without a token
      When the daemon gives the notice of newer runs again for another run
      Then the inbox shows only the notice of newer runs
      When no task waits on a run of a newer release any more
      Then the inbox shows no notice of the daemon

    @target @task-1240
    Scenario Outline: The notice of a pause an earlier daemon gave is closed once reads go on
      Given <who> gave the notice of a paused read
      When the daemon reads with no pause
      Then the inbox shows no notice of the daemon

      Examples:
        | who                                   |
        | an earlier daemon                     |
        | an earlier release without a token    |

    @target @task-1240
    Scenario: The notice of a still queue an earlier daemon gave is closed once a step starts
      Given an earlier daemon gave the notice of a queue that stands still
      When a step of the repository starts
      Then the inbox shows no notice of the daemon

    @task-1240
    Scenario: A notice an earlier release gave without a token is still closed by its cause
      Given an earlier release gave the notice of a refused update without a token
      When the update of the daemon goes through
      Then the inbox shows no notice of the daemon

  Rule: After a start the results of finished runs are recorded first, before the queue is read

    @target @task-1123
    Scenario: A finished worker is recorded before the queue is read
      Given the worker of task 1 finished while the daemon was gone
      And the tracker answers the queue slowly
      When a new daemon starts
      Then the result of the worker of task 1 is recorded before the queue of the tracker is read
      And no new run was started before the queue was read

    @target @task-1123
    Scenario: More finished runs than free slots are all recorded before the queue is read
      Given only two steps may run at a time
      And the workers of tasks 1, 2, 3 and 4 finished while the daemon was gone
      And the tracker answers the queue slowly
      When a new daemon starts
      Then the results of the workers of tasks 1, 2, 3 and 4 are recorded before the queue of the tracker is read

    @target @task-1123
    Scenario: A task with work steps before the tasks that wait for the owner
      Given tasks 3 and 4 wait for the owner and the worker of task 1 has finished
      And only one step may run at a time
      When the daemon dispatches
      Then the first step is a step of task 1
      And the steps of tasks 3 and 4 come last

  Rule: A stop of the daemon ends within its time

    @task-1127
    Scenario: A stopping daemon waits for a step in flight no longer than daemon.stop_wait
      Given task 1 is in work and its worker runs
      And a step of task 2 is in flight and does not end
      When the daemon is told to stop
      And daemon.stop_wait seconds pass
      Then the daemon has exited
      And the worker of task 1 still runs

    @task-1127
    Scenario: The unit the engine installs gives the daemon its stop time and outlives a killed agent
      Given daemon.stop_wait is 120
      When the engine writes the unit of its daemon
      Then the unit holds "TimeoutStopSec=150" and "OOMPolicy=continue"
      And it still holds "KillMode=process"
