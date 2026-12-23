Feature: A step that keeps failing
  The scheme of the workflow says what a failure does. The shipped schemes hold the task, try it again by themselves and
  ask nobody; the owner reads of it in the digest (docs/adr/0021-the-scheme-says-what-a-failure-does.md).

  Rule: A step that keeps failing is held and nobody is asked

    @target @task-held
    Scenario Outline: A step that fails three times in a row holds its task
      Given the step "push" of task 1 <fails> in every run
      When the daemon steps task 1 until it waits
      Then the step "push" of task 1 was run 3 times
      And task 1 is held
      And the inbox holds no question of task 1

      Examples:
        | fails      |
        | raises     |
        | is refused |

    @target @task-held
    Scenario: A held task takes no slot
      Given one task may run at a time
      And task 1 is held
      When the daemon steps task 2 until it waits
      Then the worker of task 2 was run 1 time

    @target @task-held
    Scenario: A repository that wants to be asked is asked
      Given the settings lead the interrupt "step held" of the workflow task to an ask
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      Then the inbox holds that ask of task 1

  Rule: A held task is tried again by itself

    @target @task-held
    Scenario: Another commit of the engine tries a held task again
      Given task 1 is held after its step "push" raised 3 times
      And the step "push" works again
      When the engine starts on another commit
      Then the step "push" of task 1 passes
      And the inbox holds no question of task 1

    @target @task-held
    Scenario: A held task is tried again after an hour
      Given task 1 is held after its step "push" raised 3 times
      And the step "push" works again
      When an hour passes
      Then the step "push" of task 1 passes

    @target @task-held
    Scenario: A held task that fails again is held after one try
      Given task 1 is held after its step "push" raised 3 times
      When the engine starts on another commit
      Then the step "push" of task 1 was run 4 times
      And task 1 is held

  Rule: The failures of a step are counted until that step has a result

    @target @task-counted
    Scenario: A result of another step does not end the count
      Given the step "open PR" of task 1 raises in every run and "merge base" runs between two of them
      When the daemon steps task 1 until it waits
      Then the condition "failures_in_row >= 3" holds for task 1

    @target @task-counted
    Scenario Outline: The core counts as the daemon does
      Given the core serves the repository
      And the step "push" of task 1 <fails> 3 times in a row
      Then the condition "<condition>" holds for task 1

      Examples:
        | fails                                     | condition            |
        | raises                                    | failures_in_row == 3 |
        | is refused                                | failures_in_row == 3 |
        | is lost                                   | aborts_in_row == 3   |
        | meets a transient error of the code host  | failures_in_row == 0 |

  Rule: Every result of a step has an edge

    @target @task-routed
    Scenario: A result that no edge takes is refused when the settings load
      Given the settings hold a workflow whose step "merge" has no edge for the result "refused"
      When the settings are loaded
      Then they are refused, and the problem names "merge" and "refused"

    @target @task-routed
    Scenario: The answering role gets a merge that was refused first
      Given the orchestrator answers the questions of the repository
      And the code host refuses the merge of task 1
      When the engine steps task 1 until the orchestrator is started
      Then the orchestrator was asked about the refused merge

  Rule: An answer that was given is not dropped

    @target @task-1150
    Scenario: The seventh answer of the orchestrator reaches the worker
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks 7 questions and then finishes
      When the engine steps task 1 until its review is recorded
      Then the worker of task 1 was given 7 answers
      And the inbox holds no question of task 1

  Rule: What the answering role may give is limited before it is asked

    @target @task-1150
    Scenario: The third round limit of the reviewer is the owner's
      Given the orchestrator answers "one more round" in every run
      And the reviewer of task 1 never passes
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 2 times
      And the inbox holds the question "reviewer: round limit" of task 1

    @target @task-1150
    Scenario: A worker that asks without end is the owner's
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks a question in every run
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 12 times
      And the worker of task 1 was given 12 answers
      And the inbox holds the question of the worker of task 1
