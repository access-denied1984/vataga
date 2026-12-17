Feature: The kind of a question
  A role may give its question a kind. A kind that is the owner's to decide sends the question to the owner;
  a kind that is a claim is checked by the answering role, with evidence, before the owner is asked.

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

    @target @task-questions-6
    Scenario: The settings shipped name money, keys and product as the owner's
      When the shipped settings are loaded
      Then questions.always_owner is "money", "keys" and "product"

  Rule: A question of the kind `infrastructure` is a claim and goes to the answering role first

    @target @task-questions-6
    Scenario: The settings shipped name infrastructure as a claim
      When the shipped settings are loaded
      Then questions.claims is "infrastructure"

    @target @task-questions-6
    Scenario: A question marked infrastructure is given to the orchestrator with its kind as a claim
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "which interpreter?" of the kind "infrastructure" with the options "fix-the-launch" and "waive-the-tests"
      When the engine steps task 1 until the orchestrator is started
      Then the orchestrator was asked "which interpreter?"
      And the prompt of the orchestrator says that the worker claims the kind "infrastructure"
      And the inbox holds no question of task 1

  Rule: A claim is escalated only with the evidence of a command run again

    @target @task-questions-6
    Scenario: An escalation of an infrastructure claim without evidence is run again
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "which interpreter?" of the kind "infrastructure" with the options "fix-the-launch" and "waive-the-tests"
      And the orchestrator escalates with a reason and no evidence in its first run and with the evidence of "pytest -x" that exited 2 in its second
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 2 times
      And the second prompt of the orchestrator says that a claim is escalated only with evidence
      And the inbox holds the question "which interpreter?" of task 1
      And the output shown with it holds the command "pytest -x" and its exit 2

    @target @task-questions-6
    Scenario: A question with no kind is escalated without evidence
      Given the orchestrator answers the questions of the repository
      And the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the orchestrator escalates with the reason "the spec is silent" and no evidence
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 1 time
      And the inbox holds the question "who?" of task 1
