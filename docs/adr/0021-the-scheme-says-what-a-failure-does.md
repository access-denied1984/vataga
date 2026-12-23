# 21. The scheme says what a failure does

Status: accepted when the owner merges the pull request that adds this file. It amends decision 4 of
`0004-work-survives-the-daemon.md` and decision 4 of `0009-a-run-says-why-it-ended.md` (where a step that keeps failing
ends), decisions 1 and 5 of `0003-a-question-reaches-whoever-can-answer-it.md` (what bounds the answering role, a result
no edge routes) and decision 6 of `0015-work-is-pulled-under-a-lease.md` (how the core counts failures).

## Context

From 13 to 23 December the engine called the owner 343 times. 20 calls were approvals of a merge. By a reading of each
call, 32 were decisions only he could make.

| Why he was called | Calls |
|---|---|
| the answering role was out of rounds, failed, or its answer was dropped | 72 |
| a notice, 66 of 67 of them "the tasks of a finding were filed" | 67 |
| a result no edge routed | 58 |
| a role's question that needed no decision of his | 52 |
| a forbidden word, missing skills | 21 |
| a round limit | 13 |
| a step gave up | 8 |

The scheme decides where a result goes, and the owner is what is left over, in code:

- **A step that raised, was refused or was lost gives no result.** No edge can read it. The daemon counts it and asks
  `<step>: gave up` (`vataga/engine/daemon.py`, `Daemon.fail`). The core counts only a step that raised, and tries a refused
  or lost one again without end (`vataga/dispatch/adapters/serve.py`, `Core.harvest`).
- **A node with `next` gets a hidden edge to `@owner`** for every result it does not pass (`vataga/engine/scheme.py`, `parse`).
- **The rounds of the answering role are counted over the whole round of the task,** and are checked after it answered. From
  its fifth run on, its valid answer to a role is dropped and the owner gets the question.
- **That count is also the only bound of "one more round"**, because each such answer sets the count of the worker or the
  reviewer back to zero. #1150 removes the count. Simulated on its branch with a role that never passes, the task was still
  going after 600 steps.

## Decision

1. **The engine names no one.** Who is asked, what is tried and when it is tried again are nodes, edges and interrupts of the
   scheme. No second list of failures and reactions stands beside it.
2. **A condition can read a failure.** New facts say how many times in a row a step failed, why, how long ago, and on which
   commit of the engine. A step's count ends with a result of that same step or an answer of the owner; a result of another
   step no longer ends it. The daemon and the core count with the same function.
3. **A step that keeps failing is held, and nobody is asked.** Each shipped workflow has one interrupt for all its steps,
   which leads to a `wait`. The task takes no slot meanwhile. It is tried again:
   - when the engine runs another commit;
   - when an hour has passed.

   Each is one try: if it fails, the condition holds again. The numbers are in the condition, and a repository that wants
   to be asked points the interrupt at an ask.
4. **Every result has an edge.** The hidden edge to `@owner` goes. The scheme check refuses a node with a result that no edge
   takes, and names both. An edge to `@owner` that somebody wrote stays valid. The shipped workflows get a named ask for each
   result that has none today, and such an ask is a decision: the answering role gets it first.
5. **An answer that was given is never dropped.** `rounds` of the answering role bounds its runs on one question that gave no
   valid answer. What bounds a loop is checked before the role is asked:
   - "one more round" is given by the answering role at most twice for each limit in a round of the task;
   - the answering role is started at most 12 times in a round of the task.

   Past either, the question is the owner's. Both are conditions on the shipped edges, and use the fact `visits` as it is.
6. **What the owner is told at once, and what once a day, is a setting.** `telegram.digest` lists asks and notices as
   `telegram.notify` does. They stay in the inbox, and reach the phone as one message a day. Shipped: the filed tasks of a
   finding, the round limits and the held tasks, grouped by cause.
7. **One cause that holds several tasks is told at once,** as one notice of the repository. Shipped: three tasks.
8. **The engine files the repair of its own failure.** A step that raised in the engine's code and is held is entered as a
   finding of the repository that `repairs.repository` names, at the innermost line of the engine in the traceback. ADR 0014
   keeps one finding per place. The tasks the finding files join the queue at the place `repairs.queue` names. A failure of the workflow
   that looks into findings enters none: it is only told. Unset, nothing is filed.
9. **Every approval has a setting.** A write that needs the owner's yes today without a setting for it gets one, shipped as
   needing it. Where a setting asks for the owner's yes, no role's answer counts as that yes.

## Contract

### Facts (`journal_facts`, `fact_registry`; `pin.REGISTRY` rises by one)

| Fact | Type | Meaning |
|---|---|---|
| `failures_in_row` | int | failures of the step that failed last: raised, refused, or `failed` of a node tagged `retries`; 0 after a result of it |
| `aborts_in_row` | int | the same for runs that ended for a cause outside the model (ADR 0009), `lost` included |
| `failure_cause` | string | `error`, `refused`, or the failure kind; `""` with no failure |
| `failure_age` | int | seconds since that failure |
| `failed_on` | string | the engine's commit it happened on; `""` in an entry made before this ADR |
| `engine_commit` | string | the commit the serving process runs |

- A transient error of the code host counts in neither, as today; the core marks it as the daemon does.
- The entries `error` and `aborted` gain `"engine": "<commit>"`.

### Scheme

```toml
[workflows.task.interrupts."step held"]          # the same in every shipped workflow that runs steps
phase = "before"
when = "(failures_in_row >= 3 || aborts_in_row >= 5) && failed_on == engine_commit && failure_age < 3600"
to = "held"

[workflows.task.nodes.held]
kind = "wait"
until = "false"                                  # left when the interrupt no longer holds: the task goes on where it was
recheck = 300                                    # new key of a wait: seconds after which it is decided again
next = "stopped"

[workflows.task.edges."worker: round limit: orchestrator"]       # the same for each "<node>: round limit"
when = "role_answers('worker: round limit') && visits('worker: round limit') < 2"

[workflows.task.edges."worker: ask orchestrator"]                # the same for "reviewer: escalate orchestrator"
when = "result == 'ask_owner' && role_answers('worker') && result != 'no progress' && visits('orchestrator') < 12"
```

- `Daemon.fail` and `Core.failed` write no `gave up` for a scheme that has an interrupt reading `failures_in_row`. Between
  tries they wait `daemon.poll_interval`, as today.
- `scheme_check` refuses a scheme that runs steps and has no such interrupt.
- A round that began under an older pin keeps `gave up`, `daemon.failures`, `daemon.lost_limit` and the hidden edge until it
  ends or the owner repins it.

### Results that get a named ask

| Workflow | Results |
|---|---|
| `task` | `branch: no target`; `checks: none`; `push: refused`, `not shown`; `merge: closed`, `refused`, `unchecked`; `stands up again: failed`, `no scenario`, `no tool` |
| `task local` | `branch: no target`; `checks: none`; `merge locally: checkout not updated`; `stands up again` as above |
| `epic close` | `add tasks: partial`; `checkout target: no target`; `stands up again` as above |
| `finding` | `add tasks: partial`, `none`; `comment on task: no task` |

The scheme check gives the full list for the other shipped workflows; the task that builds decision 4 routes all of them.

### Settings

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `telegram.digest` | list | `["owner notice: filed", "round limit", "held"]` | what goes into the daily message instead of a message of its own |
| `telegram.digest_at` | `"HH:MM"`, local | `"09:00"` | when it is sent; nothing to tell, nothing sent |
| `repository_defaults.held_notice` | int ≥ 0 | `3` | tasks held for one cause before the notice; 0: never |
| `repairs.repository` | str | `""` | the repository a failure of the engine is entered in; `""`: none |
| `repairs.queue` | `first` \| `last` \| `none` | `last` | where its tasks stand when `queue.take = "order"`; `none`: the owner places them |
| `repository_defaults.approvals.<action>` | `owner` \| `none` | `owner` | for `push target`, `reply in threads`, `resolve threads`; `merge_without_owner` and `cards.confirm` stay as they are |

## Consequences

- A task can stand for a day and the phone stays silent. The digest and the inbox show it, with the cause.
- A repair reaches the held tasks when the engine runs it, not when its task is closed.
- A failure that no engine change cures is tried once an hour until somebody looks at the digest.
- An own workflow of a repository that relied on the hidden edge stops loading until it names an edge.
- Two ends stay outside the scheme, because it cannot be read there: a pin this engine cannot run (#1067) and settings that do
  not load. Both are told to the owner.
- Role questions that need no decision of the owner are not solved here: #1118 and #1119 take part of them.
