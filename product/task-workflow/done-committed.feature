Feature: Work is done only when it is in a commit
  A role that writes code hands its work over only in commits. When its run says done and leaves files outside a commit,
  the role is run again once and told which files. After that the engine commits the changes itself and keeps new files
  out of the branch: no work is lost, no file nobody asked for is published, and the owner is not asked.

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
    Scenario: The run again spends no round
      Given the worker of task 1 writes the file "new.py" in its first run and commits it in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the worker of task 1 has used 1 of its rounds

    @target @task-done-committed
    Scenario: Every shipped workflow runs a role that writes code again
      When the shipped settings are loaded
      Then every role node that writes code is run again on the result not committed, and that run spends no round

    @target @task-done-committed
    Scenario: What a run left running is stopped before its files are looked at
      Given the worker of task 1 leaves a process running in every run
      When the engine steps task 1 until it waits
      Then the process was stopped before the engine looked at the files of the worker
      And the worker of task 1 was run 1 time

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

  Rule: The target is not merged over work that is in no commit

    @target @task-done-committed
    Scenario Outline: The target waits until the worker has handed its work over
      Given the worker of task 1 edits the file "README.md" in its first run, ends it with "<result>" and commits the file in its second
      And the target of task 1 moves while the first run of its worker goes on
      When the engine steps task 1 until it waits
      Then the target was merged into task 1 only after the second run of its worker

      Examples:
        | result    |
        | done      |
        | failed    |
        | ask_owner |

    @target @task-done-committed
    Scenario Outline: In every shipped workflow the target waits for the role that writes code
      When the shipped settings are loaded
      Then a role node that writes code whose run ended "<result>" is run again before the target that moved is merged

      Examples:
        | result        |
        | not committed |
        | failed        |
        | ask_owner     |

  Rule: What a role leaves again is kept work, and a new file stays out of the branch

    @target @task-done-committed
    Scenario Outline: A worker that never commits is run twice, and the review reads its change
      Given the worker of task 1 <leaves> the file "<file>" in every run and never commits it
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the only review of task 1 read a head that <holds> "<file>"
      And the prompt of that review names the commit the engine made
      And the inbox holds no question of task 1 but the owner's yes on merge

      Examples:
        | leaves  | file      | holds         |
        | edits   | README.md | holds         |
        | deletes | README.md | does not hold |
        | stages  | new.py    | holds         |

    @target @task-done-committed
    Scenario: A new file nobody staged stays out of the branch
      Given the worker of task 1 commits its work and writes the new file ".env" in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And no commit of task 1 holds the file ".env"
      And a local ref keeps the file ".env" of task 1, and a push does not send it
      And the worktree of task 1 holds no untracked file
      And the prompt of the last review of task 1 names the file ".env" and that ref
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-done-committed
    Scenario: A new file the review misses is committed by the worker
      Given the reviewer of task 1 says "no_go" in its first run and "go" in its second
      And the worker of task 1 writes the new file "new.py" in its first two runs and commits it from the local ref in its third
      When the engine steps task 1 until it waits
      Then the third prompt of the worker of task 1 names the file "new.py" and that ref
      And the second review of task 1 read a head that holds "new.py"

    @target @task-done-committed
    Scenario: A workflow with no edge for the result commits at once
      Given the workflow of task 1 has no edge for the result not committed
      And the worker of task 1 edits the file "README.md" in every run and never commits it
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time
      And the prompt of that review names the commit the engine made

    @target @task-done-committed
    Scenario Outline: Files the engine cannot commit are a failed run, and they stay
      Given the worker of task 1 edits the file "README.md" in every run and <why>
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 4 times
      And the inbox holds the question "worker: round limit" of task 1
      And no commit of task 1 changes the file "README.md"
      And the worktree of task 1 still holds the edit of "README.md"

      Examples:
        | why                                 |
        | no commit can be made in its folder |
        | leaves a conflict marker in it      |

  Rule: A merge is not done until it is in a commit

    @target @task-done-committed
    Scenario Outline: A merge the worker resolved and did not commit is committed
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 resolves the conflict with <text> and commits nothing
      When the engine steps task 1 until it waits
      Then the branch of task 1 holds the merge
      And the worker of task 1 was run 1 time for the conflict
      And the inbox holds no question of task 1 but the owner's yes on merge

      Examples:
        | text               |
        | the text of both   |
        | the text of task 1 |

    @target @task-done-committed
    Scenario: A new file a run for a conflict left stays out of the branch
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 resolves the conflict, commits the merge and writes the new file "debug.log"
      When the engine steps task 1 until it waits
      Then the branch of task 1 holds the merge
      And no commit of task 1 holds the file "debug.log"
      And the prompt of the last review of task 1 names the file "debug.log" and that ref

    @target @task-done-committed
    Scenario Outline: A worker that did not end the merge is run again for it
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 <leaves> in its first run for it and resolves and commits it in its second
      When the engine steps task 1 until it waits
      Then the branch of task 1 holds the merge
      And no commit of task 1 holds a conflict marker
      And the inbox holds no question of task 1 but the owner's yes on merge

      Examples:
        | leaves                               |
        | stages the conflict with its markers |
        | resolves the conflict and fails      |

    @task-done-committed
    Scenario: A conflict the worker left is not committed
      Given the merge of the target into task 1 conflicts
      And the worker of task 1 leaves the conflict in its first run for it and resolves and commits it in its second
      When the engine steps task 1 until it waits
      Then the branch of task 1 holds the merge
      And no commit of task 1 holds a conflict marker
