# 4. Work is pulled under a lease

## Context

Many tasks are under way at once, on one machine or on several. Two executors must never work on one task. A slow task or a slow
service must not hold the others, and a machine that disappears must not keep its tasks.

## Decision

Nobody hands the work out. An executor that is free takes a ready task itself, under a lease: the right to work on the task for a
short time, which it renews while it works. A lease that is not renewed expires, and another executor may take the task. A write under
an old lease is refused.

## Considered options

- **One loop that hands out all the work.** Simple, but one slow call holds every task.
- **Asking the owner what to do with the tasks of a lost machine.** Safe, but the tasks stand until he answers.
- **A machine that looks for work by itself when it cannot reach the hub.** The hub may have given the same task to another machine.

## Consequences

- One machine works the same way as many.
- A machine that cannot reach the hub starts nothing new.
- A machine whose task was given to another stops its own work on it, and what it had not pushed is lost.
