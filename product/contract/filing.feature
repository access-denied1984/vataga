Feature: A task is not started until it keeps the filing contract
  A repository says in its settings which parser reads its tasks and what a task has to hold before it is started. Whoever
  filed the task, the engine starts none that lacks it, and says what is missing.

  Rule: A task is started once it keeps the filing contract

    @target @task-1548
    Scenario: A task that breaks the filing contract is not started, and the owner sees why
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And task 1 is filed with 2 steps, the second without a test, and the size "s"
      When the engine works for 20 minutes
      Then task 1 was not started
      And the owner's inbox says of task 1 "step 2: it has no test"
      And the owner's inbox says of task 1 "the size s does not fit a plan of 2 steps"
      And the owner's queue says of task 1 "step 2: it has no test"
      And nothing was written on task 1

    @target @task-1548
    Scenario: A mended task starts by itself
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And task 1 is filed without a plan
      And the engine has left task 1 alone for 20 minutes
      When task 1 is given a plan of 2 steps, a test for each, and the size "m"
      Then task 1 was not started before it was mended
      And within 20 minutes task 1 is in work
      And the owner's inbox says nothing of task 1

    @target @task-1548
    Scenario: A task that breaks the filing contract holds no other task
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And one task is worked on at a time
      And task 1 is filed without a plan
      And the engine has left task 1 alone for 20 minutes
      And task 2 is filed with 1 step, a test for it, and the size "s"
      When the engine works for 20 minutes
      Then task 1 was not started
      And the work of task 2 is delivered

  Rule: The filing contract asks only for what the parser reads

    @target @task-1548
    Scenario Outline: A filing contract the parser cannot answer is refused with the settings
      Given the repository names <parser>
      When the filing contract asks for <what>
      Then the settings are refused, and the refusal says "<problem>"

      Examples:
        | parser             | what         | problem               |
        | no parser          | a plan       | names no parser       |
        | the parser "steps" | an estimate  | unknown name estimate |

  Rule: The workflow says where a task that does not keep it is shown

    @target @task-1548
    Scenario: A repository has a broken contract told in the queue alone
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the workflow leaves a broken filing contract to the queue
      And task 1 is filed without a plan
      When the engine works for 20 minutes
      Then task 1 was not started
      And the owner's inbox says nothing of task 1
      And the owner's queue says of task 1 "the task has no plan"

    @target @task-1549
    Scenario: A repository has the reasons written on the task and not into the inbox
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the workflow writes a broken filing contract on the task, and not into the inbox
      And task 1 is filed without a plan
      When the engine works for 20 minutes
      Then task 1 was not started
      And one comment was written on task 1, and it says "the task has no plan"
      And the owner's inbox says nothing of task 1
      And the owner's queue says of task 1 "the task has no plan"

    @target @task-1549
    Scenario: A repository has the owner asked about a broken contract
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the workflow asks the owner about a broken filing contract
      And task 1 is filed without a plan
      When the engine works for 20 minutes
      Then task 1 was not started
      And the owner is asked about task 1, and the question says "the task has no plan"

  Rule: The settings name the parser that reads the tasks

    @target @task-1547
    Scenario: A repository brings a parser of its own
      Given a package adds the parser "checklist", which takes each open checkbox for a step
      And the repository names the parser "checklist"
      And the text of task 1 holds 2 open checkboxes
      When the engine works for 20 minutes
      Then the worker of task 1 was given one checkbox at a time

    @target @task-1547
    Scenario: A parser nobody added is refused with the settings
      When the repository names the parser "checklst"
      Then the settings are refused, and the refusal says "no parser 'checklst'"

    @target @task-1547
    Scenario: Without a parser nothing is asked of a task, and it is worked whole
      Given the repository names no parser
      And task 1 is filed with 2 steps, a test for each, and no size
      When the engine works for 20 minutes
      Then the worker of task 1 was given the whole task
