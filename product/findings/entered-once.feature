Feature: A finding is entered once per place
  A role's finding is entered only when nobody looks into it yet: not when it restates a failed test of its own task's
  checks, and not when a known finding covers its place.

  Rule: A finding that restates a failed test of its task's checks is not entered

    @target @task-finding-restated
    Scenario Outline: A finding of the worker is checked against the failed tests of its task
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And the test "tests/a.py::test_t1" <how> in the checks of task 1
      And the worker of task 1 answers "done" and notices "<location>" with "<seen>" and "<why>"
      When the engine steps task 1 until it waits
      Then <outcome>

      Examples:
        | how                        | location                 | seen                                | why                   | outcome                                                            |
        | failed                     | tests/a.py:12            | it fails under load                 | a time limit          | no finding was entered                                             |
        | passed only when run again | tests/a.py:12            | it fails under load                 | a time limit          | no finding was entered                                             |
        | failed                     | tests/steps/fleet.py:199 | test_t1 got 200 instead of 409      | the redirect is gone  | no finding was entered                                             |
        | failed                     | docs/adr/0005.md:51      | tests/a.py::test_t1 flags this line | a term of the list    | no finding was entered                                             |
        | failed                     | tests/a.py:25            | test_t2 builds its folder twice     | the fixture is enough | a finding at "tests/a.py:25" was entered with task 1 as its origin |
        | failed                     | vataga/x.py:3            | test_t10 names no reason            | a timing guess        | a finding at "vataga/x.py:3" was entered with task 1 as its origin |

    @target @task-finding-restated
    Scenario: The journal of the task says which test the finding restates
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And the test "tests/a.py::test_t1" failed in the checks of task 1
      And the worker of task 1 answers "done" and notices "tests/a.py:12" with "it fails under load" and "a time limit"
      When the engine steps task 1 until it waits
      And the daemon steps the findings of the repository until they wait
      Then the journal of task 1 notes "a finding of worker was not entered: it restates the failed test tests/a.py::test_t1 of the checks of this task"
      And no orchestrator was started

    @target @task-finding-restated
    Scenario: A failed test of an earlier round of the task counts too
      Given the repository runs the workflows "task" and "finding"
      And the test "tests/a.py::test_t1" failed in the checks of task 1 in its first round
      And the owner stops task 1 and restarts it
      And the worker of task 1 answers "done" and notices "tests/b.py:4" with "test_t1 is flaky" and "a time limit"
      When the engine steps task 1 until it waits
      Then no finding was entered

    @target @task-finding-restated
    Scenario: A failed test of another task does not keep a finding out
      Given the repository runs the workflows "task" and "finding"
      And the test "tests/a.py::test_t1" failed in the checks of task 2
      And the worker of task 1 answers "done" and notices "tests/b.py:4" with "test_t1 is flaky" and "a time limit"
      When the engine steps task 1 until it waits
      Then a finding at "tests/b.py:4" was entered with task 1 as its origin

    @target @task-finding-restated
    Scenario: A finding of the fixer is checked against the failed tests of its pull request
      Given the repository runs the workflows "task", "pr comments" and "finding"
      And the test "tests/a.py::test_t1" failed in the checks of the pull request 7 in "pr comments"
      And the fixer of the pull request 7 answers and notices "tests/b.py:4" with "test_t1 is flaky" and "a time limit"
      When the engine steps the pull request 7 until it waits
      Then no finding was entered

    @target @task-finding-restated
    Scenario: A role of a finding is checked against no task's tests
      Given the repository runs the workflows "task" and "finding"
      And the test "tests/a.py::test_t1" failed in the checks of task 1
      And a finding at "c.py:1" was entered with task 1 as its origin
      And its orchestrator answers and notices "tests/b.py:4" with "test_t1 is flaky" and "a time limit"
      When the daemon steps the findings of the repository until they wait
      Then a finding at "tests/b.py:4" was entered

    @target @task-finding-restated
    Scenario: A finding the owner adds is entered whatever failed in the checks
      Given the repository runs the workflows "task" and "finding"
      And the test "tests/a.py::test_t1" failed in the checks of task 1
      When the owner adds the finding "tests/a.py:12" with "test_t1 fails under load" and "a time limit"
      Then a finding at "tests/a.py:12" was entered

    @target @task-finding-restated
    Scenario Outline: The instructions of a role say a failed test of the checks is not noticed
      When the shipped instructions of the role "<role>" are read
      Then they say that a test that failed in the checks of the task is not noticed

      Examples:
        | role        |
        | worker      |
        | reviewer    |
        | fixer       |
        | qa          |

  Rule: One place is one finding

    @target @task-finding-place
    Scenario Outline: A finding is not entered at the place of an open finding
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And the file "docs/b.md" holds a paragraph on lines 40 to 44 and another on lines 46 to 50
      And a finding at "<first>" was entered and is not ended
      And the worker of task 1 answers "done" and notices "<second>" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then <outcome>

      Examples:
        | first         | second        | outcome                                                             |
        | tests/a.py:12 | tests/a.py:19 | no finding was entered and the finding at "tests/a.py:12" covers it |
        | tests/a.py:12 | tests/a.py:25 | a finding at "tests/a.py:25" was entered with task 1 as its origin  |
        | tests/a.py:12 | tests/a.py:5  | a finding at "tests/a.py:5" was entered with task 1 as its origin   |
        | docs/b.md:41  | docs/b.md:43  | no finding was entered and the finding at "docs/b.md:41" covers it  |
        | docs/b.md:41  | docs/b.md:47  | a finding at "docs/b.md:47" was entered with task 1 as its origin   |
        | data.json:3   | data.json:4   | a finding at "data.json:4" was entered with task 1 as its origin    |

    @target @task-finding-place
    Scenario: A finding at a place whose finding ended with nothing filed is entered again
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and ended with no task filed
      And the worker of task 1 answers "done" and notices "tests/a.py:19" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then a finding at "tests/a.py:19" was entered with task 1 as its origin

    @target @task-finding-place
    Scenario: The place is read from the file as the role saw it
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 on the target
      And the worker of task 1 commits 30 lines above "test_t1", so that it is on lines 40 to 50 in its worktree
      And a finding at "tests/a.py:12" was entered and is not ended
      And the worker of task 1 answers "done" and notices "tests/a.py:45" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding at "tests/a.py:12" covers it

    @target @task-finding-place
    Scenario: The finding the engine entered for one test does not cover another test of the file
      Given the repository runs the workflows "task" and "finding"
      And the checks of the repository run its check command, and its rerun command
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And the engine entered the finding of the flaky test "tests/a.py::test_t1" and it is not ended
      And the test "tests/a.py::test_t2" fails in the check command of task 1
      And run again it is passed on the head and passed on the base
      When the engine steps task 1 until it waits
      Then a finding of the flaky test "tests/a.py::test_t2" was entered

    @target @task-finding-place
    Scenario: An open finding entered before places were recorded covers its place
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered with no place recorded and is not ended
      And the worker of task 1 answers "done" and notices "tests/a.py:19" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding at "tests/a.py:12" covers it
      And the journal of the finding at "tests/a.py:12" records the place "tests/a.py::test_t1"

    @target @task-finding-place
    Scenario: A finding the owner adds is entered at a covered place
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and is not ended
      When the owner adds the finding "tests/a.py:19" with "it looks wrong" and "in other words"
      Then a finding at "tests/a.py:19" was entered

  Rule: A finding the owner stopped covers its place until its code changes on the target

    @target @task-finding-stopped
    Scenario: A finding at the place of a finding the owner stopped is not entered
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and the owner stopped it
      And the worker of task 1 answers "done" and notices "tests/a.py:14" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding at "tests/a.py:12" covers it

    @target @task-finding-stopped
    Scenario Outline: A finding the owner stopped covers nothing once its code changed on the target
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and the owner stopped it
      And <change> on the target since
      And the worker of task 1 answers "done" and notices "tests/a.py:14" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then a finding at "tests/a.py:14" was entered with task 1 as its origin

      Examples:
        | change                      |
        | a line of "test_t1" changed |
        | "test_t1" was removed       |

    @target @task-finding-stopped
    Scenario: A change elsewhere in the file keeps the cover
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and the owner stopped it
      And a line of "test_t2" changed and 5 lines were added above "test_t1" on the target since
      And the worker of task 1 answers "done" and notices "tests/a.py:19" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding at "tests/a.py:12" covers it

    @target @task-finding-stopped
    Scenario: A finding the engine entered for a test and the owner stopped covers the test
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And the engine entered the finding of the flaky test "tests/a.py::test_t1" and the owner stopped it
      And the worker of task 1 answers "done" and notices "tests/a.py:14" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding of the flaky test "tests/a.py::test_t1" covers it

    @target @task-finding-stopped
    Scenario: A finding the owner stopped does not cover the finding the engine enters for a test
      Given the repository runs the workflows "task" and "finding"
      And the checks of the repository run its check command, and its rerun command
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered and the owner stopped it
      And the test "tests/a.py::test_t1" fails in the check command of task 1
      And run again it is passed on the head and passed on the base
      When the engine steps task 1 until it waits
      Then a finding of the flaky test "tests/a.py::test_t1" was entered

    @target @task-finding-stopped
    Scenario: A finding entered before places were recorded gets its place when it is first read
      Given the repository runs the workflows "task" and "finding"
      And the file "tests/a.py" defines "test_t1" on lines 10 to 20 and "test_t2" on lines 22 to 30
      And a finding at "tests/a.py:12" was entered with no place recorded and the owner stopped it
      And the worker of task 1 answers "done" and notices "tests/a.py:15" with "it looks wrong" and "in other words"
      When the engine steps task 1 until it waits
      Then no finding was entered and the finding at "tests/a.py:12" covers it
      And the journal of the finding at "tests/a.py:12" records the place "tests/a.py::test_t1"
