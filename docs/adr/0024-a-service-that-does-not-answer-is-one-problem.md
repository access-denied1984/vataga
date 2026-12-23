# 24. A service that does not answer is one problem

Status: accepted when the owner merges the pull request that adds this file. It extends decision 7 of
`0016-a-source-reads-within-its-budget.md` from the rate limit to every failure of a service, and replaces its setting
`sources.notice_after`. It takes these failures out of `0021-the-scheme-says-what-a-failure-does.md`.

## Context

- When GitHub answers with a server error, each task waits and tries again by itself. Nobody is told, and no screen says why
  the tasks stand. On 23 December four tasks met this within one hour.
- A `git push` that fails for the network is counted as a failure of the task (`daemon.transient_reason` knows only the
  errors of the GitHub API). After three the owner is asked about a task that has nothing wrong.
- A provider of models has a pause of its own already, shared by all tasks (`holds.json`, ADR 0009).

## Decision

1. **A service that does not answer is one problem of that service, not of the tasks.** The services are the code host with its
   git remote, the tracker, and each provider of models. One service has at most one open problem, however many tasks wait.
2. **Only the tasks that need the service wait.** Nothing is counted against them. They take no slot, and they go on by
   themselves when it answers.
3. **The engine asks a service that is down with one call at a time,** not with one for each task.
4. **Where a problem is shown, and after how long, is a setting of the service:** the queue, the inbox, Telegram. It is told
   once in each place. The row and the notice close by themselves.
5. **A service that fails again soon after it came back has the same problem still.** It is not told anew.
6. **What a service refuses for the content of one task is a failure of that task,** and the scheme says what follows
   (ADR 0021): a push refused for what a file holds, a merge refused by a rule of the branch.

## Contract

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `sources.<service>.show` | table | `{ queue = 0, inbox = 600, telegram = 3600 }` | seconds from the start of the problem until it is shown in each place; a place left out is not used; `{}`: nowhere |
| `sources.<service>.settle` | int | `600` | seconds a service has to answer before its next failure is a new problem |

- `sources.default` holds the shipped values. The keys belong to the machine: repositories share a service. A `show` of the owner replaces the shipped table whole.
- A failure of the service is: no connection, a timeout, a 5xx, a rate limit, refused credentials. The adapters say so with the
  `reason` of their errors; the git tools gain the same field. Anything they cannot tell is a failure of the task.
- The state is one entry per service: `{"service", "reason", "since", "answered_at", "shown": {"<place>": "<when>"}}`. A hold of a
  provider stays in `holds.json` and is shown by the same setting; its kinds and times stay as ADR 0009 says.
- A step that meets such a failure returns a wait `service <name>` and writes no `error`. A write whose outcome is unknown is
  proved before it is written again, as today.
- The place `queue` is the Tasks page: the rows stand above its segment, so Now, Queue and Done all show them. One row for each
  problem says what is wrong, since when, how many tasks wait and which task repairs it; a tap lists the tasks and the reason.
  Each waiting task says in its own row what it waits for.
- `GET /api/problems` answers `[{key, kind: "service" | "machine" | "engine", name, reason, since, waiting: [<ref>], repair: <ref> | null}]`, only
  those `show.queue` shows now. The kinds `machine` (ADR 0025) and `engine` (ADR 0022) come from there. Story: `Tasks/Problems`.
- The notice has the token `service:<name>`. `telegram.quiet_hours` holds for the message.

## Consequences

- A token that ran out stops every task of the service and is told after an hour, unless `show` says sooner.
- Two services that fail together are two rows and two messages.
