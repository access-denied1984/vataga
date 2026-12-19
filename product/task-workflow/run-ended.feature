Feature: Why a run ended
  A run that ended without a valid result says why: its failure kind. A kind outside the model holds the provider or the
  model and runs the step again on the next open model; it is not a failure of the role and asks no question of a task.

  Rule: An adapter says the failure kind of a run that ended without a result

    @target @task-run-failure-1
    Scenario Outline: The Hermes adapter takes the failure kind from the classification Hermes gives
      Given a Hermes turn of the worker of task 1 ends with the error code "<code>"
      When the run of the worker is read
      Then its result is failed with the failure kind "<kind>" and the scope "<scope>"

      Examples:
        | code                | kind        | scope    |
        | rate_limit          | limit       | none     |
        | upstream_rate_limit | limit       | model    |
        | free_plan_limit     | limit       | provider |
        | usage_window        | limit       | provider |
        | free_tier_rate_limited | limit    | provider |
        | free_tier_at_capacity | unavailable | none   |
        | overloaded          | unavailable | none     |
        | auth_permanent      | auth        | provider |
        | model_entitlement   | auth        | model    |
        | context_overflow    | too large   | model    |
        | format_error        | client      | none     |

    @target @task-run-failure-1
    Scenario: The Hermes adapter takes the reset time Hermes gives
      Given a Hermes turn of the worker of task 1 ends with the error code "rate_limit" and the reset time "07:40"
      When the run of the worker is read
      Then its failure reopens at "07:40"

    @target @task-run-failure-1
    Scenario: The Hermes adapter falls back to the status of the provider's error
      Given a Hermes turn of the worker of task 1 ends with the error "HTTP 429: rate limited" and no classification
      When the run of the worker is read
      Then its result is failed with the failure kind "limit" and the scope "none"

    @target @task-run-failure-1
    Scenario: The Claude adapter takes a rejected limit window as a limit of the provider
      Given a Claude run of the worker of task 1 gets a rejected rate limit event that resets at "07:40" and ends with an error
      When the run of the worker is read
      Then its result is failed with the failure kind "limit" and the scope "provider"
      And its failure reopens at "07:40"

    @target @task-run-failure-1
    Scenario: The Codex adapter takes a spent usage limit as a limit of the provider
      Given a Codex turn of the worker of task 1 fails with the error "usageLimitExceeded"
      When the run of the worker is read
      Then its result is failed with the failure kind "limit" and the scope "provider"

    @target @task-run-failure-1
    Scenario: A failed outcome that names no failure kind is of the kind client
      Given the adapter of the worker of task 1 writes a failed outcome with no failure
      When the run of the worker is read
      Then its result is failed with the failure kind "client" and the scope "none"

    @target @task-run-failure-1
    Scenario: A run killed before its outcome still names its session
      Given the Hermes turn of the worker of task 1 named the session "s1"
      When the process of the worker is killed and leaves no exit code
      And the run of the worker is read
      Then its result names the session "s1"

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
    Scenario: A step that waits for a held model makes no entry
      Given the provider "nous" is held for "limit" and every model of the worker is of "nous"
      When the daemon steps task 1 10 times
      Then the journal of task 1 holds no new aborted entry of the worker
      And the inbox holds no question of task 1

    @target @task-run-failure-3
    Scenario: A run that left no result is still failed and follows the edge failed
      Given the settings hold an edge from the worker back to the worker when the result of the worker is failed
      And the worker of task 1 ends with the failure kind "no result" in its first run and finishes in its second
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 2 times
      And the journal of task 1 holds a failed result of the worker with the failure kind "no result"

    @target @task-run-failure-3
    Scenario: A request too large for the model runs again on the next model of the step
      Given the models of the worker are "nous:solar" and then "laptop:qwen"
      And the worker of task 1 on "nous:solar" ends with the failure kind "too large"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "laptop:qwen"
      And "nous:solar" is open for the worker of task 2

    @target @task-run-failure-3
    Scenario: A request too large for every model of the step is failed
      Given the models of the worker are "nous:solar" and then "laptop:qwen"
      And the worker of task 1 ends with the failure kind "too large" on each of them
      When the engine steps task 1 until it waits
      Then the journal of task 1 holds a failed result of the worker with the failure kind "too large"

    @target @task-run-failure-3
    Scenario: A valid result of a role clears the row of holds of its model
      Given the provider "nous" was held for "limit" 3 times in a row and has reopened
      When the worker of task 1 on "nous:solar" finishes with a valid result
      Then the streak of the hold of "nous" is 0

    @target @task-run-failure-3
    Scenario: A workflow routes a failure kind by its own edge
      Given the settings hold an edge from the worker to the end "stop" when the failure of the worker is "client"
      And the worker of task 1 ends with the failure kind "client"
      When the engine steps task 1 until it waits
      Then task 1 ended at "stop"

    @target @task-run-failure-3
    Scenario: A result the engine finds invalid is of the kind client
      Given the worker of task 1 leaves a result whose verdict is not one of its verdicts
      When the engine steps task 1 until it waits
      Then the journal of task 1 holds a failed result of the worker with the failure kind "client"

  Rule: A hold closes the provider or the model until it reopens

    @target @task-run-failure-2
    Scenario: A held provider is closed until its reopening
      Given the provider "nous" was held for "limit" for 600 seconds
      When the models of the worker are listed
      Then "nous:solar" is closed as held for "limit" and reopens 600 seconds later
      And the worker is given "laptop:qwen"

    @target @task-run-failure-2
    Scenario: A limit with no scope closes every model of its provider
      When the model "nous:solar" ends a run with the failure kind "limit" and the scope "none"
      Then "nous:solar" is closed as held for "limit"
      And "nous:hermes" is closed as held for "limit"

    @target @task-run-failure-2
    Scenario: A hold of one model leaves the other models of its provider open
      When the model "nous:solar" ends a run with the failure kind "limit" and the scope "model"
      Then "nous:solar" is closed as held for "limit"
      And "nous:hermes" is open

    @target @task-run-failure-2
    Scenario: A hold again in a row lasts longer, up to its longest
      Given the provider "nous" was held for "limit" 3 times in a row
      When it is held for "limit" again with no reset time
      Then the hold lasts 3600 seconds

    @target @task-run-failure-2
    Scenario: Runs refused at the same time make one hold
      Given two runs on "nous:solar" started before the provider "nous" was held for "limit"
      When both end with the failure kind "limit" and no reset time
      Then the hold of "nous" lasts 600 seconds and its streak is 1

    @target @task-run-failure-2
    Scenario: The reset time the adapter gave is the reopening
      When the provider "nous" is held for "limit" with the reset time "07:40"
      Then the hold of "nous" reopens at "07:40"

    @target @task-run-failure-2
    Scenario: A valid result ends the row of holds
      Given the provider "nous" was held for "limit" 3 times in a row
      And the streak of the holds of "nous:solar" is cleared
      When it is held for "limit" again with no reset time
      Then the hold lasts 600 seconds

    @target @task-run-failure-2
    Scenario: A refused login holds until the owner releases it, whatever its scope
      When the model "nous:solar" ends a run with the failure kind "auth" and the scope "model"
      Then "nous:solar" is closed as held for "auth" with no reopening
      When the owner runs "vataga engine providers release nous:solar"
      Then "nous:solar" is open

    @target @task-run-failure-2
    Scenario: The owner sees the holds with the providers
      Given the provider "nous" was held for "limit" until "07:40"
      When the owner runs "vataga engine providers"
      Then its output shows "nous" held for "limit" until "07:40"

    @target @task-run-failure-2
    Scenario: A notice for a kind that holds nothing stops the load
      Given the settings set "run_failures.client.notice" to "always"
      When the settings are loaded
      Then the load stops with a problem that names "run_failures.client.notice"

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
      Then the inbox holds no notice "held: nous"

    @target @task-run-failure-4
    Scenario: A role with every model held gives one notice per hold that closes by itself
      Given the models of the orchestrator are "nous:solar" and "nous:hermes"
      And the model "nous:solar" is held for "limit" until "07:40"
      And the model "nous:hermes" is held for "unavailable" until "07:20"
      And 3 findings wait for the orchestrator
      When the daemon steps
      Then the inbox holds the notice "held: nous:solar: limit until 07:40"
      And the inbox holds the notice "held: nous:hermes: unavailable until 07:20"
      And the inbox holds no question of the findings
      And the inbox holds no notice of the findings
      When the hold of "nous:hermes" reopens
      And the daemon steps
      Then the inbox holds no notice "held: nous:hermes"
      And the inbox holds no notice "held: nous:solar"

    @target @task-run-failure-4
    Scenario: A hold's notice leaves the GitHub rate-limit notice as it was
      Given journal 0 of the repository holds the GitHub rate-limit notice
      And the provider "nous" is held for "limit" and every model of the orchestrator is of "nous"
      And a finding waits for the orchestrator
      When the daemon steps
      And the hold of "nous" reopens
      And the daemon steps
      Then the inbox holds the GitHub rate-limit notice
      When GitHub's reset time has passed
      And the daemon steps
      Then the inbox holds no notice

    @target @task-run-failure-4
    Scenario: A refused login is told at once
      When the provider "nous" is held for "auth"
      And the daemon steps
      Then the inbox holds the notice "held: nous: auth"

    @target @task-run-failure-4
    Scenario: A notice the owner has seen is not opened again for the same hold
      Given the provider "nous" is held for "auth" and the inbox holds the notice "held: nous: auth"
      When the owner answers "seen" to it
      And the daemon steps 3 times
      Then the inbox holds no notice "held: nous"

  Rule: The work of an interrupted run goes on in its session

    @target @task-run-failure-5
    Scenario: A worker held for a rate limit goes on in its session on the next model
      Given the models of the worker are "nous:solar" and then "nous:hermes"
      And the worker of task 1 on "nous:solar" ends with the failure kind "limit" for the model only in the session "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "nous:hermes" resuming the session "s1"
      And its prompt says that its last turn was cut off by "limit"

    @target @task-run-failure-5
    Scenario: A lost worker goes on in its session
      Given the Hermes turn of the worker of task 1 named the session "s1"
      And the process of the worker is killed and leaves no exit code
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started resuming the session "s1"

    @target @task-run-failure-5
    Scenario: A worker that moves to another adapter starts afresh
      Given the models of the worker are "nous:solar" and then "claude:sonnet"
      And the worker of task 1 on "nous:solar" ends with the failure kind "limit" in the session "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "claude:sonnet" with no session to resume

    @target @task-run-failure-5
    Scenario: A request too large starts afresh on the next model
      Given the models of the worker are "nous:solar" and then "nous:hermes"
      And the worker of task 1 on "nous:solar" ends with the failure kind "too large" in the session "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started on "nous:hermes" with no session to resume

    @target @task-run-failure-5
    Scenario: A resumed session that grew too large is not resumed again
      Given the worker of task 1 on "nous:solar" ended with the failure kind "limit" in the session "s1"
      And its resumed run on "nous:hermes" ended with the failure kind "too large"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started with no session to resume

    @target @task-run-failure-5
    Scenario: A session the client will not resume starts afresh once
      Given the worker of task 1 is to resume the session "s1"
      And the client refuses to resume "s1"
      When the engine steps task 1 until the worker is started again
      Then the worker of task 1 is started with no session to resume
      And the journal of task 1 holds no failed result of the worker
