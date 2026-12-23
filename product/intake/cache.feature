Feature: A step reads the cache
  What the core knows of a tracker, a code host and a git remote is in its cache. A pass of a source reads each thing
  once; a step reads its facts from the cache and waits for what is stale
  (docs/adr/0016-a-source-reads-within-its-budget.md).

  Rule: A list answers the single reads it holds

    @target @task-1294
    Scenario: The cards the queue order names are read from the queue list
      Given queue.order names 83 cards of alpha
      And the queue list of alpha holds 82 of them
      When the pass of alpha comes
      Then the tracker was asked the queue list once
      And one card was read by itself

    @target @task-1294
    Scenario: The open pull requests answer the pull request of each branch
      Given tasks 1 and 2 of alpha each have an open pull request
      When the pass of alpha comes and both tasks are stepped
      Then the code host was asked the open pull requests once
      And no pull request was asked by its branch

    @target @task-1294
    Scenario: A tracker that answers from its lists is read by list only
      Given a tracker plugin whose relations list answers the blockers of every card
      And tasks 1, 2 and 3 of rzd are queued with blockers
      When the pass of rzd comes
      Then the plugin was asked its board once and its relations once
      And no card's blockers were read by themselves

  Rule: A pass reads nothing twice

    @target @task-1294
    Scenario: A blocker of two tasks is read once
      Given tasks 1 and 2 of alpha are both blocked by task 9, which is in no list
      When the pass of alpha comes
      Then task 9 was read once

    @target @task-1294
    Scenario: The git remote is fetched once per pass
      Given tasks 1, 2 and 3 of alpha are in work
      When the pass of the git remote of alpha comes and the three tasks are stepped
      Then alpha's remote was fetched once
      And the steps compared their branches with the base from the local refs

    @target @task-1294
    Scenario: A step that needs a commit not fetched yet waits for the git pass
      Given the pull request of task 1 is at a head the local repository does not hold
      When task 1 is stepped and its step prepares the worktree at that head
      Then the queue shows task 1 as "waits for facts: git"
      And the step fetched nothing
      When the git pass of alpha fetches
      Then task 1 is stepped again and prepares its worktree

    @target @task-1294
    Scenario: The branch of a task that has not begun is not read
      Given task 1 of alpha is queued and has not begun
      When task 1 is stepped
      Then neither its branch nor a pull request of its branch was read

  Rule: A step reads its facts from the cache

    @target @task-1294
    Scenario: A step whose facts are fresh makes no request before it acts
      Given the cache holds fresh facts of task 1
      When task 1 is stepped and its step waits for the owner
      Then no request was made

    @target @task-1294
    Scenario: A step that needs a stale fact waits for it, and is stepped when it is read
      Given the cache holds the pull request of task 1 as stale
      When task 1 is stepped
      Then the queue shows task 1 as "waits for facts: github"
      And the journal of task 1 has no new entry
      When the source reads the pull request of task 1
      Then task 1 is stepped again

    @target @task-1294
    Scenario: A step reads the cache until its first write and the source after it
      Given the cache holds the pull request of task 1 and the head of its target as fresh
      When the step of task 1 merges its pull request
      Then the pull request and the target's head were read from the cache before the merge
      And the merge was sent with the head it expects
      And the merged pull request was read from the code host after the merge
      And the cache holds the merged pull request

    @target @task-1294
    Scenario: A merge decided on a head that moved is refused by the host
      Given the cache holds the pull request of task 1 at head A as fresh
      And its head on the code host moved to B
      When the step of task 1 merges its pull request
      Then the code host refuses the merge of A
      And nothing was merged

    @target @task-1294
    Scenario: A pending check is read again after the poll interval
      Given the cache holds the checks of task 1's head as pending
      And the webhook of alpha is off
      When sources.github.poll_interval passes
      Then the checks of task 1's head are stale
      And the next pass reads them

    @target @task-1294
    Scenario: A write makes what it touched stale
      Given the cache holds task 1 with the status "in work"
      When a step of task 1 sets its status to "review"
      Then the cache holds task 1 as stale

    @target @task-core-reads
    Scenario: A head without checks is read again after the poll interval
      Given the cache holds the checks of task 1's head as none
      And the webhook of alpha is off
      When sources.github.poll_interval passes
      Then the checks of task 1's head are stale
      And the next pass reads them

    @target @task-core-reads
    Scenario: A merge reads the head of its target again first
      Given the cache holds the pull request of task 1 and the head of its target as fresh
      And the target moved on the code host 30 seconds ago
      When task 1 is stepped up to its merge
      Then the merge of task 1 says "behind"

    @target @task-core-reads
    Scenario: The target is fetched again before it is taken into a task's branch
      Given the git remote of alpha was fetched 30 seconds ago
      When task 1 is stepped up to its merge of the target
      Then alpha's remote was fetched again before the target was merged in

  Rule: A webhook only writes an event

    @target @task-1295
    Scenario: A delivery is answered at once and read later
      Given the webhook of alpha is on
      When a delivery "pull_request" of alpha for task 1's pull request comes
      Then it is answered 204
      And no request was made while it was answered
      And the cache holds task 1's pull request as stale
      And task 1 is ready

    @target @task-1295
    Scenario: A delivery about a new task brings the pass forward
      Given the webhook of alpha is on and its last pass was a minute ago
      When a delivery "issues" opens task 5 of alpha in the queue
      Then the queue list of alpha is stale
      And the next pass of alpha comes at once and finds task 5

    @target @task-1295
    Scenario: An adapter's change is an event like a webhook
      Given the tracker of alpha is a process adapter
      When the adapter says task 3 of alpha changed
      Then the cache holds task 3 as stale
      And task 3 is ready

  Rule: A pass of a source comes on its interval

    @target @task-1295
    Scenario Outline: The interval of a pass follows the webhook
      Given the webhook of alpha is <hook>
      When no event comes for an hour
      Then the pass of alpha's tracker came every <seconds> seconds

      Examples:
        | hook | seconds |
        | off  | 60      |
        | on   | 900     |
