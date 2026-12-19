Feature: Why a run ended
  A run that ended without a valid result says why: its failure kind. A kind outside the model holds the provider or the
  model and runs the step again on the next open model; it is not a failure of the role and asks no question of a task.

  Rule: An adapter says the failure kind of a run that ended without a result

    @target @task-run-failure-1
    Scenario Outline: The Hermes adapter takes the failure kind from the status of the provider's error
      Given a Hermes turn of the worker of task 1 ends with the error "<error>"
      When the run of the worker is read
      Then its result is failed with the failure kind "<kind>"

      Examples:
        | error                                                       | kind        |
        | HTTP 429: You've reached this model's current rate limit    | limit       |
        | HTTP 503: the provider is overloaded                        | unavailable |
        | HTTP 401: invalid api key                                   | auth        |
        | HTTP 413: request too large                                 | too large   |
        | the model returned no tool call                             | client      |

    @target @task-run-failure-1
    Scenario: The Hermes adapter prefers the failure reason Hermes gives
      Given a Hermes turn of the worker of task 1 ends with the failure reason "upstream_rate_limit" and a reset time
      When the run of the worker is read
      Then its result is failed with the failure kind "limit" for the model only
      And its failure holds the reset time

    @target @task-run-failure-1
    Scenario: A failed outcome that names no failure kind is of the kind client
      Given the adapter of the worker of task 1 writes a failed outcome with no failure
      When the run of the worker is read
      Then its result is failed with the failure kind "client"

  Rule: A run refused by its provider holds the provider and the step runs again on the next open model

    @target @task-run-failure-3
    Scenario: A worker refused for a rate limit runs again on the next model and nobody is asked
      Given the models of the worker are "nous:solar" and then "laptop:qwen"
      And the worker of task 1 on "nous:solar" ends with the failure kind "limit"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "laptop:qwen"
      And the journal of task 1 records the worker as aborted for "limit"
      And the inbox holds no question of task 1

    @target @task-run-failure-3
    Scenario: A run refused for a rate limit spends no round of its role
      Given the worker of task 1 ended with the failure kind "limit" 2 times and then finishes
      When the engine steps task 1 until it waits
      Then the inbox holds no question "worker: round limit" of task 1

    @target @task-run-failure-3
    Scenario: A step refused again and again is given to the owner
      Given the worker of task 1 ended with the failure kind "limit" 4 times in a row and ends so again
      When the daemon steps task 1
      Then the inbox holds the question "worker: gave up" of task 1

    @target @task-run-failure-3
    Scenario: A run that left no result is still failed and follows the edge failed
      Given the worker of task 1 ends with the failure kind "no result" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the journal of task 1 holds a failed result of the worker with the failure kind "no result"

    @target @task-run-failure-3
    Scenario: A request too large for the model runs again on the next model of the step
      Given the models of the worker are "nous:solar" and then "laptop:qwen"
      And the worker of task 1 on "nous:solar" ends with the failure kind "too large"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "laptop:qwen"
      And "nous:solar" is not held for the other tasks

    @target @task-run-failure-3
    Scenario: A workflow routes a failure kind by its own edge
      Given the settings hold an edge from the worker to the end "stop" when the failure of the worker is "client"
      And the worker of task 1 ends with the failure kind "client"
      When the engine steps task 1 until it waits
      Then task 1 ended at "stop"

  Rule: A hold closes the provider or the model until it reopens

    @target @task-run-failure-2
    Scenario: A held provider is closed until its reopening
      Given the provider "nous" was held for "limit" for 600 seconds
      When the models of the worker are listed
      Then "nous:solar" is closed as held for "limit" and reopens 600 seconds later
      And the worker is given "laptop:qwen"

    @target @task-run-failure-2
    Scenario: A hold of one model leaves the other models of its provider open
      Given the model "nous:solar" was held for "limit" for the model only
      When the models of the worker are listed
      Then "nous:solar" is closed as held for "limit"
      And "nous:hermes" is open

    @target @task-run-failure-2
    Scenario: A hold again in a row lasts longer, up to its longest
      Given the provider "nous" was held for "limit" 3 times in a row
      When it is held for "limit" again with no reset time
      Then the hold lasts 3600 seconds

    @target @task-run-failure-2
    Scenario: The reset time the adapter gave is the reopening
      When the provider "nous" is held for "limit" with the reset time "07:40"
      Then the hold of "nous" reopens at "07:40"

    @target @task-run-failure-2
    Scenario: A valid result ends the row of holds
      Given the provider "nous" was held for "limit" 3 times in a row
      And a run on "nous:solar" finishes with a valid result
      When it is held for "limit" again with no reset time
      Then the hold lasts 600 seconds

    @target @task-run-failure-2
    Scenario: The owner releases a hold
      Given the provider "nous" was held for "auth"
      When the owner runs "vataga engine providers release nous"
      Then "nous:solar" is open

    @target @task-run-failure-2
    Scenario: A failure kind that is not known stops the load
      Given the settings hold the table "run_failures.timeout"
      When the settings are loaded
      Then the load stops with a problem that names "run_failures.timeout"

  Rule: The owner is told of a hold only when it holds work back

    @target @task-run-failure-4
    Scenario: A hold with an open model left tells the owner nothing
      Given the provider "nous" is held for "limit" and "laptop:qwen" is open
      When the daemon steps
      Then the inbox holds no notice "models held"

    @target @task-run-failure-4
    Scenario: A role with every model held gives one notice that closes by itself
      Given the models of the orchestrator are "nous:solar" and "laptop:qwen"
      And the provider "nous" is held for "limit" until "07:40" and the provider "laptop" is down
      And 3 findings wait for the orchestrator
      When the daemon steps
      Then the inbox holds one notice "models held: orchestrator waits until 07:40"
      And the inbox holds no question of the findings
      When the hold of "nous" reopens
      And the daemon steps
      Then the inbox holds no notice "models held"

    @target @task-run-failure-4
    Scenario: A refused login is told at once
      When the provider "nous" is held for "auth"
      And the daemon steps
      Then the inbox holds the notice "nous: held: auth"

  Rule: The work of an interrupted run goes on in its session

    @target @task-run-failure-5
    Scenario: A worker held for a rate limit goes on in its session on the next model
      Given the models of the worker are "nous:solar" and then "nous:hermes"
      And the worker of task 1 on "nous:solar" ends with the failure kind "limit" for the model only in the session "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "nous:hermes" resuming the session "s1"
      And its prompt says that its last turn was cut off by "limit"

    @target @task-run-failure-5
    Scenario: A worker that moves to another adapter starts afresh
      Given the models of the worker are "nous:solar" and then "claude:sonnet"
      And the worker of task 1 on "nous:solar" ends with the failure kind "limit" in the session "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "claude:sonnet" with no session to resume
