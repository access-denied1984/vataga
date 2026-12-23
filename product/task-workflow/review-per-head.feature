Feature: Review per head
  A reviewer reads one head of the branch. What it found counts for that head, and for a head the engine made of it by
  merging the target in cleanly: the task's own work is the same in both. It counts for no other head.

  Rule: A head needs one review

    Scenario: A reviewed head is not reviewed again
      Given task 1 is reviewed and its pull request waits for the owner's yes on merge
      When the engine steps task 1 again
      Then the review of task 1 is not started again

  Rule: A new commit sends the task back to review

    Scenario: A new commit is reviewed before the merge is asked again
      Given task 1 is reviewed and its pull request waits for the owner's yes on merge
      When the branch of task 1 gets a new commit
      And the engine steps task 1 until it waits
      Then task 1 was reviewed twice
      And the second review is recorded for the new head

  Rule: A review holds for a clean merge of the target into its head

    @target @task-base-once
    Scenario: A stacked task is not reviewed again when its blocker is merged
      Given task 2 is stacked on task 1 in a real git repository and waits for its checks
      When the pull request of task 1 is merged into the target
      And the repository starts to merge without the owner
      And the checks of task 2 end green
      And the engine steps task 2 until it waits
      Then task 2 is merged into the target
      And the reviewer of task 2 was run 1 time

    @task-base-once
    Scenario Outline: A merge of the target that is not clean is reviewed
      Given task 1 is in a real git repository
      And <what makes it so>
      And the target moves while the reviewer of task 1 runs
      When the engine steps task 1 until it waits
      Then the reviewer of task 1 was run 2 times
      And the last review of task 1 is of a head that holds the target

      Examples:
        | what makes it so                                               |
        | the target and task 1 change the same line                     |
        | a git hook of the repository adds a file to every merge commit |

  Rule: The work of a blocker that is not merged goes to the review of the task that holds it

    @target @task-base-once
    Scenario: The pull request of the blocker is closed without a merge
      Given task 2 is stacked on task 1 in a real git repository and waits for its checks
      When the pull request of task 1 is closed without a merge
      And the repository starts to merge without the owner
      And the checks of task 2 end green
      And the engine steps task 2 until it waits
      Then task 2 is merged into the target
      And the reviewer of task 2 was run 2 times

    @task-base-once
    Scenario: The branch of the blocker is written anew
      Given task 2 is stacked on task 1 in a real git repository and waits for its checks
      When somebody else writes the branch of task 1 anew, without its commit
      And the repository starts to merge without the owner
      And the checks of task 2 end green
      And the engine steps task 2 until it waits
      Then the reviewer of task 2 was run 2 times

  Rule: The owner's answer to a merge holds while the review holds

    @target @task-base-once
    Scenario: One yes is enough when the target moves
      Given task 1 is in a real git repository
      And task 1 waits for the owner's yes on its merge
      When the target moves
      And the owner says yes to the merge of task 1
      And the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the owner was asked for the merge of task 1 1 time
      And the checks of task 1 passed on 2 heads

    @task-base-once
    Scenario: A new commit is asked about again
      Given task 1 is in a real git repository
      And task 1 waits for the owner's yes on its merge
      When the target moves
      And the checks of a new head of task 1 run on
      And the owner says yes to the merge of task 1
      And the engine steps task 1 until it waits
      And somebody else pushes a commit to the branch of task 1
      And the checks of task 1 end green
      And the engine steps task 1 until it waits
      Then task 1 is not merged
      And the owner was asked for the merge of task 1 2 times

  Rule: The reviewer reads the head of the branch

    @target @task-base-once
    Scenario: A commit pushed while the checks run
      Given task 1 is in a real git repository, which merges without the owner
      And task 1 waits for its checks
      And a file nobody committed is in the folder of task 1
      When somebody else pushes a commit to the branch of task 1
      And the checks of task 1 end green
      And the engine steps task 1 until it waits
      Then task 1 is merged into the target
      And the worker of task 1 was run 1 time
      And the reviewer of task 1 was run 2 times
      And the last review of task 1 read the commit of somebody else
