Feature: The branch of a task
  The name of a task's branch is made once, when the task is taken, and does not change after.

  Rule: The name is made once and is read from the journal

    @target @task-stack-1
    Scenario: The name is in the journal
      Given the tracker shows task 1 with the title "Fix the list"
      When the engine takes task 1
      Then the journal of task 1 names the branch "feat/sp-1/fix-the-list"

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
    Scenario: A task begun before the names were journalled keeps the branch it has
      Given the journal of task 1 names the branch "feat/sp-1/old-title" only in its started entries
      When the engine steps task 1
      Then task 1 still works on "feat/sp-1/old-title"

  Rule: A title that is not English makes the name of its number alone

    @target @task-stack-1
    Scenario: A Russian title gives the number alone
      Given the tracker shows task 1 with the title "Исправить список"
      When the engine takes task 1
      Then the journal of task 1 names the branch "feat/sp-1"

    @target @task-stack-1
    Scenario: A title of Russian and English words gives the number alone
      Given the tracker shows task 1 with the title "Поправить CSS у кнопки"
      When the engine takes task 1
      Then the journal of task 1 names the branch "feat/sp-1"

    @target @task-stack-1
    Scenario: An epic with a Russian title gets the epic branch of its number alone
      Given epic 9 has the title "Новый бэкенд" and epic branches are on
      When the engine makes the epic branch of epic 9
      Then the journal of epic 9 names the epic branch "epic/9"
