Feature: What a role is told of its round
  A role run is told every answer of the owner in the round, then what was recorded since it last handed over its work,
  whatever came between.

  Rule: A role is told every answer of the owner in the round

    @target @task-questions-5
    Scenario: An answer of the owner is still told after the orchestrator answered a later question
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asked "keep it?" and the owner answered "Keep the card to Claude and Codex"
      And the worker handed over its work, the reviewer sent it back and the worker asked "which file?"
      And the orchestrator answered "which file?"
      When the engine starts the worker of task 1 again
      Then the prompt of the worker holds the owner's answer "Keep the card to Claude and Codex"
      And the prompt of the worker holds the answer of the orchestrator to "which file?"

    @target @task-questions-5
    Scenario: The reviewer is told the answer of the owner to the worker
      Given the worker of task 1 asked "keep it?" and the owner answered "Keep the card to Claude and Codex"
      When the engine starts the reviewer of task 1
      Then the prompt of the reviewer holds the owner's answer "Keep the card to Claude and Codex"

    @target @task-questions-5
    Scenario: An answer of the owner is told once
      Given the worker of task 1 asked "keep it?" and the owner answered "Keep the card to Claude and Codex"
      When the engine starts the worker of task 1 again
      Then the prompt of the worker holds "Keep the card to Claude and Codex" once

    @target @task-questions-5
    Scenario: An answer of the owner in an earlier round is not told
      Given the worker of task 1 asked "keep it?" and the owner answered "Keep the card to Claude and Codex" in a round that ended
      When the engine starts the worker of task 1 in a new round
      Then the prompt of the worker does not hold "Keep the card to Claude and Codex"

    @target @task-questions-5
    Scenario: A long answer of the owner is cut and names its journal entry
      Given the worker of task 1 asked "keep it?" and the owner answered with a text of 1500 characters
      When the engine starts the worker of task 1 again
      Then the prompt of the worker holds the first 1000 characters of the answer
      And it names the index of the entry of task 1's journal that holds the whole answer

  Rule: A role is told the latest review since it handed over its work

    @target @task-questions-5
    Scenario: The findings of the reviewer are told after a question of the worker
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 handed over its work and the reviewer sent it back with the finding "F1"
      And the worker asked "where is F1?" and the orchestrator answered it
      When the engine starts the worker of task 1 again
      Then the prompt of the worker holds the finding "F1"
