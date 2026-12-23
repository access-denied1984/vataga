Feature: A step that keeps failing
  The scheme of the workflow says what a failure does. The shipped schemes hold the task, try it again by themselves and
  ask nobody; the owner reads of it in the digest (docs/adr/0021-the-scheme-says-what-a-failure-does.md).

  Rule: A task whose step keeps failing waits and nobody is asked

    @target @task-wait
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
        | push        | is refused for a forbidden word |
        | setup       | fails                           |
        | stands down | raises                          |
        | cleanup     | raises                          |

    @target @task-wait
    Scenario: A task that waits for repair takes no slot
      Given one task may run at a time
      And task 1 waits for repair
      When the daemon steps task 2 until it waits
      Then the worker of task 2 was run 1 time

    @target @task-wait
    Scenario: A repository that wants to be asked is asked
      Given the settings lead the interrupt "step fails" of the workflow task to an ask
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      Then the inbox holds that ask of task 1

    @target @task-wait
    Scenario: A round that began under an older scheme still asks
      Given the round of task 1 began under a scheme without the interrupt "step fails"
      And the step "push" of task 1 raises in every run
      When the daemon steps task 1 until it waits
      Then the inbox holds the question "push: gave up" of task 1

    @target @task-wait
    Scenario: The owner tries a task that waits for repair again
      Given task 1 waits for repair after its step "push" raised 3 times
      And the step "push" works again
      When the owner answers task 1 with "retry"
      Then the step "push" of task 1 passes

  Rule: A task that waits for repair is tried again by itself

    @target @task-wait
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

    @target @task-wait
    Scenario: A step that fails again makes the task wait after one try
      Given task 1 waits for repair after its step "push" raised 3 times
      When the engine starts on another commit
      Then the step "push" of task 1 was run 4 times
      And task 1 waits for repair

  Rule: The failures of a step are counted until that step has a result

    @target @task-counted
    Scenario: A result of another step does not end the count
      Given the step "open PR" of task 1 raised 3 times and "merge base" passed after each of the first two
      Then the condition "failures_in_row == 3" holds for task 1

    @target @task-counted
    Scenario: An old failure is not counted once the task went on
      Given the step "open PR" of task 1 raised 3 times and "merge base" passed after each of them
      Then the condition "failures_in_row == 0" holds for task 1

    @target @task-counted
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

    @target @task-load
    Scenario: A workflow that does not load stops only its repository
      Given the workflow of the repository alpha does not load
      When the engine starts
      Then the tasks of the repository beta are stepped
      And the inbox holds a notice of alpha that names the problem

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
    Scenario: An edge into the answering role without a limit is refused
      Given the settings hold an edge from an ask to the orchestrator that reads no visits
      When the settings are loaded
      Then they are refused, and the problem names that edge
