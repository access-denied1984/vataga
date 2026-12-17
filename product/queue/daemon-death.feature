Feature: A daemon that died
  Only the owner's action ends a task as stopped. A run lost because its daemon died, or because its process was killed,
  is recorded as lost and run again.

  Rule: Only the owner stops a task

    @target @task-daemon-4
    Scenario: A daemon gone for longer than the grace does not stop the task
      Given task 1 is in work and its worker runs
      And the daemon dies and no daemon holds the lock for longer than the grace
      When a new daemon starts
      Then the journal of task 1 records the worker as lost because the daemon was gone
      And task 1 does not show as ended: stopped by the owner
      And the worker of task 1 is started again

    @target @task-daemon-4
    Scenario: The stop an older daemon wrote for a gone daemon is read as lost
      Given the journal of task 1 ends with the stop the engine wrote because its daemon was gone
      When the engine steps task 1
      Then task 1 does not show as ended: stopped by the owner
      And the worker of task 1 is started again

    @target @task-daemon-4
    Scenario: The owner's stop still ends the task
      Given task 1 is in work and its worker runs
      And the owner stops task 1
      When a new daemon starts
      Then task 1 shows as ended: stopped by the owner

  Rule: A lost run is run again

    @target @task-daemon-4
    Scenario: A check that ran when the daemon was killed is run again
      Given task 1 is in work and its check runs
      And the daemon is killed and the process of the check is gone
      When a new daemon starts
      Then the journal of task 1 records the check as lost because its process was gone
      And the check of task 1 is started again
      And the inbox holds no question of task 1

    @target @task-daemon-4
    Scenario: A worker killed while the daemon lives is run again and has not failed
      Given task 1 is in work and its worker runs
      When the process of the worker is killed and leaves no exit code
      And the engine steps task 1
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again
      And the journal of task 1 holds no failed result of the worker

    @target @task-daemon-4
    Scenario: A step lost again and again is given to the owner
      Given the worker of task 1 was lost 5 times in a row
      When the engine steps task 1
      Then the inbox holds the question "worker: gave up" of task 1

  Rule: A daemon is gone only when nobody holds its lock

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
      When the new daemon dies too and no daemon holds the lock for longer than the grace
      Then the runs of the new daemon are stopped and recorded as lost
