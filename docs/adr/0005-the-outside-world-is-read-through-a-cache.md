# 5. The outside world is read through a cache

## Context

Before each step the engine has to know what goes on outside: the card, its blockers, the pull request, the checks. Many tasks ask the
code host and the tracker for the same things, and these services limit the number of requests. A service that is slow or over its
limit must not stop the tasks that do not need it.

## Decision

A step does not read a service itself: it takes what it needs from a cache. The cache is filled apart from the steps, by one reader for
each service, which stays within the limit of requests. From its first write on, a step talks to the service directly. When the limit
is spent, only the tasks that need this service wait.

## Considered options

- **Each step reads for itself.** Always fresh, but the same thing is read many times and the limit is soon spent.
- **Sleeping until the limit ends.** Simple, but one service then holds all tasks.

## Consequences

- The number of requests depends little on the number of steps.
- A step may decide on facts that are some minutes old. A merge therefore names the commit it was decided on, and the code host
  refuses it when the branch has moved.
