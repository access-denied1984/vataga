Feature: A source reads within its budget
  Every request to an account of a tracker or a code host is spent from that account's budget. A refusal for the rate
  makes the source busy until the time it names; nobody sleeps (docs/adr/0016-a-source-reads-within-its-budget.md).

  Rule: Every request of an account is spent from its budget

    @target @task-intake-budget
    Scenario: Two repositories of one account share its budget
      Given the repositories alpha and beta are on GitHub with the same token_file
      And sources.github.budget is 10 requests in 60 seconds
      When the passes of alpha and beta and the steps of their tasks would make 25 requests within 60 seconds
      Then no 60 seconds hold more than 10 requests to GitHub
      And the requests past the budget were made later, none dropped

    @target @task-intake-budget
    Scenario: Each page and each request of one call is spent
      Given sources.github.budget is 100 requests in 60 seconds
      When the pass of alpha reads a queue of three pages and a step sets the status of task 1
      Then the budget of alpha's account counts one request for each page of the queue
      And one request for each request the write made, the gate's and the adapter's reads included

    @target @task-intake-budget
    Scenario: The last requests of a window are kept for writes
      Given sources.github.budget is 40 requests in 60 seconds with a writes_reserve of 20
      And 20 requests were spent in this window
      When the pass of alpha would read the queue
      And the step of task 1 closes its task
      Then the pass made no request and comes again when the window frees room
      And the step's write was made, with every read it makes before it

    @target @task-intake-budget
    Scenario: A step whose account is full gives its slot back
      Given sources.github.budget is 10 requests in 60 seconds and all 10 were spent 20 seconds ago
      And queue.parallel is 1
      When the step of task 1 of alpha needs a read and task 1 of rzd on ctrln is ready
      Then the step of task 1 of alpha waits until the window frees room, holding no slot
      And task 1 of rzd is stepped meanwhile
      And nothing slept

    @target @task-intake-budget
    Scenario: A write the budget refuses is made once when room comes
      Given the account of alpha is full until 14:05
      When the step of task 1 closes its task
      Then nothing was sent and the write is not held as unknown
      And at 14:05 the step closes task 1, and task 1 was closed once

    @target @task-intake-budget
    Scenario: A write refused in its middle is not written twice
      Given the account of alpha has room for the requests of a split up to and including the post of the new task
      When the step of task 1 splits it, which posts the new task and then its link
      Then the new task was posted and its link was refused by the budget
      And the write is held as unknown, not settled as failed
      When the open writes are rechecked
      Then the write is settled from what the tracker shows
      And no second task was posted

    @target @task-intake-budget
    Scenario: The reads inside a write are spent as the write
      Given sources.github.budget is 40 requests in 60 seconds with a writes_reserve of 20
      And 20 requests were spent in this window
      When the step of task 1 merges its pull request, which reads it before it merges
      Then the reads and the merge were all made
      And each of them was spent as a write

    @target @task-intake-budget
    Scenario: Below the reserve GitHub reports, a source only writes
      Given GitHub answered with 400 requests remaining and a reset in 10 minutes
      And daemon.rate_reserve is 500
      When the pass of alpha comes
      Then the pass makes no request
      And a step of task 1 that merges its pull request still merges it

  Rule: A busy source holds only its own tasks

    @target @task-intake-budget
    Scenario: A refusal for the rate makes the source busy until the time it names
      Given rzd uses the tracker ctrln and alpha uses GitHub
      When ctrln answers 429 with Retry-After 120 to a read of rzd's pass
      Then the source ctrln of rzd is busy for 120 seconds
      And no request is made to ctrln for 120 seconds
      And nothing slept
      And the tasks of alpha are stepped meanwhile

    @target @task-intake-budget
    Scenario: A step that meets a busy source waits and has not failed
      Given the source ctrln of rzd is busy until 14:05
      When the step of task 1 of rzd needs ctrln
      Then the queue shows task 1 as "source ctrln busy until 14:05"
      And the failures of the step are not counted
      And task 1 is ready again at 14:05

    @target @task-intake-budget
    Scenario: A refusal on a blocker read ends the pass and is not taken as no blocker
      Given task 1 of rzd has two blockers
      When ctrln answers 429 to the read of the first blocker
      Then the second blocker is not read
      And task 1 is not taken as unblocked
      And the source ctrln of rzd is busy

    @target @task-intake-budget
    Scenario Outline: A long busy is told to the owner once
      Given sources.notice_after is 600
      When the source ctrln of rzd is busy for <seconds> seconds
      Then the inbox <holds>
      When the source reads again
      Then the inbox holds no notice "source ctrln busy"

      Examples:
        | seconds | holds                                                     |
        | 120     | holds no notice "source ctrln busy"                       |
        | 900     | holds one notice "source ctrln busy until <time>" of rzd   |
