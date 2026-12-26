Feature: The levels of the tests
  A test has one level, and the level says what the test may reach outside of vataga. A check holds this, not an agreement: the quick
  tests stay quick, and a test that needs more says so.

  Rule: A test that says nothing else is a unit test, and a unit test reaches nothing outside

    @target @task-1562
    Scenario Outline: A unit test that reaches outside fails at once
      Given a test "first" that <does>
      And a test "second" that writes a file in a folder of its own
      When the tests are run
      Then the test "first" fails with "a unit test may not use: <thing>"
      And the test "second" passes

      Examples:
        | does                | thing   |
        | starts a process    | process |
        | runs git            | git     |
        | connects to a port  | network |
        | sleeps              | sleep   |

    @target @task-1562
    Scenario: A unit test whose code hides the error fails too
      Given a test "first" that runs git and goes on after any error
      When the tests are run
      Then the test "first" fails with "a unit test may not use: git"

  Rule: An integration test names the one real thing it needs

    @target @task-1562
    Scenario: An integration test may use the thing it names and no other
      Given a test "first" marked as an integration test of "git" that runs git
      And a test "second" marked as an integration test of "git" that connects to a port
      When the tests are run
      Then the test "first" passes
      And the test "second" fails with "an integration test may not use: network"

    @target @task-1562
    Scenario: What an earlier test left running does not fail the next one
      Given a test "first" marked as an integration test of "process" that leaves a thread that sleeps
      And a test "second" that writes a file in a folder of its own
      When the tests are run
      Then the test "second" passes

    @target @task-1562
    Scenario: A thread started by what an earlier test left running does not fail the next test
      Given a test "first" marked as an integration test of "process" that leaves a thread that starts threads that sleep
      And a test "second" that writes a file in a folder of its own
      When the tests are run
      Then the test "second" passes

    @target @task-1562
    Scenario: What a shared fixture needs counts for every test that uses it
      Given a fixture of the whole file that runs git
      And a test "first" marked as an integration test of "git" that uses the fixture
      And a test "second" that uses the fixture
      When the tests are run
      Then the test "first" passes
      And the test "second" fails with "a unit test may not use: git"

    @target @task-1562
    Scenario: The taking down of a shared fixture fails no test
      Given a fixture of the whole file that runs git when it is taken down
      And a test "first" that uses the fixture
      And a test "second" that writes a file in a folder of its own
      When the tests are run
      Then the test "first" passes
      And the test "second" passes

  Rule: The tests of one level are run alone

    @target @task-1562
    Scenario Outline: One level is run
      Given a test of each level
      When the tests of the level "<level>" are run
      Then only the test of the level "<level>" was run

      Examples:
        | level       |
        | unit        |
        | integration |
        | contract    |
        | live        |

  Rule: A test older than the levels is listed until it is rewritten, and no test is added to the list

    @target @task-1562
    Scenario: A listed test is held to nothing and is not run with the unit tests
      Given a test "old" on the list that sleeps
      And a test "new" that sleeps
      When the tests are run
      Then the test "old" passes
      And the test "new" fails with "a unit test may not use: sleep"
      And the test "old" is not run with the level "unit"

    @target @task-1562
    Scenario: A listed test marked as a unit test is held to the border
      Given a test "old" on the list that is marked as a unit test and sleeps
      When the tests are run
      Then the test "old" fails with "a unit test may not use: sleep"
