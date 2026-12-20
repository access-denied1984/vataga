Feature: A run that did no work
  A role that writes code and asks only how to go on, with nothing committed, made no progress. It is run again,
  preferably on another model, and nobody is asked until its round limit.

  Rule: A question with no work and no decision is no progress

    @target @task-plan-1
    Scenario: A worker that commits nothing and asks how to go on is run again and the orchestrator is not asked
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 commits nothing and asks "how should I go on?" with the option "continue" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "no progress"
      And the worker of task 1 was run 2 times
      And the orchestrator was not started for task 1

    @target @task-plan-1
    Scenario Outline: A question that may stop a worker
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 <work> and asks "<question>" with <options>
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "<result>"

      Examples:
        | work             | question            | options                                    | result      |
        | commits nothing  | who goes on?        | the options "retry-worker" and "owner"     | no progress |
        | commits nothing  | who goes on?        | the option "reassign"                      | no progress |
        | commits nothing  | who goes on?        | the option "retry"                         | no progress |
        | commits nothing  | which limit counts? | the options "lost-only" and "all-aborts"   | ask_owner   |
        | commits nothing  | which key?          | the option "owner-key" and the kind "keys" | ask_owner   |
        | commits one file | how do I go on?     | the option "continue"                      | ask_owner   |

    @target @task-plan-1
    Scenario: The ids that mean going on are a setting
      Given the repository's questions.continue_ids are "keep-going"
      And the worker of task 1 commits nothing and asks "how?" with the option "keep-going" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "no progress"

  Rule: The run again prefers another model

    @target @task-plan-3
    Scenario: The next run of the worker is on another open model
      Given the worker may run on "alpha:one" and "beta:two", in that order
      And the worker of task 1 on "alpha:one" commits nothing and asks "how?" with the option "continue"
      When the engine steps task 1 until the worker is started again
      Then the second run of the worker of task 1 is on "beta:two"
      And the second prompt of the worker of task 1 says that the previous run ended "no progress"

    @target @task-plan-3
    Scenario: With no other model open the worker runs on the same model
      Given the worker may run on "alpha:one" and "beta:two", in that order
      And "beta:two" is closed
      And the worker of task 1 on "alpha:one" commits nothing and asks "how?" with the option "continue" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the second run of the worker of task 1 is on "alpha:one"

    @target @task-plan-3
    Scenario: A worker that never makes progress is asked about at its round limit
      Given the worker may run on "alpha:one" and "beta:two", in that order
      And the worker of task 1 commits nothing and asks "how?" with the option "continue" in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1
