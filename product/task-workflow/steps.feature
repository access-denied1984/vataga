Feature: A task worked step by step
  A task whose body carries a plan is worked one step per agent run, each step committed with its trailer and checked
  by its tests, inside one run of the worker. A task without a plan is worked as before.

  Rule: A planned task is worked one step at a time

    @target @task-plan-1
    Scenario: Each step of a plan is its own agent run, and the round goes on after the last
      Given task 1 has a plan of 3 steps
      And the checks of the repository run its check command, and its rerun command
      And the worker of task 1 commits each step it is given with its trailer
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time with 3 agent runs
      And the agent runs of the worker of task 1 were given the steps 1, 2 and 3
      And the head of task 1 holds the trailers "Step: 1/3", "Step: 2/3" and "Step: 3/3"
      And the inbox holds no question of task 1 but the owner's yes on merge

    @target @task-plan-1
    Scenario: A task without a plan is worked in one agent run
      Given the worker of task 1 finishes
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time with 1 agent run

    @target @task-plan-1
    Scenario: A plan the engine cannot read is noted and the task is worked as before
      Given task 1 has a plan whose second step has the size "xl"
      And the worker of task 1 finishes
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time with 1 agent run
      And the journal of task 1 notes that its plan was not read

  Rule: A step is done when its commit is there and its tests pass

    @target @task-plan-1
    Scenario: A step whose tests fail is run again
      Given task 1 has a plan of 2 steps
      And the checks of the repository run its check command, and its rerun command
      And the tests of step 1 of task 1 fail after its first agent run and pass after its second
      And the worker of task 1 commits each step it is given with its trailer
      When the engine steps task 1 until it waits
      Then the worker of task 1 was run 1 time with 3 agent runs
      And the second agent run of the worker of task 1 was given step 1 with the failed tests

    @target @task-plan-1
    Scenario: A step that fails its tries fails the worker
      Given task 1 has a plan of 2 steps
      And the checks of the repository run its check command, and its rerun command
      And the tests of step 1 of task 1 fail after every agent run
      And the worker of task 1 commits each step it is given with its trailer
      When the engine steps task 1 until the worker is started again
      Then the first run of the worker of task 1 ended "failed" naming step 1 of 2
      And the first run of the worker of task 1 had 2 agent runs

    @target @task-plan-1
    Scenario: A step's question ends the worker's run
      Given the orchestrator answers the questions of the repository
      And task 1 has a plan of 3 steps
      And the worker of task 1 commits step 1 with its trailer and asks "which key?" with the options "a" and "b" on step 2
      When the engine steps task 1 until it waits
      Then the first run of the worker of task 1 ended "ask_owner"
      And the orchestrator was started for task 1

  Rule: The steps done are read from git

    @target @task-plan-1
    Scenario: A daemon restarted between steps goes on at the next step
      Given task 1 has a plan of 3 steps
      And the worker of task 1 commits each step it is given with its trailer
      And the engine stepped task 1 until step 2 of its worker was started
      When the daemon restarts
      And the engine steps task 1 until it waits
      Then the agent runs of the worker of task 1 were given the steps 1, 2 and 3

    @target @task-plan-1
    Scenario: The worker's round after a review is one agent run
      Given task 1 has a plan of 2 steps
      And the worker of task 1 commits each step it is given with its trailer
      And the reviewer of task 1 asks for a change in its first review and answers "go" in its second
      When the engine steps task 1 until it waits
      Then the second run of the worker of task 1 had 1 agent run
      And the second run of the worker of task 1 was given no step

  Rule: Each step chooses its model by its size

    @target @task-plan-2
    Scenario: A small step goes to the model the machine keeps for small steps
      Given the worker may run on "alpha:one" and "beta:two", in that order
      And a model rule removes "alpha:one" when the size is not "s"
      And task 1 has the label "size/m" and a plan of 2 steps, the second of size "s"
      And the worker of task 1 commits each step it is given with its trailer
      When the engine steps task 1 until it waits
      Then the agent run of step 1 of task 1 was on "beta:two"
      And the agent run of step 2 of task 1 was on "alpha:one"
