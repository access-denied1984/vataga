Feature: A task does not change the rules
  A repository that works by designs lists its rules in the setting rules.paths, for vataga the examples, the glossary,
  the contexts and the README of product/, and the ADRs of docs/adr/; by default a repository has none. They change only
  through a design pull request the owner merges. Before the checks of a head of a task the engine checks that it
  changes them only by taking the tag target out of the tags of the examples of the task.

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
        | takes the line "@target @task-12" off an example                | tags changed                        |
        | adds "@target" to the tags "@task-7" of an example              | turns off an example                |
        | changes a step of an example tagged "@task-12"                  | example changed                     |
        | adds an example tagged "@target @task-12"                       | example added                       |
        | removes an example tagged "@target @task-12"                    | example removed                     |
        | changes "product/glossary.md"                                   | product/glossary.md: changed        |
        | changes "product/README.md"                                     | product/README.md: changed          |
        | adds "docs/adr/0099-a-new-decision.md"                          | docs/adr/0099-a-new-decision.md: added |
        | changes the text of a rule tagged "@doc"                        | rule changed                        |
        | changes a step of the background of a feature                   | background changed                  |
        | leaves a feature that does not parse                            | does not parse                      |

    @target @task-1145
    Scenario: A task may turn on one Examples block of an outline
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes "@target" out of the tags "@target @task-12" of an Examples block of an outline
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: A part of a split task in a tracker whose epics are not tasks may turn on the examples of its parent
      Given the repository's rules are "product/" and "docs/adr/"
      And the tracker keeps epics apart from tasks
      And task 13 is a part of task 12 in epic "E1"
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @target @task-1145
    Scenario: A part whose parent cannot be read waits
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the tracker cannot read the parent of task 13 now
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was not merged
      And the worker of task 13 was not started again

    @target @task-1145
    Scenario: A change of the rules is not offered to the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then the inbox holds no question "owner yes on merge" of task 12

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
      And task 12 has an open pull request
      And the reviewer of task 12 answered "go"
      And a new head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @target @task-1145
    Scenario: An epic that changes the rules asks the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And epic 20 has the tasks 21 and 22
      And the head of epic 20 changes a step of an example tagged "@task-21"
      When the engine steps epic 20 until it waits
      Then epic 20 was not merged
      And the inbox holds the question "rules: changed" of epic 20

    @target @task-1145
    Scenario Outline: An epic whose members turned on their examples is merged
      Given the repository's rules are "product/" and "docs/adr/"
      And epic "<epic>" runs in the workflow "<workflow>" and has the tasks 21 and 22
      And the head of epic "<epic>" takes "@target" out of the tags "@target @task-21" and "@target @task-22" of two examples
      When the engine steps epic "<epic>" until it waits
      Then epic "<epic>" was merged

      Examples:
        | epic                      | workflow   |
        | 20                        | epic       |
        | 20                        | epic local |
        | e1abcdefghijklmnopqrstuv  | epic       |

    @target @task-1145
    Scenario: A task merged locally is checked too
      Given the repository's rules are "product/" and "docs/adr/"
      And task 12 runs in the workflow "task local"
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

  Rule: The rules are a setting

    @target @task-1145
    Scenario: With the shipped settings a repository has no rules
      Given the repository keeps the shipped rules
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @target @task-1145
    Scenario: A task does not create the folder of the rules its repository lists
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository has no folder "product/"
      And the head of task 12 adds "product/area/a.feature"
      When the engine steps task 12 until it waits
      Then task 12 was not merged
      And the worker of task 12 was started again with a problem that says "product/area/a.feature: added"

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
    Scenario Outline: A role of a task in a repository with rules is told them
      Given the repository's rules are "product/" and "docs/adr/"
      When the prompt of the role "<role>" for task 12 is made
      Then it names "product/" and "docs/adr/" and "@task-12"

      Examples:
        | role     |
        | worker   |
        | reviewer |

    @target @task-1146
    Scenario: The worker is told the kind of a question about a wrong rule
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository marks a question about a wrong rule with the kind "product"
      When the prompt of the role "worker" for task 12 is made
      Then it names the kind "product"

    @target @task-1146
    Scenario: A part's worker is told the examples of its parent
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      When the prompt of the role "worker" for task 13 is made
      Then it names "@task-13" and "@task-12"

    @target @task-1146
    Scenario: The fixer of a task's pull request is told the rules of that task
      Given the repository's rules are "product/" and "docs/adr/"
      And pull request 40 is the pull request of task 12
      When the prompt of the role "fixer" for pull request 40 is made
      Then it names "product/" and "@task-12"

    @target @task-1146
    Scenario: The fixer of a pull request of no task is told nothing about the rules
      Given the repository's rules are "product/" and "docs/adr/"
      And pull request 41 is the pull request of no task
      When the prompt of the role "fixer" for pull request 41 is made
      Then it does not name "product/"

    @target @task-1146
    Scenario: The answering role is told that a change of the rules is no answer
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's questions are answered by the orchestrator
      And the worker of task 12 asks a question
      When the prompt of the orchestrator for that question is made
      Then it says that a change of the rules is never an answer

    @target @task-1146
    Scenario: A worker's question about a wrong example reaches the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's questions are answered by the orchestrator
      And the worker of task 12 asks with the kind "product" whether an example is wrong
      When the engine steps task 12 until it waits
      Then the inbox holds the question of the worker of task 12
      And the orchestrator was not started for task 12

    @target @task-1146
    Scenario: A role of a repository whose rules are not there yet is told them
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository has no folder "product/" and no folder "docs/adr/"
      When the prompt of the role "worker" for task 12 is made
      Then it names "product/" and "@task-12"

    @target @task-1146
    Scenario: A role of a repository with no rules is told nothing about them
      Given the repository has no rules
      When the prompt of the role "worker" for task 12 is made
      Then it does not name "@task-12"

    @target @task-1146
    Scenario: The reviewer is told that a loosened step is a must
      When the shipped instructions of the role "reviewer" are read
      Then they say that a step definition loosened for the examples that use it is a must
