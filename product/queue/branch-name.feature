Feature: The branch of a task
  The name of a task's branch is made by the round's step branch, journalled there, and read from the journal after.
  A title renamed in the tracker does not move the branch.

  Rule: The name is made once and is read from the journal

    @target @task-stack-1
    Scenario: The name is in the journal of the step branch
      Given the tracker shows task 1 with the title "Fix the list"
      When the engine steps task 1 until it waits
      Then the step branch of task 1 names the branch "feat/sp-1/fix-the-list"

    @target @task-stack-1
    Scenario: A task renamed during the work keeps its branch and its pull request
      Given task 1 is in work on its branch with an open pull request
      When task 1 is renamed in the tracker
      And the engine steps task 1 until it waits
      Then task 1 still works on the branch its journal names
      And no second pull request was opened for task 1

    @target @task-stack-1
    Scenario: A blocker renamed in the tracker is found by the branch its journal names
      Given task 2 is blocked by task 1 and task 1 has an open pull request
      When task 1 is renamed in the tracker
      And the daemon reads task 2
      Then task 2 starts on the branch of task 1

    @target @task-stack-1
    Scenario: A blocker that works on another machine is found by the name its title gives
      Given task 2 is blocked by task 1
      And task 1 works on the machine alpha with an open pull request
      And task 2 is held by the machine beta
      When beta reads task 2
      Then task 2 starts on the branch of task 1

    @target @task-stack-1
    Scenario: The hub finds a blocker renamed on a runner by the branch its journal names
      Given task 2 is blocked by task 1
      And task 1 works on the machine alpha with an open pull request
      And task 1 is renamed in the tracker
      When the hub reads task 2
      Then task 2 starts on the branch of task 1

    @target @task-stack-1
    Scenario: A task begun before the names were journalled keeps the branch it has
      Given the journal of task 1 names the branch "feat/sp-1/old-title" only in its started entries
      When the engine steps task 1
      Then task 1 still works on "feat/sp-1/old-title"

    @target @task-stack-1
    Scenario: A task blocked before its round begins writes nothing to its journal
      Given task 2 is blocked by task 1 and task 1 has no pull request
      When the daemon dispatches
      Then the journal of task 2 is empty
      And task 2 shows as waiting: blocked by task 1

  Rule: A title with a letter outside a to z makes the name of its number alone

    @target @task-stack-1
    Scenario Outline: A title that is not plain English letters gives the number alone
      Given the tracker shows task 1 with the title "<title>"
      When the engine steps task 1 until it waits
      Then the step branch of task 1 names the branch "feat/sp-1"

      Examples:
        | title                  |
        | Исправить список       |
        | Поправить CSS у кнопки |
        | Café au lait           |
        | 123                    |
        | !!!                    |

    @target @task-stack-1
    Scenario: An epic with a Russian title gets the epic branch of its number alone
      Given epic 9 has the title "Новый бэкенд" and epic branches are on
      When the engine makes the epic branch of epic 9
      Then the journal of epic 9 names the epic branch "epic/9"

    @target @task-stack-1
    Scenario: An epic whose id is not a number gets the epic branch of its id
      Given the epics of the repository have ids of letters and digits
      And epic "k3x9q" has the title "Новый бэкенд" and epic branches are on
      When the engine makes the epic branch of epic "k3x9q"
      Then the journal of epic "k3x9q" names the epic branch "epic/k3x9q"
