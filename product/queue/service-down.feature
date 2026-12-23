Feature: A service that does not answer
  GitHub, the tracker or a provider that does not answer is one problem, however many tasks wait for it
  (docs/adr/0024-a-service-that-does-not-answer-is-one-problem.md).

  Rule: One service has one problem

    @target @task-service
    Scenario: Four tasks that wait for GitHub give one row and one message
      Given GitHub does not answer
      And 4 tasks need GitHub
      When an hour passes
      Then the queue shows 1 row for GitHub, and it says that 4 tasks wait
      And the inbox holds 1 notice of GitHub
      And the owner's phone got 1 message

    @target @task-service
    Scenario: A service that fails again soon is not told anew
      Given GitHub did not answer for an hour and the owner was told
      When GitHub answers for a minute and then does not answer for an hour
      Then the owner's phone got no other message

    @target @task-service
    Scenario: A problem of a runner is shown on the hub
      Given a hub and a runner "beta" whose provider refuses its login
      When a task of "beta" waits for that provider
      Then the page of the hub shows 1 row for that provider

  Rule: A failure of a service is no failure of a task

    @target @task-service
    Scenario Outline: The tasks go on when the service answers
      Given <what fails> fails 5 times in a row for task 1
      When the service answers again
      Then task 1 goes on
      And the condition "failures_in_row == 0" holds for task 1
      And the inbox holds no question of task 1

      Examples:
        | what fails                     |
        | a read of GitHub               |
        | a push that has no connection  |

    @target @task-routed
    Scenario: A push refused for the content of a branch is a failure of its task
      Given GitHub refuses the push of task 1 for what a file holds
      When the engine steps task 1 until it waits
      Then the queue shows no row for GitHub
      And the worker of task 1 is run again and told the answer of GitHub
      And the inbox holds no question of task 1

    @target @task-service
    Scenario: Four pushes cut off by one outage are one message
      Given git has no connection and 4 tasks come to their push
      When an hour passes
      Then the owner's phone got 1 message
      And the inbox holds no notice of a held write

    @target @task-service
    Scenario: An outage in the middle of filing tasks is no result
      Given GitHub does not answer after the first of 2 tasks of a finding was filed
      When GitHub answers again and the engine steps the finding until it ends
      Then the finding has filed 2 tasks
      And the inbox holds no question of the finding

    @target @task-service
    Scenario: A merge the code host does not allow is no outage
      Given the code host answers 405 to the merge of task 1
      When the engine steps task 1 until it waits
      Then the queue shows no row for GitHub

  Rule: The settings say where a problem is shown

    @target @task-service
    Scenario: A problem is shown only where the settings say
      Given the settings show a problem of GitHub in the queue only
      And GitHub does not answer
      When 2 hours pass
      Then the queue shows 1 row for GitHub
      And the inbox holds no notice of GitHub
      And the owner's phone got no message
