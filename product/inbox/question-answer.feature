Feature: A question and its answer are checked
  A question reaches the answering role with its options, and an answer that is not one of them goes back to the answering role.
  The owner gets the question of the role that asked, with its own options, only when the answering role cannot answer it.

  Rule: A question without valid options goes back to the role that asked

    @target @task-questions-3
    Scenario: A worker that asks without options is run again and nobody is asked
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" without options in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the orchestrator was not started
      And the second prompt of the worker says that the question has no options

    @target @task-questions-3
    Scenario: An option named like an action of the engine is refused
      Given the worker of task 1 asks "who?" with the options "retry" and "other-way" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the second prompt of the worker says that "retry" is an option of the engine

    @target @task-questions-3
    Scenario: An option whose label is longer than the settings allow is refused
      Given the worker of task 1 asks "who?" with an option whose label is 65 characters long in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the second prompt of the worker says that the label is longer than 64 characters

    @target @task-questions-3
    Scenario: A role that never asks a valid question is asked about at its round limit
      Given the worker of task 1 asks "who?" without options in every run
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 3 times
      And the inbox holds the question "worker: round limit" of task 1

  Rule: Only a question reaches the answering role

    @target @task-questions-3
    Scenario: An edge that sends the orchestrator a result that is no question is refused
      Given the orchestrator answers the questions of the repository
      And the settings hold an edge from the worker to the orchestrator when the worker did not pass and is not asking
      When the settings are loaded
      Then they are refused, and the problem names that edge

  Rule: The answering role is given the open question with its options

    @target @task-questions-4
    Scenario: The prompt of the orchestrator holds the question and the ids of its options
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      When the engine steps task 1 until the orchestrator is started
      Then the prompt of the orchestrator holds the question "who?"
      And it holds the option ids "by-hand" and "other-way"

    @target @task-questions-4
    Scenario: The orchestrator of a finding is started with no question
      Given a finding of task 1 waits for the orchestrator
      When the engine steps the finding until it waits
      Then the orchestrator was started for the finding
      And its result was not checked as an answer

  Rule: An answer that is not one of the options goes back to the answering role

    @target @task-questions-4
    Scenario: An answer with an option nobody offered is run again and the worker does not get it
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator answers "zzz" in its first run and "other-way" in its second
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 2 times
      And the worker of task 1 was given only the answer "other-way"
      And the second prompt of the orchestrator says that "zzz" is none of the options

    @target @task-questions-4
    Scenario: An answer in words without an option is passed on
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator answers with the text "do it by hand, then add a test" and no option
      When the engine steps task 1 until the worker is started again
      Then the orchestrator of task 1 was run 1 time
      And the worker of task 1 was given the answer "do it by hand, then add a test"

    @target @task-questions-4
    Scenario: An answer to the round limit is checked against the options of the scheme
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 leaves no result in every run
      And the orchestrator answers "retry" in its first run and "one more round" in its second
      When the engine steps task 1 until the worker is started again
      Then the orchestrator of task 1 was run 2 times
      And the journal of task 1 holds the answer "one more round" to "worker: round limit"

    @target @task-questions-4
    Scenario: The owner gets the question of the worker when the orchestrator never answers it
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator answers "zzz" in every run
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 5 times
      And the inbox holds the question "who?" of task 1
      And its options are "by-hand" and "other-way"
      And the output shown with it says that "zzz" is none of the options

  Rule: An escalation without a reason goes back to the answering role

    @target @task-questions-4
    Scenario: An escalation with no reason is run again
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator escalates without a reason in its first run and with the reason "the spec is silent" in its second
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 2 times
      And the inbox holds the question "who?" of task 1
      And the output shown with it holds the reason "the spec is silent"
