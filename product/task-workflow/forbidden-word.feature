Feature: A forbidden word
  The machine has a list of words that no public repository may hold. The roles are told them, and the engine checks each
  text before it is written (docs/adr/0021-the-scheme-says-what-a-failure-does.md, decision 6).

  Rule: A role is told the words before it writes

    @target @task-words
    Scenario Outline: The roles of a public repository are told the words
      Given a public repository and a list with the word "acme"
      When the <role> of task 1 is started
      Then it is told not to write "acme"

      Examples:
        | role     |
        | worker   |
        | reviewer |

    @target @task-words
    Scenario: A provider can be left out
      Given a public repository and a list with the word "acme"
      And the settings keep the words from the provider of the worker
      When the worker of task 1 is started
      Then it is not told the word "acme"

  Rule: What holds a forbidden word goes back to its role

    @target @task-words
    Scenario: The comment of a finding is written again
      Given a public repository and a list with the word "acme"
      And the role writes a comment that holds "acme" and then one that does not
      When the engine steps the finding until it ends
      Then the second comment is on the task
      And the inbox holds no question of the finding
      And the journal of the finding does not hold "acme"

    @target @task-words
    Scenario: No task is filed when a later one of the same answer holds the word
      Given a public repository and a list with the word "acme"
      And the role proposes 2 tasks, the second holds "acme", and then 2 that do not
      When the engine steps the finding until it ends
      Then 2 tasks were filed

    @target @task-words
    Scenario: A role that writes the word again and again is no endless loop
      Given a public repository and a list with the word "acme"
      And the role writes "acme" into every comment
      When the engine steps the finding until it waits
      Then the role was run 3 times for the comment
      And nothing was written to the tracker
