Feature: A task does not change the rules
  A repository that works by designs lists its rules in the setting rules.paths, for vataga the examples, the glossary,
  the contexts and the README of product/, and the ADRs of docs/adr/; by default a repository has none. They change only
  through a design pull request the owner merges. Before the checks of a head of a task the engine checks that it
  changes them only by taking the tag target out of the tags of the examples of the task.

  Rule: A task may only turn on its own examples

    @task-1145
    Scenario: A task that turns on its own examples is merged
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
    Scenario: A part of a split task may turn on the examples of the task it is a part of
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @task-1145
    Scenario: An example whose tag target stands on a line of its own is turned on by taking that line out
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes out the line "@target" above the line "@task-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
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
        | moves "product/area/a.feature" to "attic/a.feature"             | product/area/a.feature: removed     |
        | changes the description of a feature                            | feature changed                     |
        | adds "@target" to the tags of a rule tagged "@doc"              | rule tags changed                   |
        | gives two examples of one rule the same title                   | does not parse                      |

    @task-1145
    Scenario: A task may turn on one Examples block of an outline
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes "@target" out of the tags "@target @task-12" of an Examples block of an outline
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
    Scenario: A part of a split task in a tracker whose epics are not tasks may turn on the examples of its parent
      Given the repository's rules are "product/" and "docs/adr/"
      And the tracker keeps epics apart from tasks
      And task 13 is a part of task 12 in epic "E1"
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @task-1145
    Scenario: A part of a part may turn on the examples of the task at the top
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And task 14 is a part of task 13
      And the head of task 14 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 14 until it waits
      Then task 14 was merged

    @task-1145
    Scenario: A part in a plugin tracker that has no parents may turn on only its own examples
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's tracker is a plugin that does not list the method parent_of
      And the head of task 13 takes "@target" out of the tags "@target @task-13" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @task-1145
    Scenario: A part in a plugin tracker that has no parents may not turn on the examples of another task
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's tracker is a plugin that does not list the method parent_of
      And task 13 is a part of task 12
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was not merged

    @task-1145
    Scenario: A task turns on a whole rule tagged with it
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 takes "@target" out of the tags "@target @task-12" of a rule
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
    Scenario: A task that turns on a whole rule does not turn on the example of another task in it
      Given the repository's rules are "product/" and "docs/adr/"
      And a rule tagged "@target" holds an example tagged "@task-12" and an example tagged "@task-7"
      And the head of task 12 takes "@target" out of the tags of the rule
      When the engine steps task 12 until it waits
      Then task 12 was not merged
      And the worker of task 12 was started again with a problem that names the example of "@task-7"

    @target @task-plan-1
    Scenario: A part whose parent cannot be read waits
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the tracker cannot read the parent of task 13 now
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until it waits
      Then task 13 was not merged
      And the worker of task 13 was not started

    @task-1145
    Scenario: A change of the rules is not offered to the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then the inbox holds no question "owner yes on merge" of task 12

    @task-1145
    Scenario: A change of the rules is not merged in a repository that merges without the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository merges tasks without the owner
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @task-1145
    Scenario: A task that keeps changing the rules reaches the owner at the limit of its worker
      Given the repository's rules are "product/" and "docs/adr/"
      And every head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then the inbox holds the question "worker: round limit" of task 12

    @task-1145
    Scenario: A head pushed after the review is checked before the merge
      Given the repository's rules are "product/" and "docs/adr/"
      And task 12 has an open pull request
      And the reviewer of task 12 answered "go"
      And a new head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @task-1145
    Scenario: An epic that changes the rules asks the owner
      Given the repository's rules are "product/" and "docs/adr/"
      And epic 20 has the tasks 21 and 22
      And the head of epic 20 changes a step of an example tagged "@task-21"
      When the engine steps epic 20 until it waits
      Then epic 20 was not merged
      And the inbox holds the question "rules: changed" of epic 20

    @task-1145
    Scenario: The question of an epic that changes the rules is the owner's also when the orchestrator answers
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's questions are answered by the orchestrator
      And epic 20 has the tasks 21 and 22
      And the head of epic 20 changes a step of an example tagged "@task-21"
      When the engine steps epic 20 until it waits
      Then the inbox holds the question "rules: changed" of epic 20
      And the orchestrator was not started for epic 20

    @task-1145
    Scenario Outline: The owner answers the question of an epic that changes the rules
      Given the repository's rules are "product/" and "docs/adr/"
      And epic 20 has the tasks 21 and 22
      And the head of epic 20 changes a step of an example tagged "@task-21"
      And the inbox holds the question "rules: changed" of epic 20
      And <before>
      When the owner answers "<answer>" to the question of epic 20
      And the engine steps epic 20 until it waits
      Then epic 20 <result>

      Examples:
        | before                                                         | answer | result                                                  |
        | the head of epic 20 is fixed by hand                           | retry  | was merged                                              |
        | nothing has changed                                            | retry  | was not merged and holds the question "rules: changed"  |
        | nothing has changed                                            | stop   | was stopped                                             |

    @task-1145
    Scenario Outline: An epic whose members turned on their examples is merged
      Given the repository's rules are "product/" and "docs/adr/"
      And the tracker <epics>
      And epic "<epic>" runs in the workflow "<workflow>" and has the tasks 21 and 22
      And the head of epic "<epic>" takes "@target" out of the tags "@target @task-21" and "@target @task-22" of two examples
      When the engine steps epic "<epic>" until it waits
      Then epic "<epic>" was merged

      Examples:
        | epic                      | workflow   | epics                            |
        | 20                        | epic       | names an epic by a task number   |
        | 20                        | epic local | names an epic by a task number   |
        | e1abcdefghijklmnopqrstuv  | epic       | keeps epics apart from tasks     |

    @task-1145
    Scenario: A task merged locally is checked too
      Given the repository's rules are "product/" and "docs/adr/"
      And task 12 runs in the workflow "task local"
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

  Rule: A wait is a state

    @target @task-plan-1
    Scenario: A part whose parent becomes unreadable waits a second time
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until the worker of task 13 was started once
      And the tracker cannot read the parent of task 13 now
      When the engine steps task 13 until it waits
      Then task 13 was not merged
      And the worker of task 13 was started once

    @target @task-plan-1
    Scenario: A part whose parent cannot be read sends one notice and waits
      Given the repository's rules are "product/" and "docs/adr/"
      And the wait notice is due after 1 second
      And task 13 is a part of task 12
      And the tracker cannot read the parent of task 13 now
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until the inbox holds a notice of task 13 about the tracker
      Then the worker of task 13 was not started
      And the inbox holds a notice of task 13 about the tracker

    @target @task-plan-2
    Scenario: A part whose parent becomes unreadable holds the rules action
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And the head of task 13 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 13 until the worker of task 13 was started once
      And the tracker cannot read the parent of task 13 now
      When the engine steps task 13 until it waits
      Then task 13 was not merged
      And the worker of task 13 was started once
      And the rules action of task 13 is waiting on the tracker

    @target @task-plan-2
    Scenario: A task whose parent_of returns None has no parent
      Given the repository's rules are "product/" and "docs/adr/"
      And the head of task 13 takes "@target" out of the tags "@target @task-13" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

    @target @task-plan-2
    Scenario: A parent that raises in the middle of the chain holds the worker
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And task 14 is a part of task 13
      And the tracker cannot read the parent of task 13 now
      And the head of task 14 takes "@target" out of the tags "@target @task-12" of an example
      When the engine steps task 14 until it waits
      Then task 14 was not merged
      And the worker of task 14 was not started

    @target @task-plan-2
    Scenario: A cycle of parents stops and uses the known tags
      Given the repository's rules are "product/" and "docs/adr/"
      And task 13 is a part of task 12
      And task 12 is a part of task 13
      And task 14 is a part of task 13
      And the head of task 14 takes "@target" out of the tags "@target @task-13" of an example
      When the engine steps task 14 until it waits
      Then task 14 was merged

    @target @task-plan-2
    Scenario: With rules.parent_unreadable = own_tag a part starts with its own tag
      Given the repository's rules are "product/" and "docs/adr/"
      And the rule policy is "own_tag"
      And task 13 is a part of task 12
      And the tracker cannot read the parent of task 13 now
      And the head of task 13 takes "@target" out of the tags "@target @task-13" of an example
      When the engine steps task 13 until it waits
      Then task 13 was merged

  Rule: The rules are a setting

    @task-1145
    Scenario: With the shipped settings a repository has no rules
      Given the repository keeps the shipped rules
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
    Scenario: A task does not create the folder of the rules its repository lists
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository has no folder "product/"
      And the head of task 12 adds "product/area/a.feature"
      When the engine steps task 12 until it waits
      Then task 12 was not merged
      And the worker of task 12 was started again with a problem that says "product/area/a.feature: added"

    @task-1145
    Scenario: A repository names its rules by a glob
      Given the repository's rules are "spec/**/*.feature"
      And the head of task 12 changes a step of an example tagged "@task-12" in "spec/area/a.feature"
      When the engine steps task 12 until it waits
      Then task 12 was not merged

    @task-1145
    Scenario: A repository with rules whose questions go to the orchestrator needs a kind that stays the owner's
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's questions are answered by the orchestrator
      And the repository's questions that always reach the owner are of the kind "money"
      When the settings of the repository are loaded
      Then the load stops naming rules.question_kind and questions.always_owner

    @task-1145
    Scenario: A repository without rules loads whatever kinds reach the owner
      Given the repository has no rules
      And the repository's questions are answered by the orchestrator
      And no kind of question always reaches the owner in the repository
      When the settings of the repository are loaded
      Then the settings load

    @task-1145
    Scenario: A workflow of the repository that merges past the rules check is warned of
      Given the repository's rules are "product/" and "docs/adr/"
      And the repository's own workflow "fast" merges without a rules node
      When the settings of the repository are loaded
      Then the load warns that "fast" merges without the rules check

    @task-1145
    Scenario: A repository with no rules is not checked
      Given the repository has no rules
      And the head of task 12 changes a step of an example tagged "@task-12"
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
    Scenario: A repository names its own tag of a task
      Given the repository's rules are "spec/"
      And the repository's tag of a task is "@issue-{number}"
      And the head of task 12 takes "@target" out of the tags "@target @issue-12" of an example
      When the engine steps task 12 until it waits
      Then task 12 was merged

    @task-1145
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
      And the repository marks a question about a wrong rule with the kind "rules"
      And the repository's questions of the kind "rules" always reach the owner
      When the prompt of the role "worker" for task 12 is made
      Then it names the kind "rules"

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
      And the repository marks a question about a wrong rule with the kind "rules"
      And the repository's questions of the kind "rules" always reach the owner
      And the repository's questions are answered by the orchestrator
      And the worker of task 12 asks, with the kind it was told, whether an example is wrong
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
    Scenario: The reviewer of a repository with rules is told that a loosened step is a must
      Given the repository's rules are "product/" and "docs/adr/"
      When the prompt of the role "reviewer" for task 12 is made
      Then it says that a step definition loosened for the examples that use it is a must

    @target @task-1146
    Scenario: The reviewer of a repository without rules is told nothing about steps
      Given the repository has no rules
      When the prompt of the role "reviewer" for task 12 is made
      Then it does not say that a step definition loosened for the examples that use it is a must
