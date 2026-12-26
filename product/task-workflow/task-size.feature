Feature: The size of a task
  A task is cut by whoever files it. The worker does the task it is given, whole, or asks.

  @doc
  Rule: A task is one mechanism with one result
    A task holds one mechanism and has one result. Its code and the examples that check it land in one pull request.
    A design, the triage role and the splitter of a remainder cut tasks by this rule; so does the owner. What the engine can check of it is a filing contract
    (`product/contract/filing.feature`); whether the task is one mechanism takes a reader.

  Rule: The worker finishes a task whole or asks

    @task-1142
    Scenario: The worker may finish only with done or a question
      Given task 1 is taken
      When the engine starts the worker of task 1
      Then the worker of task 1 is told to finish with "done" or "ask_owner"

    @task-1142
    Scenario: A worker that answers split anyway files no task
      Given cards are filed without asking
      And the worker of task 1 answers "split" with two parts
      When the engine steps task 1 until it waits
      Then no task is filed for task 1
      And the owner is asked about the worker of task 1

    @task-1142
    Scenario Outline: A shipped workflow has no step that cuts a task
      When the shipped workflow "<workflow>" is read
      Then no edge of it leads from the worker to the splitter
      And it has no step "split task"

      Examples:
        | workflow   |
        | task       |
        | task local |

  Rule: A task too big for one pull request is a question

    @task-1142
    Scenario: An answer that leaves the rest as a remainder files it as a task of its own
      Given the orchestrator answers the questions of task 1
      And cards are filed without asking
      And the worker of task 1 asks "the task holds two mechanisms"
      And the orchestrator answers with the remainder "show the export errors in the list"
      When the engine steps task 1 until it waits
      Then a task is filed for the remainder "show the export errors in the list" by "add tasks"
      And the worker of task 1 is run again with the answer

    @target @task-1583
    Scenario: The splitter is told what its task lacks before anything is filed
      Given the orchestrator answers the questions of task 1
      And cards are filed without asking
      And the repository asks every task for a plan
      And the worker of task 1 asks "the task holds two mechanisms"
      And the orchestrator answers with the remainder "show the export errors in the list"
      And task 1 has a plan of one step
      When the engine steps task 1 until it waits
      Then the splitter is told "the task has no plan", and nothing is filed for the remainder
