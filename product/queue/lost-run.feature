Feature: The work of a lost run
  The files a lost run left in its worktree are committed on the task's branch, so the task goes on without the owner.

  Rule: The work a lost run left is kept as a commit

    @target @task-daemon-6
    Scenario: The files of a lost worker are committed and journalled
      Given task 1 is in work and its worker runs
      And the worker changed "a.py" and its process is gone
      When the engine steps task 1
      Then the worktree of task 1 has no changes
      And the branch of task 1 has a commit "wip: work of a lost run" that holds "a.py"
      And the journal of task 1 names that commit as the kept work of the worker

    @target @task-daemon-6
    Scenario: The next worker is told of the kept work
      Given the worker of task 1 was lost and its work was kept
      When the engine starts the worker of task 1 again
      Then the prompt of the worker names the commit of the kept work

    @target @task-daemon-6
    Scenario: A lost run that changed nothing keeps nothing
      Given task 1 is in work and its worker runs
      And the worker changed nothing and its process is gone
      When the engine steps task 1
      Then the branch of task 1 has no new commit
      And the journal of task 1 names no kept work

  Rule: A lost run does not stop the base from being merged

    @target @task-daemon-6
    Scenario: The base is merged after a lost run
      Given the worker of task 1 was lost with changed files
      And the target has moved
      When the engine steps task 1 until it waits
      Then the base of task 1 is merged
      And the inbox holds no question of task 1 before the owner's yes on merge

    @target @task-daemon-6
    Scenario: A worktree with changes does not make merge base give up
      Given the worktree of task 1 has changes no run made
      When the engine takes the step merge base of task 1
      Then the step merge base is aborted because the worktree has changes
      And it is not counted as a failure of the step
