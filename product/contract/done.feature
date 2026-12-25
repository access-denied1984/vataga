Feature: A task is done when its examples are on

  Rule: A task is not merged while its own examples are off

    @target @task-1526
    Scenario: A task that leaves its example off goes back to its worker
      Given task 1 has an example that is not built yet
      And the worker of task 1 leaves the example off
      When the engine works for 20 minutes
      Then the work of task 1 is not delivered
      And the worker of task 1 was started again and told "product/basket.feature"

    Scenario: A task that turns its example on is merged
      Given task 1 has an example that is not built yet
      And the worker of task 1 turns the example on
      When the engine works for 20 minutes
      Then the work of task 1 is delivered

    @target @task-1526
    Scenario: The last part of a split task answers for the examples of the whole
      Given task 1 was split into tasks 2 and 3, and has an example that is not built yet
      And task 3 is done
      And the worker of task 2 leaves the example off
      When the engine works for 20 minutes
      Then the work of task 2 is not delivered
      And the worker of task 2 was started again and told "product/basket.feature"

    Scenario: A part that is not the last may leave the examples of the whole off
      Given task 1 was split into tasks 2 and 3, and has an example that is not built yet
      And the worker of task 2 leaves the example off
      When the engine works for 20 minutes
      Then the work of task 2 is delivered
