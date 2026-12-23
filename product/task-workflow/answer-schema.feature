Feature: The form of a role's answer
  The settings say what the answer of a role holds, and the agent is held to it while it runs
  (docs/adr/0026-a-role-answers-by-a-schema.md).

  Rule: A wrong form is put right in the same run

    @target @task-schema
    Scenario: An answer one level too deep is given again
      Given the orchestrator answers the round limit of task 1 one level too deep and then in the right form
      When the engine steps task 1 until it waits
      Then the orchestrator of task 1 was run 1 time
      And its answer reached the task

    @target @task-schema
    Scenario: An option that was not offered is refused in the run
      Given the round limit of task 1 offers "accept" and "stop"
      When the orchestrator answers "wait"
      Then it is told in the same run that the options are "accept" and "stop"

  Rule: The settings say the form

    @target @task-schema
    Scenario: What a role noticed beside its task is taken
      Given the worker of task 1 is done and names one thing it noticed
      When the engine steps task 1 until its review is recorded
      Then a finding is entered for it

    @target @task-schema
    Scenario: A repository adds a field to the answer of a role
      Given the settings of the repository add the field "risk" to the answer of the reviewer
      When the reviewer of task 1 is started
      Then it is told of the field "risk"
      And an answer that holds it is taken
