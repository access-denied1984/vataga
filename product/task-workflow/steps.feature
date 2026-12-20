Feature: A task worked step by step
  A task whose body carries a plan is worked one step per run of the worker. Each step is committed and checked by its
  tests; the step runs do not spend the worker's rounds. A task without a plan is worked as before.

  Rule: A plan is read from the task's body

    @target @task-plan-1
    Scenario Outline: The plan of a body
      Given a task body with <section>
      When its plan is read
      Then <outcome>

      Examples:
        | section                                                  | outcome                                   |
        | no section "Steps"                                       | it has no plan and no problem             |
        | a section "Steps" of 3 items, each with a goal and a test | it has a plan of 3 steps                  |
        | a section "Steps" whose second item has no test          | it has no plan and the problem "step 2"   |
        | a section "Steps" whose first item has the size "xl"     | it has no plan and the problem "step 1"   |

    @target @task-plan-1
    Scenario: A card's size becomes its label when it is filed
      Given the repository's cards.size_labels map "m" to "size/m"
      When a card with the size "m" is filed by add tasks
      Then the filed task has the label "size/m"

  Rule: A visit by an edge that does not count spends no round

    @target @task-plan-2
    Scenario: The worker's visits by an uncounted edge do not reach its round limit
      Given a workflow where the worker's result "again" goes back to the worker by an edge that does not count
      And the worker of task 1 answers "again" in its first 4 runs and finishes in its fifth
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 5 times
      And the worker of task 1 has used 1 of its rounds

  Rule: A planned task is worked one step per run, without spending rounds

    @target @task-plan-3
    Scenario: Each step is its own run of the worker, and the round goes on after the last
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 4 steps
      And the worker of task 1 commits each step it is given
      When the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 2, 3 and 4
      And the worker of task 1 has used 1 of its rounds
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-plan-3
    Scenario: A task without a plan is worked in one run
      Given the worker of task 1 finishes
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time

    @target @task-plan-3
    Scenario: A plan the engine cannot read is noted and the task is worked as before
      Given task 1 has a plan whose second step has no test
      And the worker of task 1 finishes
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time
      And the journal of task 1 notes once that its plan was not read

    @target @task-plan-3
    Scenario: A step that commits nothing fails the run
      Given task 1 has a plan of 2 steps
      And the worker of task 1 finishes without a commit in its first run and commits each step it is given after
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "failed"

  Rule: A step is done when its tests pass on a commit the head holds

    @target @task-plan-3
    Scenario: A step whose tests fail is run again, uncounted
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 2 steps
      And the tests of step 1 of task 1 fail after its first run and pass after its second
      And the worker of task 1 commits each step it is given
      When the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 1 and 2
      And the second run of the worker of task 1 was given the failed tests of step 1
      And the worker of task 1 has used 1 of its rounds

    @target @task-plan-3
    Scenario: A step that fails its tries spends a round
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 2 steps
      And the tests of step 1 of task 1 fail after its first 2 runs and pass after its third
      And the worker of task 1 commits each step it is given
      When the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 1, 1 and 2
      And the worker of task 1 has used 2 of its rounds

    @target @task-plan-3
    Scenario: A daemon restarted between steps goes on at the next step
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 3 steps
      And the worker of task 1 commits each step it is given
      And the engine stepped task 1 until step 2 of its worker was started
      When the daemon is restarted
      And the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 2 and 3

    @target @task-plan-3
    Scenario: A task restarted on its kept branch goes on at the step after the held ones
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 3 steps
      And the worker of task 1 commits each step it is given
      And the engine stepped task 1 until step 3 of its worker was started
      When the owner restarts task 1 and keeps its branch
      And the engine steps task 1 until it waits
      Then the runs of the worker of task 1 after the restart were given the step 3

    @target @task-plan-3
    Scenario: A changed plan starts its steps again
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 2 steps
      And the worker of task 1 commits each step it is given
      And the engine stepped task 1 until step 2 of its worker was started
      When the plan of task 1 is changed to 2 other steps
      And the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 2, 1 and 2

    @target @task-plan-3
    Scenario: Without a rerun command a step is done by its commit
      Given task 1 has a plan of 2 steps
      And the worker of task 1 commits each step it is given
      When the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1 and 2
      And the journal of task 1 notes "no rerun command" for each step

    @target @task-plan-3
    Scenario: The worker's round after a review is given no step
      Given the checks of the repository run its check command, and its rerun command
      And task 1 has a plan of 2 steps
      And the worker of task 1 commits each step it is given
      And the reviewer of task 1 asks for a change in its first review and answers "go" in its second
      When the engine steps task 1 until it waits
      Then the runs of the worker of task 1 were given the steps 1, 2 and none

  Rule: Each step chooses its model by its size

    @target @task-plan-4
    Scenario: A small step goes to the model the machine keeps for small steps
      Given the worker may run on "alpha:one" and "beta:two", in that order
      And a model rule removes "alpha:one" when the size is not "s"
      And task 1 has the label "size/m" and a plan of 2 steps, the second of size "s"
      And the worker of task 1 commits each step it is given
      When the engine steps task 1 until it waits
      Then the run of the worker of task 1 given step 1 was on "beta:two"
      And the run of the worker of task 1 given step 2 was on "alpha:one"
