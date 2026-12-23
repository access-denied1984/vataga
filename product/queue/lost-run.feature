Feature: The work of a lost run
  The changes a lost run of a role that writes code left in its worktree are committed on the task's branch, and its new
  files are kept in a local ref, so the task goes on without the owner.

  Rule: The work a lost run of a role that writes code left is kept

    @target @task-1126
    Scenario: The changes of a lost worker are committed and journalled
      Given task 1 is in work and its worker runs
      And the worker changed the tracked file "a.py" and its process is gone
      When the daemon steps task 1 until it waits
      Then the worktree of task 1 has no changes but the engine's own folder
      And the branch of task 1 has a commit "wip: kept work of worker" that holds the change of "a.py" and nothing of ".vataga/"
      And the journal of task 1 names that commit as the kept work of the worker

    @target @task-1126
    Scenario: A new file of a lost worker is kept in a local ref
      Given task 1 is in work and its worker runs
      And the worker wrote the new file "new.py", did not stage it, and its process is gone
      When the daemon steps task 1 until it waits
      Then the worktree of task 1 has no changes but the engine's own folder
      And the branch of task 1 has no new commit
      And the prompt of the next worker names "new.py" and the local ref that holds it

    @target @task-1126
    Scenario: The next worker is told of the kept work
      Given the worker of task 1 was lost and its work was kept
      When the engine starts the worker of task 1 again
      Then the prompt of the worker names the commit of the kept work

    @target @task-1126
    Scenario: A lost run that changed nothing keeps nothing
      Given task 1 is in work and its worker runs
      And the worker changed nothing and its process is gone
      When the engine steps task 1
      Then the branch of task 1 has no new commit
      And the journal of task 1 names no kept work

    @target @task-1126
    Scenario: A lost reviewer keeps nothing
      Given task 1 is in review and its reviewer runs
      And the reviewer changed "a.py" and its process is gone
      When the daemon steps task 1 until it waits
      Then the branch of task 1 has no new commit
      And the worktree of task 1 has no changes but the engine's own folder
      And the reviewer of task 1 is started again

    @target @task-1126
    Scenario: A commit of the kept work that fails is journalled and the run goes on
      Given task 1 is in work and its worker runs
      And the worker changed the tracked file "a.py" and its process is gone
      And a commit in the worktree of task 1 fails
      When the engine steps task 1
      Then the journal of task 1 names why the work could not be kept
      And the worker of task 1 is started again on the worktree as it is

  Rule: A lost run does not stop the base from being merged

    @target @task-1126
    Scenario: The base is merged after a lost run
      Given the worker of task 1 was lost after it changed "a.py"
      And the target has moved
      When the engine steps task 1 until it waits
      Then the base of task 1 is merged
      And the inbox holds no question of task 1 but the owner's yes on merge
