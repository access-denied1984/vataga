Feature: The inbox on the command line
  The command line shows what the other screens of the inbox show and answers with the same options.

  Rule: The command line shows the question of a role with its options

    @target @task-questions-7
    Scenario: The inbox lists the options of the role with the recommended one marked
      Given the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      When the owner reads the inbox on the command line
      Then the lines of task 1 show the question "who?"
      And they list the options of the role "by-hand" and "other-way"
      And they mark "by-hand" as recommended
      And they list the options of the engine "retry" and "stop"

    @target @task-questions-7
    Scenario: The inbox read through the running daemon shows the question of a role too
      Given the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      And the daemon runs
      When the owner reads the inbox on the command line
      Then the lines of task 1 show the question "who?"
      And they list the options of the role "by-hand" and "other-way"

  Rule: The command line answers with an option of the role or in the owner's own words

    @target @task-questions-7
    Scenario: An option of the role is answered by its id
      Given the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      When the owner answers task 1 on the command line with "other-way"
      Then the journal of task 1 ends with the answer option "other-way"

    @target @task-questions-7
    Scenario: An answer in the owner's own words needs no option
      Given the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      When the owner answers task 1 on the command line with the words "do it by hand"
      Then the journal of task 1 ends with the owner's words "do it by hand"

    @target @task-questions-7
    Scenario: An id that is nobody's option is refused with both lists
      Given the worker of task 1 asks "who?" with the options "by-hand" and "other-way", recommending the first
      When the owner answers task 1 on the command line with "zzz"
      Then the command line refuses it with the exit code 2 and names "by-hand", "other-way", "retry" and "stop"
      And the inbox still holds the question "who?" of task 1
