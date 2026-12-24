Feature: A daemon that died
  Only the owner's action ends a task as stopped. A run whose process was killed is recorded as lost and run again; the end of the
  daemon ends no run.

  Rule: A lost run is run again and is not a failure

    @task-1124
    Scenario: A worker killed while the daemon lives is run again and has not failed
      Given task 1 is in work and its worker runs
      When the process of the worker is killed and leaves no exit code
      And the daemon steps task 1 until it waits
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again
      And the journal of task 1 holds no failed result of the worker

    @task-1124
    Scenario: A worker the kernel killed for memory is lost, not failed
      Given task 1 is in work and its worker runs
      When the worker is killed by a signal and its exit code is 137
      And the daemon steps task 1 until it waits
      Then the journal of task 1 records the worker as lost because its process was gone
      And the worker of task 1 is started again

    @task-1124
    Scenario: What is left of a lost run is stopped before the step runs again
      Given task 1 is in work and its worker runs
      And the leader of the worker is gone but a child process of it still runs
      When the daemon steps task 1 until it waits
      Then the child process of the worker is stopped
      And then the worker of task 1 is started again

    @task-1124
    Scenario: No worker is started beside what is left of a lost run that cannot be told apart
      Given task 1 is in work and its worker runs
      And the leader of the worker is gone but a child process of it runs whose owner cannot be told
      When the daemon steps task 1 three times
      Then the worker of task 1 was not started again

    @task-1423
    Scenario: What is left of a lost run that cannot be told apart makes the task wait for repair
      Given task 1 is in work and its worker runs
      And the leader of the worker is gone but a child process of it runs whose owner cannot be told
      When the daemon steps task 1 three times
      Then task 1 waits for repair
      And the worker of task 1 was not started again

    @task-1124
    Scenario: A check that ran when the daemon was killed is run again
      Given task 1 is in work and its check runs
      And the daemon is killed and the process of the check is gone
      When a new daemon starts
      Then the journal of task 1 records the check as lost because its process was gone
      And the check of task 1 is started again
      And the inbox holds no question of task 1

    @task-1124
    Scenario: A command node that ran when the daemon was killed is recorded as lost
      Given task 1 is at a command node and its command runs
      And the daemon is killed and the process of the command is gone
      When a new daemon starts
      Then the journal of task 1 records the command node as lost because its process was gone
      And the command of task 1 is started again

    @task-1423
    Scenario: A step lost again and again makes the task wait for repair
      Given the worker of task 1 was lost 4 times in a row and its run is lost again
      When the daemon steps task 1
      Then task 1 waits for repair

    @task-1124
    Scenario: A lost run does not count toward the failures of its step
      Given the worker of task 1 failed twice and its run is now lost
      When the daemon steps task 1 until it waits
      Then the inbox holds no question "worker: gave up" of task 1
      And the worker of task 1 is started again

    @task-1124
    Scenario: A check that exits 137 by itself has failed and is not lost
      Given task 1 is in work and its check runs
      When the check ends by itself with the exit code 137
      And the daemon steps task 1 until it waits
      Then the result of the check of task 1 is recorded as failed
      And nothing is recorded as lost for task 1

    @task-1124
    Scenario: The owner's stop still ends the task
      Given task 1 is in work and its worker runs
      And the owner stops task 1
      When a new daemon starts
      Then the journal of task 1 ends its round as stopped by the owner
