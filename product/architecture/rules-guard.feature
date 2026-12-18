Feature: A task does not change the rules
  The rules are the paths of the setting rules.paths: by default the examples, the glossary, the contexts and the
  README of product/, and the ADRs of docs/adr/. They change only through a design pull request the owner merges.
  Before it merges the branch of a task the engine checks that its head changes them only by taking the tag target
  out of the tags of the examples of the task.

  Rule: A task may only turn on its own examples

    @target @task-1145
    Scenario: A task that turns on its own examples is merged
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: A part of a split task may turn on the examples of the task it is a part of
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @target @task-1145
    Scenario: An example whose tag target stands on a line of its own is turned on by taking that line out
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes out the line "@target" above the line "@task-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario Outline: A task that changes a rule goes back to its worker
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 <change>
      When the engine steps task 12 until it waits
      Then task 12 was not merged
      And the worker of task 12 was started again with a problem that says "<problem>"

      Examples:
        | change                                                          | problem                             |
        | takes "@target" out of the tags "@target @task-7" of an example | turns on an example of another task |
        | takes the line "@target @task-12" off an example                | lines added or removed              |
        | changes a step of an example tagged "@task-12"                  | changed                             |
        | adds an example tagged "@target @task-12"                       | lines added or removed              |
        | removes an example tagged "@target @task-12"                    | lines added or removed              |
        | changes "product/glossary.md"                                   | product/glossary.md: changed        |
        | changes "product/README.md"                                     | product/README.md: changed          |
        | adds "docs/adr/0099-a-new-decision.md"                          | docs/adr/0099-a-new-decision.md: added |

    @target @task-1145
    Scenario: A change of the rules is not merged in a repository that merges without the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository merges tasks without the owner
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @target @task-1145
    Scenario: A task that keeps changing the rules reaches the owner at the limit of its worker
      Given the repository's rules are "product/" and "docs/adr/"
      And every head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then the inbox holds the question "worker: round limit" of task 12

    @target @task-1145
    Scenario: A head pushed after the review is checked before the merge
      Given the repository's rules are "product/" and "docs/adr/"
      And the reviewer of task 12 answered "go"
      And a new head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @target @task-1145
    Scenario: A task merged locally is checked too
      Given the repository's rules are "product/" and "docs/adr/"
      And task 12 runs in the workflow "task local"
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

  Rule: The rules are a setting

    @target @task-1145
    Scenario: A repository without the folders of the rules is not checked
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository has no folder "product/" and no folder "docs/adr/"
      And the head of task 12 changes "README.md"
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: A repository with no rules is not checked
      Given the repository has no rules
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: A repository names its own tag of a task
      Given the repository's rules are "spec/"
      And the repository's tag of a task is "@issue-{number}"
      And the head of task 12 takes "@target" out of the tags "@target @issue-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: The step code and the plain words are not rules
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 changes "tests/product/steps/inbox_steps.py" and "tests/product/plain_words.txt"
      When the engine steps task 12 until it waits
      Then task 12 was merged

  Rule: The worker, the fixer and the reviewer are told the rules

    @target @task-1146
    Scenario Outline: A role of a repository with rules is told them
      Given the repository's rules are "product/" and "docs/adr/"
      When the prompt of the role "<role>" for task 12 is made
      Then it names "product/" and "docs/adr/" and "@task-12"

      Examples:
        | role     |
        | worker   |
        | fixer    |
        | reviewer |

    @target @task-1146
    Scenario: A role of a repository with no rules is told nothing about them
      Given the repository has no rules
      When the prompt of the role "worker" for task 12 is made
      Then it does not name "@task-12"

    @target @task-1146
    Scenario: The reviewer is told that a loosened step is a must
      When the shipped instructions of the role "reviewer" are read
      Then they say that a step definition loosened for the examples that use it is a must
