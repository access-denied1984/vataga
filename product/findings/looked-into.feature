Feature: A finding is looked into
  A role may report what it noticed outside its task (`noticed`: location, what was seen, why it looks wrong). Each such
  finding is looked into by the workflow `finding`, or the owner learns that it was not.

  Rule: A repository runs the workflow `finding` unless its list leaves it out

    @target @task-1153
    Scenario: The shipped settings enable the workflow finding
      When the shipped settings are loaded
      Then a repository with no list of its own runs the workflow "finding"

    @target @task-1153
    Scenario: A finding the worker notices is looked into by the orchestrator
      Given the worker of task 1 answers "done" and notices "vataga/engine/run.py:2077" with "the finding is dropped" and "the owner never sees it"
      When the engine steps task 1 until it waits
      And the daemon steps the findings of the repository until they wait
      Then a finding at "vataga/engine/run.py:2077" was entered with task 1 as its origin
      And the orchestrator was started for that finding

  Rule: The agents of a finding take a slot like the agents of a task

    @target @task-1162
    Scenario: A finding waits for a free slot
      Given the repository runs the workflows "task" and "finding"
      And the queue runs at most 1 agent at once
      And task 2 has a running agent
      And a finding at "a.py:1" was entered
      When the daemon takes a step
      Then no agent was started for the finding

    @target @task-1162
    Scenario: A finding that waits for the owner holds no slot
      Given the repository runs the workflows "task" and "finding"
      And the queue runs at most 1 agent at once
      And a finding at "a.py:1" waits for the owner
      And task 2 is in Now
      When the daemon takes a step
      Then an agent was started for task 2

  Rule: A finding that nothing looks into reaches the owner

    @target @task-1154
    Scenario: The findings of a repository that runs no workflow for findings are shown in one notice
      Given the repository runs only the workflow "task"
      And the worker of task 1 answers "done" and notices "a.py:1" with "one" and "first" and "b.py:2" with "two" and "second"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "findings not looked into" of the repository
      And its output says that 2 findings were not looked into
      And its output names "a.py:1" and "b.py:2"

    @target @task-1154
    Scenario: A finding whose location has no line is shown with why it was refused
      Given the repository runs the workflows "task" and "finding"
      And the worker of task 1 answers "done" and notices "tests/live/test_browser_secrets.py" with "it fails" and "no browser"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "findings not looked into" of the repository
      And its output names "tests/live/test_browser_secrets.py" and "location must be file:line"
      And no finding was entered

    @target @task-1154
    Scenario Outline: An item that is no finding is shown with why
      Given the repository runs the workflows "task" and "finding"
      And the worker of task 1 answers "done" and notices <item>
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "findings not looked into" of the repository
      And its output names "<why>"

      Examples:
        | item                                   | why                              |
        | the line "the browser is not installed" | a finding is {location, seen, why} |
        | "it fails" and "no browser" with no location | location must be said        |

    @target @task-1154
    Scenario: Only the findings not looked into are counted
      Given the repository runs the workflows "task" and "finding"
      And the worker of task 1 answers "done" and notices "a.py:1" with "one" and "first" and "b.py" with "two" and "second"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then a finding at "a.py:1" was entered with task 1 as its origin
      And the inbox holds one notice "findings not looked into" of the repository
      And its output says that 1 finding was not looked into
      And its output names "b.py"

    @target @task-1154
    Scenario: The same finding noticed twice is listed once
      Given the repository runs only the workflow "task"
      And the worker and the reviewer of task 1 each notice "a.py:1" with "one" and "first"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "findings not looked into" of the repository
      And its output says that 1 finding was not looked into

    @target @task-1154
    Scenario: A long list is cut
      Given the repository runs only the workflow "task"
      And the repository's findings.notice_lines is 2
      And the worker of task 1 answers "done" and notices "a.py:1", "b.py:2" and "c.py:3"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then its output says that 3 findings were not looked into
      And its output names "a.py:1" and "b.py:2" and "… and 1 more"

    @target @task-1154
    Scenario: After the owner has seen the notice the next finding opens a new one
      Given the repository runs only the workflow "task"
      And the finding "a.py:1" was not looked into and the owner has answered "seen" to its notice
      And the worker of task 1 answers "done" and notices "c.py:3" with "three" and "third"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds one notice "findings not looked into" of the repository
      And its output says that 1 finding was not looked into
      And its output names "c.py:3" and not "a.py:1"

    @target @task-1154
    Scenario: A finding added to an open notice sends nothing to the phone
      Given the repository runs only the workflow "task"
      And the worker of task 1 answers "done" and notices "a.py:1" with "one" and "first"
      And the worker of task 2 answers "done" and notices "b.py:2" with "two" and "second"
      When the engine steps task 1 until it waits
      And the daemon tells the owner's phone
      And the engine steps task 2 until it waits
      And the daemon tells the owner's phone
      Then the owner's phone got one message about findings not looked into

    @doc
    Scenario: A finding that was listed is not entered later
      Given the repository runs only the workflow "task"
      And the finding "a.py:1" was not looked into
      When the repository runs the workflows "task" and "finding"
      And the daemon steps the findings of the repository until they wait
      Then no finding was entered

    @target @task-1154
    Scenario: A repository may keep its findings in the journal without a notice
      Given the repository runs only the workflow "task"
      And the repository's findings.not_looked_into is "journal"
      And the worker of task 1 answers "done" and notices "a.py:1" with "one" and "first"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds no notice "findings not looked into"
      And journal 0 of the repository records the finding "a.py:1" as not looked into

  Rule: The notice of findings leaves the daemon's own notices open

    @target @task-1154
    Scenario: The notice of findings leaves the daemon's own notices open
      Given the repository runs only the workflow "task"
      And journal 0 of the repository holds an open notice that nothing has started
      And the worker of task 1 answers "done" and notices "a.py:1" with "one" and "first"
      When the engine steps task 1 until it waits
      And the owner opens the inbox
      Then the inbox holds the notice that nothing has started and the notice "findings not looked into"

    @target @task-1154
    Scenario: The owner's seen of the notice of findings keeps the daemon's own notice open
      Given the repository runs only the workflow "task"
      And journal 0 of the repository holds an open notice that nothing has started
      And the finding "a.py:1" was not looked into and the owner has answered "seen" to its notice
      When the daemon checks that nothing has started
      Then journal 0 of the repository holds one notice that nothing has started, still open

    @target @task-1154
    Scenario: A question of a task that carries a token still holds the task
      Given the repository runs only the workflow "task"
      And the journal of task 1 holds an open question of a guard with its token
      When the daemon takes a step
      Then task 1 was not stepped

  Rule: A role names a line for each finding

    @target @task-1163
    Scenario Outline: The instructions of a role say how a finding names its line
      When the shipped instructions of the role "<role>" are read
      Then they say that a failing test is named by the line of its def
      And they say that a file as a whole is named by its line 1

      Examples:
        | role        |
        | worker      |
        | reviewer    |
        | fixer       |
        | qa          |
        | pr-reviewer |
        | splitter    |
