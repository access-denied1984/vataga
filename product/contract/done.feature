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
