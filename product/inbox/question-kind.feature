Feature: The kind of a question
  A role may give its question a kind. A kind that is the owner's to decide sends the question to the owner;
  any other kind is a claim the answering role checks before the owner is asked.

  Rule: A question of a kind the owner decides goes to the owner

    @target @task-questions-6
    Scenario Outline: A question of a kind of the owner is not given to the orchestrator
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "may I?" of the kind "<kind>" with the options "go-on" and "stop-here"
      When the engine steps task 1 until it waits
      Then the orchestrator was not started
      And the inbox holds the question "may I?" of task 1

      Examples:
        | kind    |
        | money   |
        | keys    |
        | product |

  Rule: A question of the kind `infrastructure` goes to the answering role first

    @target @task-questions-6
    Scenario: A question marked infrastructure is given to the orchestrator with its kind as a claim
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "which interpreter?" of the kind "infrastructure" with the options "fix-the-launch" and "waive-the-tests"
      When the engine steps task 1 until the orchestrator is started
      Then the orchestrator was asked "which interpreter?"
      And the prompt of the orchestrator says that the worker claims the kind "infrastructure"
      And the inbox holds no question of task 1

    @target @task-questions-6
    Scenario: The settings shipped name money, keys and product as the owner's
      When the shipped settings are loaded
      Then questions.always_owner is "money", "keys" and "product"

  Rule: The answering role checks a claim before the owner is asked

    @doc
    Scenario: The orchestrator runs the failing command again before it escalates an infrastructure claim
      Given the worker of task 1 claims its tests cannot run because of the machine
      When the orchestrator answers the question
      Then it ran the failing command again in the worktree of task 1
      And it escalates only with the output that shows the machine is at fault
