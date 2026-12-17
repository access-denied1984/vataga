Feature: A task does not change the rules
  The rules are the examples, the glossary, the contexts and the README of product/, and the ADRs of docs/adr/.
  The pull request of a task may change them only by turning on the examples of its own task: it takes out their tag
  target and keeps their task tag. Any other change of the rules is a design pull request.

  Rule: A task may only turn on the examples of its own task

    @target @task-guard-1
    Scenario: A task that turns on its own examples passes the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" turns "@target @task-12" into "@task-12"
      When the rules check runs on the pull request of the branch
      Then the rules check passes

    @target @task-guard-1
    Scenario Outline: The task number is read from the branch
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "<branch>" turns "@target @task-12" into "@task-12"
      When the rules check runs on the pull request of the branch
      Then the rules check <result>

      Examples:
        | branch                     | result                                                                         |
        | feat/sp-12                 | passes                                                                         |
        | feat/sp-12-r2              | passes                                                                         |
        | feat/sp-12/fix-the-list-r3 | passes                                                                         |
        | feat/sp-123/x              | fails on "product/area/a.feature" with "turns on an example of another task"   |

    @target @task-guard-1
    Scenario: A task that turns on the examples of another task fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-13"
      And the branch "feat/sp-12/fix-the-list" turns "@target @task-13" into "@task-13"
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "product/area/a.feature" with "turns on an example of another task"
      And its message says "rules change only through a design pull request"

    @target @task-guard-1
    Scenario: A task that drops the tag of its task fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" removes the line "@target @task-12"
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "product/area/a.feature" with "lines added or removed"

    @target @task-guard-1
    Scenario: A task that edits a step of its own example fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" turns "@target @task-12" into "@task-12"
      And the branch also changes a step of that example
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "product/area/a.feature" with "changed"

    @target @task-guard-1
    Scenario Outline: A task that adds or removes an example fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" <does>
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "<file>" with "<problem>"

      Examples:
        | does                                                           | file                   | problem                |
        | adds an example tagged "@task-12" to "product/area/a.feature"  | product/area/a.feature | lines added or removed |
        | removes the example of "product/area/a.feature"                | product/area/a.feature | lines added or removed |
        | adds the file "product/area/b.feature" with one example        | product/area/b.feature | added                  |

    @target @task-guard-1
    Scenario Outline: A task that changes a rule other than an example fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" <does> "<file>"
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "<file>" with "<problem>"

      Examples:
        | does    | file                                        | problem |
        | changes | product/glossary.md                         | changed |
        | changes | product/README.md                           | changed |
        | changes | product/contexts.md                         | changed |
        | changes | docs/adr/0001-a-design-is-a-pull-request.md | changed |
        | adds    | docs/adr/0099-a-new-decision.md             | added   |
        | removes | docs/adr/0001-a-design-is-a-pull-request.md | removed |

  Rule: A design may change the rules

    @target @task-guard-1
    Scenario: A design branch that changes examples, the glossary and an ADR passes the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "design/topic" changes a step of that example
      And the branch "design/topic" changes "product/glossary.md"
      And the branch "design/topic" adds "docs/adr/0099-a-new-decision.md"
      When the rules check runs on the pull request of the branch
      Then the rules check passes

  Rule: An epic branch may only turn on examples, of any task

    @target @task-guard-1
    Scenario: An epic branch that turns on the examples of two tasks passes the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the base holds an example in "product/area/b.feature" tagged "@target @task-13"
      And the branch "epic/7-the-list" turns "@target @task-12" into "@task-12"
      And the branch "epic/7-the-list" turns "@target @task-13" into "@task-13"
      When the rules check runs on the pull request of the branch
      Then the rules check passes

    @target @task-guard-1
    Scenario: An epic branch that changes a step fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "epic/7-the-list" changes a step of that example
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "product/area/a.feature" with "changed"

  Rule: A branch that names no task may change no rule

    @target @task-guard-1
    Scenario: A branch with no task number that turns on an example fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "fix-the-list" turns "@target @task-12" into "@task-12"
      When the rules check runs on the pull request of the branch
      Then the rules check fails on "product/area/a.feature" with "the branch names no task"

  Rule: The plain words and the step code are not rules

    @target @task-guard-1
    Scenario: A task that changes the plain words and the step code passes the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" changes "tests/product/plain_words.txt"
      And the branch "feat/sp-12/fix-the-list" changes "tests/product/steps/queue_steps.py"
      When the rules check runs on the pull request of the branch
      Then the rules check passes

  Rule: The rules check runs in a pull request and needs its base commit

    @target @task-guard-1
    Scenario: The test of the rules check fails in a pull request that changes a step
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/x" changes a step of that example
      And the environment sets "GITHUB_BASE_REF" to "master" and "GITHUB_HEAD_REF" to "feat/sp-12/x"
      When the test of the rules check runs on the merge of the pull request
      Then the test fails with "rules change only through a design pull request"

    @target @task-guard-1
    Scenario: The test of the rules check is skipped outside a pull request
      Given the environment clears "GITHUB_BASE_REF" and "GITHUB_HEAD_REF"
      When the test of the rules check runs
      Then the test is skipped with "not a pull request: GITHUB_BASE_REF is not set"

    @target @task-guard-1
    Scenario: A pull request whose base commit is not fetched fails the rules check
      Given the base holds an example in "product/area/a.feature" tagged "@target @task-12"
      And the branch "feat/sp-12/fix-the-list" turns "@target @task-12" into "@task-12"
      And the merge of the pull request is checked out without its parents
      When the rules check runs on the pull request of the branch
      Then the rules check fails with "the base commit is not fetched: the checkout needs fetch-depth: 2"

  Rule: The worker and the reviewer are told that the examples of a task are its acceptance

    @target @task-guard-2
    Scenario Outline: The instructions of a role name the examples of its task and the rules it may not change
      When the shipped instructions of the role "<role>" are read
      Then they hold "<words>", with line breaks read as spaces

      Examples:
        | role     | words                                                                             |
        | worker   | are its acceptance. Make them pass and remove their `@target`                     |
        | worker   | Never edit an example, the glossary, the contexts, the product README or an ADR   |
        | reviewer | other than removing `@target` from them is a `must`, and the verdict is `no_go`   |
        | reviewer | rules change only through a design pull request                                   |
