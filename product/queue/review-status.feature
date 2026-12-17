Feature: The status for review
  Where the tracker has a status for review, the engine sets it when the pull request is opened and again when a task
  with an open pull request is taken again. Where it has none, the engine leaves the status alone.

  Rule: A task whose pull request is opened shows the status for review

    @target @task-stack-7
    Scenario: The status for review is set when the pull request is opened
      Given the tracker of the repository has a status for review
      When the engine steps task 1 until it waits
      Then the tracker shows task 1 with the status for review

    @target @task-stack-7
    Scenario: A tracker with no status for review keeps the status taken
      Given the tracker of the repository has no status for review
      When the engine steps task 1 until it waits
      Then the tracker shows task 1 with the status taken
      And the engine never asked the tracker for a status it has not got

  Rule: A task taken again with an open pull request returns to the status for review

    @target @task-stack-7
    Scenario: A restarted task that keeps its branch and its open pull request
      Given the tracker of the repository has a status for review
      And task 1 has an open pull request and the owner stopped it
      When the owner restarts task 1 and keeps its branch
      And the engine takes task 1 again
      Then the tracker shows task 1 with the status for review

    @target @task-stack-7
    Scenario: A restarted task on a fresh branch is taken as before
      Given the tracker of the repository has a status for review
      And task 1 has an open pull request and the owner stopped it
      When the owner restarts task 1
      And the engine takes task 1 again
      Then the tracker shows task 1 with the status taken

    @target @task-stack-7
    Scenario: A task whose pull request was merged is taken as before
      Given the tracker of the repository has a status for review
      And the pull request of task 1 was merged and the owner stopped it
      When the owner restarts task 1 and keeps its branch
      And the engine takes task 1 again
      Then the tracker shows task 1 with the status taken
