Feature: A role that failed
  A role run that leaves no valid result is run again, and files nobody committed do not stop the checks.
  The owner is asked only by a question, never because a result had no route.

  Rule: A role that failed is run again

    @target @task-1114
    Scenario: A worker that left no result is run again and nobody is asked
      Given the worker of task 1 leaves no result in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-1114
    Scenario: A reviewer that left an invalid result is run again
      Given the reviewer of task 1 leaves an invalid result in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 2 times
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-1114
    Scenario: An orchestrator that failed is run again on the same question
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator leaves no result in its first run and answers "other-way" in its second
      When the engine steps task 1 until the worker is started again
      Then the orchestrator of task 1 was run 2 times
      And the second prompt of the orchestrator holds the question "who?"
      And the worker of task 1 was given the answer "other-way"

  Rule: A role that keeps failing is asked about at its round limit

    @target @task-1114
    Scenario: The owner gets the round limit of a worker that fails in every run
      Given the worker of task 1 leaves no result in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1
      And its options are "one more round" and "stop"

    @target @task-1114
    Scenario: The answering role gets the round limit first
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 leaves no result in every run
      When the engine steps task 1 until the orchestrator is started
      Then the worker of task 1 was run 3 times
      And the orchestrator was asked "worker: round limit" with the options "one more round" and "stop"

    @target @task-1114
    Scenario: An orchestrator that fails in every run leaves the question of the worker to the owner
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator leaves no result in every run
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 5 times
      And the inbox holds the question "who?" of task 1
      And its options are "by-hand" and "other-way"
      And the output shown with it says that the orchestrator left no result

    @target @task-1114
    Scenario: The orchestrator of a finding that fails in every run asks its round limit
      Given a finding of task 1 waits for the orchestrator
      And the orchestrator leaves no result in every run
      When the engine steps the finding until it waits
      Then the orchestrator was started for the finding 5 times
      And the inbox holds the question "orchestrator: round limit" of the finding

  Rule: Every role of the shipped settings has a route and a limit for the result failed

    @target @task-1114
    Scenario: The shipped settings bound the result failed of every role
      When the shipped settings are loaded
      Then every role node of every workflow has an edge back to itself for the result failed
      And every such node has a round limit that asks a question, or gives the question it was given to the owner

    @target @task-1114
    Scenario Outline: The shipped settings load for a repository whatever answers its questions
      Given the repository sets questions.answered_by to "<answered by>"
      When the settings are loaded
      Then they load without a problem

      Examples:
        | answered by  |
        | owner        |
        | orchestrator |

  Rule: A role that only reads is run again when the head moved under it

    @target @task-1114
    Scenario: A reviewer whose head moved during the review is run again
      Given the branch of task 1 gets a new commit while its reviewer runs
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 2 times
      And the inbox holds no question of task 1 but the owner's yes on merge

  Rule: Checks that keep failing are asked about at the round limit of the `worker`

    @target @task-1114
    Scenario: A check that fails every time stops at the rounds of the worker
      Given the checks of task 1 fail every time
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1

    @task-1138 @task-1114
    Scenario: Repeated failed checks stop at the worker round limit
      Given the checks of task 1 fail every time
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1

  Rule: The scheme check accepts the result failed of a role

    @target @task-1114
    Scenario: An edge that reads the result failed of the worker loads
      Given the settings hold an edge from the worker to the end "stop" when the result of the worker is failed
      When the settings are loaded
      Then they load without a problem

  Rule: An untracked file is removed before and after the checks

    @target @task-1115
    Scenario: An untracked file the worker left is removed before the checks run
      Given the checks of the repository run its check command
      And the worker of task 1 leaves the untracked file "uv.lock"
      When the engine steps task 1 until it waits
      Then the checks of task 1 passed
      And the journal of task 1 names "uv.lock" as removed before the checks

    @target @task-1115
    Scenario: A file the check command writes is removed after it
      Given the checks of the repository run its check command
      And the check command writes the untracked file "tests/__pycache__/x.pyc"
      When the engine steps task 1 until it waits
      Then the checks of task 1 passed
      And the worktree of task 1 holds no untracked file
      And the journal of task 1 names "tests/__pycache__/x.pyc" as removed after the checks

    @target @task-1115
    Scenario: An ignored file and the engine's own folder stay
      Given the checks of the repository run its check command
      And the repository ignores ".venv"
      And the worker of task 1 leaves the file ".venv/bin/python"
      When the engine steps task 1 until it waits
      Then the worktree of task 1 still holds ".venv/bin/python" and ".vataga/"

  Rule: A role that only reads leaves no untracked file behind

    @target @task-1115
    Scenario: An untracked file a reviewer leaves is removed and the review stands
      Given the reviewer of task 1 leaves the untracked file "tests/__pycache__/x.pyc"
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 1 time
      And the journal of task 1 names "tests/__pycache__/x.pyc" as removed after the reviewer

  Rule: Checks that are changed go back to the `worker`

    @target @task-1115
    Scenario: A tracked file edited under the check sends the task back to the worker
      Given the checks of the repository run its check command
      And the check command edits the tracked file "README.md" in its first run only
      And the worker of task 1 undoes the edit of "README.md" in its second run
      When the engine steps task 1 until it waits
      Then the checks of task 1 were changed once
      And the worker of task 1 was run 2 times
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-1115
    Scenario: Checks that are changed every time stop at the rounds of the worker
      Given the checks of the repository run its check command
      And the check command edits the tracked file "README.md" in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1
