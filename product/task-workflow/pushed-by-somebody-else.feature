Feature: A commit somebody else pushed to the branch of a task
  The engine is not the only one who can push to the branch of a task. What somebody else pushed is taken in: it is not
  lost, it is reviewed, and the task goes on.

  Rule: The commits of both sides stay

    @target @task-1336
    Scenario: Both sides have new commits
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else pushes a commit to the branch of task 1 during run 2 of its worker
      When the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the target holds the commit of somebody else and the last commit of the worker
      And the worker of task 1 was run 2 times
      And the last review of task 1 read the commit of somebody else

    @target @task-1336
    Scenario: The branch is gone from the remote
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else deletes the branch of task 1 during run 2 of its worker
      When the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the worker of task 1 was run 2 times

  Rule: A conflict with a commit of somebody else goes to the worker

    @target @task-1336
    Scenario: The worker puts both changes together
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else pushes a change of the same line to the branch of task 1 during run 2 of its worker
      When the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the worker of task 1 was run 3 times
      And the worker of task 1 was told that somebody else pushed to its branch

    @task-1336
    Scenario: The owner is asked when the worker cannot
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else pushes a change of the same line to the branch of task 1 during run 2 of its worker
      And the worker of task 1 never finishes a merge
      When the engine steps task 1 until it waits
      Then the inbox holds a question about the conflict of task 1
      And the branch of task 1 still ends with the commit of somebody else

  Rule: Commits taken out of the branch are a question

    @target @task-1336
    Scenario: Somebody else takes the commits of the engine out of the branch
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else writes the branch of task 1 anew during run 2 of its worker
      When the engine steps task 1 until it waits
      Then the inbox holds a question about the push of task 1
      And the branch of task 1 still ends with the commit of somebody else
      And the worker of task 1 was run 2 times

    @target @task-1336
    Scenario: The task goes on when its folder follows the branch written anew
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And somebody else writes the branch of task 1 anew during run 2 of its worker
      When the engine steps task 1 until it waits
      And the owner puts the folder of task 1 on the remote branch
      And the engine steps task 1 until it waits
      And the owner says "retry" to the question about the push of task 1
      And the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the last review of task 1 read the commit of somebody else

    @target @task-1336
    Scenario: The worker takes its pushed commits out
      Given task 1 is in a real git repository, which merges without the owner
      And the reviewer sends task 1 back 1 time
      And the worker of task 1 writes its branch anew in run 2
      When the engine steps task 1 until it waits
      Then the inbox holds a question about the push of task 1
      And the worker of task 1 was run 2 times
