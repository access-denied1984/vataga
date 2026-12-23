Feature: A step that keeps failing
  The scheme of the workflow says what a failure does. The shipped schemes hold the task, try it again by themselves and
  ask nobody; the owner is shown one problem for each cause (docs/adr/0021-the-scheme-says-what-a-failure-does.md).

  Rule: A task whose step keeps failing waits and nobody is asked

    @target @task-1423
    Scenario Outline: A step that fails three times in a row makes its task wait for repair
      Given the step "<step>" of task 1 <fails> in every run
      When the daemon steps task 1 until it waits
      Then the step "<step>" of task 1 was run 3 times
      And task 1 waits for repair
      And the inbox holds no question of task 1

      Examples:
        | step        | fails                           |
        | push        | raises                          |
        | push        | is refused                      |
        | setup       | fails                           |
        | stands down | raises                          |
        | cleanup     | raises                          |

    @target @task-1423
    Scenario: A task that waits for repair takes no slot
      Given one task may run at a time
      And task 1 waits for repair
      When the daemon steps task 2 until it waits
      Then the worker of task 2 was run 1 time

    @target @task-1423
    Scenario: A repository that wants to be asked is asked
      Given the settings lead the interrupt "step fails" of the workflow task to an ask
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      And an hour passes
      Then the inbox holds that ask of task 1 once
      And the step "push" of task 1 was run 3 times

    @target @task-1423
    Scenario: A task whose facts cannot be read waits for repair
      Given every read of task 1 is answered with 404
      When the daemon steps task 1 until it waits
      Then the facts of task 1 were read 3 times
      And task 1 waits for repair

    @target @task-1423
    Scenario: A task whose facts cannot be read waits for repair in the core too
      Given the core serves the repository
      And every read of task 1 is answered with 404
      When the core steps task 1 until it waits
      Then task 1 waits for repair

    @target @task-1423
    Scenario: Failed reads with a good read between them are not counted together
      Given one read of task 1 failed 3 times, and a read worked after each of them
      Then the condition "failures_in_row == 0" holds for task 1

    @target @task-1423
    Scenario: An ask the interrupt leads to is the owner's when the orchestrator cannot start
      Given the settings lead the interrupt "step fails" of the workflow task to an ask that the orchestrator answers
      And the orchestrator cannot be started
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      Then the inbox holds that ask of task 1 once

    @target @task-1423
    Scenario: The orchestrator tries a failing step again
      Given the settings lead the interrupt "step fails" of the workflow task to an ask that the orchestrator answers
      And the step "push" of task 1 raised 3 times and works again
      When the orchestrator answers "retry"
      Then the step "push" of task 1 passes

    @target @task-1423
    Scenario: A conflict of an epic that comes again is asked again
      Given the epic branch and the target change the same line
      And the owner answers "retry" to the conflict and nobody mends it
      When the daemon steps the epic until it waits
      Then the inbox holds the question "base conflict" of the epic

    @target @task-1423
    Scenario Outline: A run lost again and again waits as any failure does
      Given task 1 waits for repair after its worker was lost 5 times
      When <something happens>
      Then the worker of task 1 is started 1 time

      Examples:
        | something happens                   |
        | the engine starts on another commit |
        | an hour passes                      |

    @target @task-1423
    Scenario: A workflow that says nothing of a failure is refused
      Given the settings hold a workflow that runs steps and has no interrupt that reads "failures_in_row"
      When the settings are loaded
      Then they are refused, and the problem names that workflow

    @target @task-1423
    Scenario: A round that began under an older scheme still asks
      Given the round of task 1 began under a scheme without the interrupt "step fails"
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      Then the inbox holds the question "push: gave up" of task 1

    @target @task-1423
    Scenario: The owner tries a task that waits for repair again
      Given task 1 waits for repair after its step "push" raised 3 times
      And the step "push" works again
      When the owner answers task 1 with "retry"
      Then the step "push" of task 1 passes

    @target @task-1423
    Scenario: A conflict is the worker's and not a failure
      Given the target and task 1 change the same line
      And the worker of task 1 does not finish the merge in its first 3 runs for it
      When the daemon steps task 1 until it waits
      Then the worker of task 1 was run 4 times for the conflict

  Rule: A task that waits for repair is tried again by itself

    @target @task-1423
    Scenario Outline: A repaired step is tried again and the task goes on
      Given task 1 waits for repair after its step "push" raised 3 times
      And the step "push" works again
      When <something happens>
      Then the step "push" of task 1 passes
      And the inbox holds no question of task 1

      Examples:
        | something happens                   |
        | the engine starts on another commit |
        | an hour passes                      |

    @target @task-1423
    Scenario: A step that fails again makes the task wait after one try
      Given task 1 waits for repair after its step "push" raised 3 times
      When the engine starts on another commit
      Then the step "push" of task 1 was run 4 times
      And task 1 waits for repair

  Rule: The failures of a step are counted until that step has a result

    @target @task-1422
    Scenario: A result of another step does not end the count
      Given the step "open PR" of task 1 raised 3 times and "merge base" passed after each of the first two
      Then the condition "failures_in_row == 3" holds for task 1

    @target @task-1422
    Scenario: An old failure is not counted once the task went on
      Given the step "open PR" of task 1 raised 3 times and "merge base" passed after each of them
      Then the condition "failures_in_row == 0" holds for task 1

    @target @task-1422
    Scenario Outline: The core counts as the daemon does
      Given the core serves the repository
      And the step "<step>" of task 1 <fails> 3 times in a row
      Then the condition "<condition>" holds for task 1

      Examples:
        | step   | fails                                    | condition            |
        | push   | raises                                   | failures_in_row == 3 |
        | push   | is refused                               | failures_in_row == 3 |
        | worker | is lost                                  | aborts_in_row == 3   |
        | push   | meets a transient error of the code host | failures_in_row == 0 |

  Rule: Every result of a step has an edge

    @target @task-1424
    Scenario: A result that no edge takes is refused when the settings load
      Given the settings hold a workflow whose step "merge" has no edge for the result "refused"
      When the settings are loaded
      Then they are refused, and the problem names "merge" and "refused"

    @target @task-1424
    Scenario: The answering role gets a merge that was refused first
      Given the orchestrator answers the questions of the repository
      And the code host refuses the merge of task 1
      When the engine steps task 1 until the orchestrator is started
      Then the orchestrator was asked about the refused merge

    @target @task-1421
    Scenario: A workflow that does not load stops only its repository
      Given the workflow of the repository alpha does not load
      When the engine starts
      Then the tasks of the repository beta are stepped
      And the inbox holds a notice of alpha that names the problem

    @target @task-1421
    Scenario: An update that could not load the settings of the machine does not start
      Given the next commit of the engine refuses the settings of the machine
      When the engine is to be updated
      Then the engine goes on with the commit it runs
      And the inbox holds a notice that names the problem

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
    Scenario Outline: The third time the same ask is the owner's
      Given the orchestrator gives another try in every run
      And <what never passes>
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 2 times
      And the inbox holds the question "<ask>" of task 1

      Examples:
        | what never passes                   | ask                   |
        | the reviewer of task 1 never passes | reviewer: round limit |
        | the stand of task 1 never comes up  | stands up: failed     |

    @target @task-1150
    Scenario: A worker that asks without end is the owner's
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks a question in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was given 12 answers
      And the inbox holds the question of the worker of task 1

    @target @task-1150
    Scenario: The orchestrator is asked again after the owner gave another round
      Given the orchestrator failed 5 times on the round limit of the reviewer of task 1
      And the owner answered it with "one more round"
      When the reviewer of task 1 comes to its round limit again
      Then the orchestrator is started for it

    @target @task-1150
    Scenario: An edge that hands a question to the answering role without a limit is refused
      Given the settings hold an edge from an ask to the orchestrator that reads no visits
      When the settings are loaded
      Then they are refused, and the problem names that edge and "visits"
