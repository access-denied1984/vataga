Feature: The boundary check
  New code lives in a module per context, in three layers that depend inward.
  The boundary check runs with the tests and in CI.

  Rule: A module uses another module only through its use cases

    @target @task-plan-1
    Example: A module that imports the domain of another module fails the check
      Given the contexts list the modules "plan" and "other"
      And "other" imports the domain of "plan"
      When the boundary check runs
      Then it fails, naming "other" and the domain of "plan"

    @target @task-plan-1
    Example: A module that calls a use case of another module passes the check
      Given the contexts list the modules "plan" and "other"
      And "other" imports the application layer of "plan"
      When the boundary check runs
      Then it passes

  Rule: Layers depend inward

    @target @task-plan-1
    Scenario Outline: An import against the direction of the layers fails the check
      Given the contexts list the module "plan"
      And the <from> layer of "plan" imports <to>
      When the boundary check runs
      Then it fails, naming the <from> layer of "plan"

      Examples:
        | from        | to                         |
        | domain      | the application of "plan"  |
        | domain      | the adapters of "plan"     |
        | domain      | the legacy module "engine" |
        | application | the adapters of "plan"     |

  Rule: Legacy code is not checked

    @target @task-plan-1
    Example: Legacy code that imports anything passes the check
      Given the contexts list the module "plan" and the legacy module "engine"
      And "engine" imports the domain of "plan"
      When the boundary check runs
      Then it passes

  Rule: Every folder of code is a listed module or legacy

    @target @task-plan-1
    Example: A folder that the contexts do not list fails the check
      Given the contexts list the module "plan"
      And a folder "extra" of code is not in the contexts
      When the boundary check runs
      Then it fails, naming "extra"
