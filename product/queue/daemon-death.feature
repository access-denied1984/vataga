Feature: A daemon that died
  Only the owner's action ends a task as stopped. A run lost because its daemon died, or because its process was killed,
  is recorded as lost and run again.

  Rule: A lost run is run again and is not a failure

    @target @task-daemon-4
    Scenario: A worker killed while the daemon lives is run again and has not failed
      Given task 1 is in work and its worker runs
      When the process of the worker is killed and leaves no exit code
      And the engine steps task 1
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again
      And the journal of task 1 holds no failed result of the worker

    @target @task-daemon-4
    Scenario: A worker the kernel killed for memory is lost, not failed
      Given task 1 is in work and its worker runs
      When the worker is killed by a signal and its exit code is 137
      And the engine steps task 1
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again

    @target @task-daemon-4
    Scenario: What is left of a lost run is stopped before the step runs again
      Given task 1 is in work and its worker runs
      And the leader of the worker is gone but a child process of it still runs
      When the engine steps task 1
      Then the child process of the worker is stopped
      And then the worker of task 1 is started again

    @target @task-daemon-4
    Scenario: A check that ran when the daemon was killed is run again
      Given task 1 is in work and its check runs
      And the daemon is killed and the process of the check is gone
      When a new daemon starts
      Then the journal of task 1 records the check as lost because its process was gone
      And the check of task 1 is started again
      And the inbox holds no question of task 1

    @target @task-daemon-4
    Scenario: A step lost again and again is given to the owner
      Given the worker of task 1 was lost 5 times in a row
      When the engine steps task 1
      Then the inbox holds the question "worker: gave up" of task 1

    @target @task-daemon-4
    Scenario: A lost run does not count toward the failures of its step
      Given the worker of task 1 failed twice and was then lost once
      When the engine steps task 1
      Then the inbox holds no question "worker: gave up" of task 1

    @target @task-daemon-4
    Scenario: The owner's stop still ends the task
      Given task 1 is in work and its worker runs
      And the owner stops task 1
      When a new daemon starts
      Then the journal of task 1 ends its round as stopped by the owner

  Rule: A daemon is gone only when nobody holds its lock, and its runs are then recorded as lost

    @target @task-daemon-5
    Scenario: A daemon gone for longer than the grace does not stop the task
      Given task 1 is in work and its worker runs
      And the daemon dies and nobody holds the lock for longer than the grace
      When a new daemon starts
      Then the journal of task 1 records the worker as lost because the daemon was gone
      And the round of task 1 has not ended
      And the worker of task 1 is started again

    @target @task-daemon-5
    Scenario: A stop for a gone daemon that an older daemon wrote in an open round is read as lost
      Given the journal of task 1 ends with the stop the engine wrote because its daemon was gone, and the round has not ended
      When the engine steps task 1
      Then the round of task 1 has not ended
      And the worker of task 1 is started again

    @target @task-daemon-5
    Scenario: A daemon that made no tick for longer than the grace is not gone
      Given task 1 is in work and its worker runs
      And the daemon holds its lock but has made no tick for longer than the grace
      When the daemon is killed and a new daemon starts at once
      Then the worker of task 1 is not stopped
      And nothing is recorded as lost for task 1

    @target @task-daemon-5
    Scenario: The watcher keeps watching after a daemon dies twice
      Given the daemon died, its watcher saw it and a new daemon started
      When the new daemon dies too and nobody holds the lock for longer than the grace
      Then the runs of the new daemon are stopped
      And the next daemon records them as lost because the daemon was gone
