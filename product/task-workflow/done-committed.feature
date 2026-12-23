Feature: Work is done only when it is in a commit
  A role that writes code hands its work over only in commits. When its run says done and leaves files outside a commit,
  the role is run again once and told which files. After that the engine commits them itself: no work is lost and nobody is asked.

  Rule: A run that says done and leaves files outside a commit is not done

    @target @task-done-committed
    Scenario Outline: A worker that left a file out of a commit is run again and told which
      Given the worker of task 1 <leaves> the file "<file>" in its first run and commits it in its second
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "not committed"
      And the worker of task 1 was run 2 times
      And the second prompt of the worker of task 1 names the file "<file>"
      And the reviewer of task 1 was run 1 time
      And the inbox holds no question of task 1 but the owner's yes on merge

      Examples:
        | leaves  | file      |
        | edits   | README.md |
        | deletes | README.md |
        | writes  | new.py    |
        | stages  | new.py    |

    @target @task-done-committed
    Scenario: The fix of a review is in a commit before the next review
      Given the reviewer of task 1 says "no_go" in its first run and "go" in its second
      And the worker of task 1 writes the file "fix.py" in its second run and commits it in its third
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 2 times
      And the second review of task 1 read a head that holds "fix.py"

    @target @task-done-committed
    Scenario: The target is not merged over files that are in no commit
      Given the worker of task 1 edits the file "README.md" in its first run and commits it in its second
      And the target of task 1 moves while the first run of its worker goes on
      When the engine steps task 1 until it waits
      Then the target was merged into task 1 only after the second run of its worker

    @target @task-done-committed
    Scenario: The run again spends no round
      Given the worker of task 1 writes the file "new.py" in its first run and commits it in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the worker of task 1 has used 1 of its rounds

    @target @task-done-committed
    Scenario: Every shipped workflow runs a role that writes code again
      When the shipped settings are loaded
      Then every role node that writes code is run again on the result not committed, also when the target has moved
      And that run spends no round

    @task-done-committed
    Scenario Outline: A worker with nothing left to commit is done
      Given the worker of task 1 <leaves>
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time
      And the reviewer of task 1 was run 1 time

      Examples:
        | leaves                                    |
        | changes nothing                           |
        | writes only a file the repository ignores |

  Rule: What a role leaves again is committed as kept work

    @target @task-done-committed
    Scenario: A worker that never commits is run twice, and the review reads its files
      Given the worker of task 1 writes the file "new.py" in every run and never commits it
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the only review of task 1 read a head that holds "new.py"
      And the prompt of that review names the commit the engine made
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-done-committed
    Scenario: A merge the worker resolved and did not commit is committed
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 resolves the conflict and does not commit the merge
      When the engine steps task 1 until it waits
      Then the branch of task 1 holds the merge
      And the inbox holds no question of task 1 but the owner's yes on merge

    @task-done-committed
    Scenario: A conflict the worker left is not committed
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 leaves the conflict in its first run for it and resolves and commits it in its second
      When the engine steps task 1 until it waits
      Then no commit of task 1 holds a conflict marker

    @target @task-done-committed
    Scenario: A workflow with no edge for the result commits at once
      Given the workflow of task 1 has no edge for the result not committed
      And the worker of task 1 writes the file "new.py" in every run and never commits it
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time
      And the only review of task 1 read a head that holds "new.py"

    @target @task-done-committed
    Scenario: Files the engine cannot commit are a failed run, and they stay
      Given the worker of task 1 writes the file "new.py" in every run and no commit can be made in its worktree
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 4 times
      And the inbox holds the question "worker: round limit" of task 1
      And the worktree of task 1 still holds the file "new.py"
