Feature: Only a task that keeps the filing contract goes into the queue
  Whoever puts a task into the queue is told at once what is missing: a chat, a script, the app. A task can be filed without a
  plan, as an idea or an epic is; it is asked for one when it is to be worked.

  Rule: A task that breaks the filing contract is refused, and the answer says why

    @target @task-1582
    Scenario Outline: A task with a broken plan is not put into the queue
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by <what they go by>
      And task 1 stands outside of the queue with 2 steps, the second without a test, and the size "s"
      When somebody puts task 1 into the queue
      Then the answer is no, and it says "step 2: it has no test"
      And the answer is no, and it says "the size s does not fit a plan of 2 steps"
      And the answer shows how a task is written
      And task 1 is not in the queue

      Examples:
        | what they go by      |
        | the owner's order    |
        | the tracker's status |

    @target @task-1582
    Scenario Outline: A task that keeps the contract is put into the queue and worked
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by <what they go by>
      And task 1 stands outside of the queue with 2 steps, a test for each, and the size "m"
      When somebody puts task 1 into the queue
      And the engine works for 20 minutes
      Then the answer is yes
      And the work of task 1 is delivered

      Examples:
        | what they go by      |
        | the owner's order    |
        | the tracker's status |

    @target @task-1582
    Scenario: The command tells a chat the same
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue with 2 steps, the second without a test, and the size "s"
      When a chat runs the command that puts task 1 into the queue
      Then the answer is no, and it says "step 2: it has no test"
      And the answer shows how a task is written
      And task 1 is not in the queue

    @target @task-1582
    Scenario: The command puts a task that keeps the contract into the queue
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue with 1 step, a test for it, and the size "s"
      When a chat runs the command that puts task 1 into the queue
      Then the answer is yes
      And task 1 is in the queue

    @target @task-1582
    Scenario: Of several tasks none goes in when one is refused
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue with 1 step, a test for it, and the size "s"
      And task 2 stands outside of the queue without a plan
      When somebody puts tasks 1 and 2 into the queue
      Then the answer is no, and it says "the task has no plan"
      And task 1 is not in the queue
      And task 2 is not in the queue

    @target @task-1582
    Scenario: An epic is refused for a task of it that has no plan
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And epic 9 holds task 1, which has no plan
      When somebody puts epic 9 into the queue
      Then the answer is no, and it says "the task has no plan"
      And epic 9 is not in the queue

  Rule: A new order is held to the filing contract only for what it adds

    @target @task-1582
    Scenario: An order that adds a task without a plan is refused
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue without a plan
      When the owner's order becomes task 1
      Then the answer is no, and it says "the task has no plan"
      And task 1 is not in the queue

    @target @task-1582
    Scenario: The settings are no way round it
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue without a plan
      When somebody saves settings whose order names task 1
      Then the answer is no, and it says "the task has no plan"
      And task 1 is not in the queue

    @task-1582
    Scenario Outline: A task that is in the queue already does not hold the order
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the agents take tasks by <what they go by>
      And task 1 stands in the queue without a plan
      And task 2 stands in the queue without a plan
      When the owner's order becomes task 2, then task 1
      Then the answer is yes
      And the owner's order is task 2, then task 1

      Examples:
        | what they go by      |
        | the owner's order    |
        | the tracker's status |

  Rule: A repository says whether a broken filing contract is refused or only told

    @target @task-1582
    Scenario: A repository that only tells takes the task and says what is missing
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And the repository only tells of a broken filing contract
      And the agents take tasks by the owner's order
      And task 1 stands outside of the queue without a plan
      When somebody puts task 1 into the queue
      Then the answer is yes, and it says "the task has no plan"
      And task 1 is in the queue

  Rule: A text is checked before a task is filed with it

    @target @task-1581
    Scenario: A text with a broken plan is told what is missing and how a task is written
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      When somebody has a text checked that has 2 steps, the second without a test, and the size "s"
      Then the answer is no, and it says "step 2: it has no test"
      And the answer shows how a task is written
      And no task is filed

    @target @task-1581
    Scenario: What the parser shows as a well written task keeps what it reads
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      When somebody has the text checked that the parser shows
      Then the answer is yes

  Rule: A task that a role proposes is held to the filing contract before it is filed

    @target @task-1583
    Scenario: Triage is told what its task lacks, and nothing is filed
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And a finding is looked into, and triage confirms it with a test
      And the test fails on the target
      When the engine works for 20 minutes
      Then triage was started again and told "the task has no plan"
      And triage was shown how a task is written
      And no task is filed for the finding

    @target @task-1583
    Scenario: Triage mends its task, and it is filed
      Given the filing contract asks for a plan of at most 4 steps, a test for each and the size that fits
      And a finding is looked into, and triage confirms it with a test
      And triage gives its task a plan once it is told
      And the test fails on the target
      When the engine works for 40 minutes
      Then one task is filed for the finding, and its text holds a plan
