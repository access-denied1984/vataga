Feature: A task the owner stopped
  A stop is the owner's decision: the engine does not take it back.

  Rule: A label alone does not restart a stopped task

    Scenario: A stopped task stays stopped while the tracker shows Status current
      Given task 1 is in work
      And the owner stops task 1
      And the tracker shows task 1 with Status: current
      When the engine takes one more step of task 1
      Then the step adds nothing to the journal of task 1
      And no agent was started for task 1
      And task 1 shows as ended: stopped by the owner

  Rule: A restarted task waits for its blockers like a new one

    @task-1131
    Scenario: A restart while a blocker is open takes no slot
      Given task 2 was in work and the owner stopped it
      And task 1 is open and blocks task 2
      When the owner restarts task 2
      And the daemon dispatches
      Then no agent was started for task 2
      And no slot is held for task 2
      And task 2 shows as waiting: blocked by task 1

    @task-1131
    Scenario: A restart does not wait for its turn in the queue
      Given the queue takes tasks in the owner's order and task 2 is not named in it
      And task 2 was in work and the owner stopped it
      When the owner restarts task 2
      And the daemon dispatches
      Then the worker of task 2 is started

  Rule: A restarted task starts on a fresh branch unless the owner keeps its branch

    @task-1132
    Scenario: A restart starts on a branch with a new name from the target
      Given task 1 was in work on its branch and the owner stopped it
      And the branch of task 1 is on the remote with an open pull request
      When the owner restarts task 1
      And the engine takes task 1 again
      Then task 1 works on a branch named like its old branch with "-r2" at the end
      And the new branch started from the target, not from the old branch
      And the journal of task 1 names both branches

    @task-1132
    Scenario: A second restart counts from the first name
      Given task 1 was restarted once and works on its branch with "-r2" at the end
      When the owner stops task 1 and restarts it
      And the engine takes task 1 again
      Then task 1 works on a branch named like its first branch with "-r3" at the end

    @task-1132
    Scenario: A fresh name already on the remote is skipped
      Given task 1 was in work on its branch and the owner stopped it
      And a branch named like it with "-r2" at the end is already on the remote
      When the owner restarts task 1
      And the engine takes task 1 again
      Then task 1 works on a branch named like its old branch with "-r3" at the end

    @task-1132
    Scenario: A fresh round works in a folder of its own
      Given task 1 was in work on its branch and the owner stopped it
      And the worktree of task 1 is kept for another reference
      When the owner restarts task 1
      And the engine takes task 1 again
      Then task 1 works in a folder other than its old one
      And the old worktree still holds the old branch

    @task-1132
    Scenario: A restart that keeps a fresh branch keeps its folder too
      Given task 1 was restarted once and works on its branch with "-r2" at the end
      When the owner stops task 1 and restarts it and keeps its branch
      And the engine takes task 1 again
      Then task 1 works on the branch with "-r2" at the end in the folder it had

    @task-1132
    Scenario: The owner keeps the branch
      Given task 1 was in work on its branch and the owner stopped it
      When the owner restarts task 1 and keeps its branch
      And the engine takes task 1 again
      Then task 1 works on the same branch as before

    @task-1132
    Scenario: The owner keeps the branch of a task another machine holds
      Given task 1 is held by the machine beta and the owner stopped it
      When the owner restarts task 1 and keeps its branch on the machine alpha
      Then the journal of task 1 on beta holds the restart that keeps the branch

  Rule: The pull request of the old branch is closed with a note

    @task-1133
    Scenario: The old pull request is closed when the task starts on a fresh branch
      Given task 1 was restarted on a fresh branch and its old branch has an open pull request
      When the engine takes task 1 again
      Then the old pull request is closed with a comment that names the fresh branch
      And the old branch is still on the remote

    @task-1133
    Scenario: The pull request stays open when the owner keeps the branch
      Given task 1 has an open pull request and the owner stopped it
      When the owner restarts task 1 and keeps its branch
      And the engine takes task 1 again
      Then the pull request of task 1 is still open

    @target @task-1246
    Scenario: The pull request of every replaced branch is closed, also when a round was stopped before it closed it
      Given task 1 was restarted on a fresh branch and its old branch has an open pull request
      And the owner stopped task 1 right after it named its branch with "-r2" at the end
      When the owner restarts task 1
      And the engine takes task 1 again
      Then the old pull request is closed with a comment that names the fresh branch
