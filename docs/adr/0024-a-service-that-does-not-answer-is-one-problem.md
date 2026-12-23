# 24. A service that does not answer is one problem

Status: accepted when the owner merges the pull request that adds this file. It replaces the notices of decision 7 and the
setting `sources.notice_after` of `0016-a-source-reads-within-its-budget.md`, decision 3 of
`0010-a-role-starts-only-after-its-rules-context.md` (the notice of a wait for the tracker), the notice `rate limit` of
`0017-a-notice-of-a-repository-stands-on-its-own.md`, and decision 5 and `run_failures.<kind>.notice` of
`0009-a-run-says-why-it-ended.md`. It takes these failures out of `0021-the-scheme-says-what-a-failure-does.md`.

## Context

- When GitHub answers with a server error, each task waits and tries again by itself. Nobody is told, and no screen says why
  the tasks stand. On 23 December four tasks met this within one hour.
- A `git push` that fails for the network is counted as a failure of the task (`daemon.transient_reason` knows only the
  errors of the GitHub API). After three the owner is asked about a task that has nothing wrong.
- A provider of models has a pause of its own already, shared by all tasks (`holds.json`, ADR 0009). Its notice stands in the
  journal 0 of each repository, so one provider can be told several times.
- An error in the middle of `add tasks` becomes the result `partial`, and a write cut off by the outage a notice of its own.

## Decision

1. **A service that does not answer is one problem of that service, not of the tasks.** The services are the code host with its
   git remote, the tracker, and each provider of models. One account of a service has at most one open problem, however many
   tasks, writes and repositories wait for it.
2. **Only the tasks that need the service wait.** Nothing is counted against them. They take no slot, and they go on by
   themselves when it answers.
3. **The engine asks a service that is down with one call at a time,** not with one for each task.
4. **Where a problem is shown, and after how long, is a setting of the service:** the queue, the inbox, Telegram. It is told
   once in each place and closes by itself.
5. **A service that fails again soon after it came back has the same problem still.** It is not told anew.
6. **What a service refuses for the content of one task is a failure of that task,** and the scheme says what follows
   (ADR 0021): a push refused for what a file holds, a merge refused by a rule of the branch.
7. **All problems that stop tasks have one store,** and the queue, the inbox and Telegram read it: a service, a need of the
   machine (ADR 0025), an error of the engine (ADR 0022), a workflow that does not load (ADR 0021).

## Contract

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `sources.<service>.show`, `providers.<p>.show` | table | `{ queue = 0, inbox = 600, telegram = 3600 }` | seconds from the start of the problem until it is shown in each place; a place left out is not used; `{}`: nowhere |
| `sources.<service>.show_login`, `providers.<p>.show_login` | table | `{ queue = 0, inbox = 0, telegram = 0 }` | the same while the reason is a refused login: waiting does not cure it |
| `sources.<service>.settle`, `providers.<p>.settle` | int | `600` | seconds a service has to answer before its next failure is a new problem |

- `sources.default` holds the shipped values. The keys belong to the machine: repositories share a service. A `show` of the
  owner replaces the shipped table whole. The code host's `show` holds for its git remote too.
- The store is `<state>/problems.json`, written under a lock by the daemon and the core: `{"key", "kind", "name", "reason", "since",
  "answered_at", "waiting": [<ref>], "repair", "shown": {"<place>": "<when>"}}`. A problem is no notice of journal 0, so it is one
  row and one message for all repositories. `shown` holds across `settle`.
- The key of a service is `service:<account>`, the account as ADR 0016 decision 3 names it; the row shows the service's name.
- **What is a failure of the service:** no connection, a timeout, a 5xx, a rate limit, a refused login (401), and a run ended
  `limit`, `unavailable` or `auth` by its provider. **What is not:** a 403 or 404 for one thing, a 405 of a merge, a rule of the branch.
  The adapters say which with the `reason` of their errors (`scope` is split, 405 is no longer `transient`); the git tools gain the
  same field. Anything they cannot tell is a failure of the task.
- A step that meets such a failure returns a wait `source <name> busy until <time>` (ADR 0016), or `<name> does not answer` with no time known,
  and writes no `error`. A pass of the core that meets it opens the
  problem for the tasks that wait for its keys. An action never turns it into a result.
- A git call that fails before it sends says that nothing was written. A write whose outcome is unknown is proved before it is
  written again, as today; while its service is down it has no notice of its own (`writes.notice_after` counts from the answer).
- A hold of a provider stays in `holds.json` with its kinds and times. `waiting` lists the tasks whose roles have no open model.
  The owner releases a hold from the row of its problem, which closes when the hold ends or a run of the provider succeeds.
- A problem is shown only while a task waits for it, and `seen` puts its row in the inbox away until it is a new problem. A problem of
  the kind `settings` or `machine` is shown also when no task waits.
- On a fleet a runner reports its open problems with its poll. The hub shows them and applies `show`: a service account once for
  all machines, the other kinds with the name of the machine.
- The place `queue` is the Tasks page: the rows stand above its segment, so Now, Queue and Done all show them. One row for each
  problem says what is wrong, since when, how many tasks wait and which task repairs it; a tap lists the tasks and the reason.
  Each waiting task says in its own row what it waits for.
- `GET /api/problems` answers `[{key, kind: "service" | "machine" | "engine" | "settings", name, reason, since, waiting: [<ref>], repair: <ref> | null}]`,
  only those `show.queue` shows now. Story: `Tasks/Problems`.
- `telegram.quiet_hours` holds for the message. `telegram.notify` filters questions and notices, not problems.

## Consequences

- A login that is refused stops every task of its account and is told at once, as a provider's is today.
- Two services that fail together are two rows and two messages.
- #1296 builds the pass and its budget; its notice of a long busy is this problem instead.
