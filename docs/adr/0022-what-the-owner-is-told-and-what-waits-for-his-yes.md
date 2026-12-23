# 22. What the owner is told, and what waits for his yes

Status: accepted when the owner merges the pull request that adds this file. It builds on
`0021-the-scheme-says-what-a-failure-does.md`, extends `0008-findings-are-looked-into.md` (the engine enters findings of its
own failures; the notice of the filed tasks) and `0017-a-notice-of-a-repository-stands-on-its-own.md` (three notices more).

## Context

- Every notice reaches the phone as a message of its own. From 13 to 23 December 66 of them said that the tasks of a finding
  were filed, and each kept its finding open until the owner answered `noted`.
- With ADR 0021 a task can wait for repair and nobody is asked. The owner has to learn of it without a question.
- A failure of the engine is repaired only when somebody reads the journal and files a task.
- A merge and the filing of tasks have a setting that gives the owner's yes once for all. Five other writes have none.

## Decision

1. **What the owner is told at once and what in a digest is a setting, and so are the times of the digest.** A digest holds
   notices only. A question is always sent at once.
2. **The filed tasks of a finding are a notice.** The finding ends without an answer of the owner.
3. **A task that waits for repair is a notice for the digest. One cause that stops several tasks is another notice, told at
   once.** How many tasks is a setting.
4. **The engine files the repair of its own failure.** When a task comes to wait for repair because a step raised in the
   engine's code, the engine enters one finding for the cause, in the repository the settings name.
   - The place is the innermost line of the engine outside the helpers `repairs.helpers` lists: else every failed git command
     would be one place.
   - ADR 0014 keeps one finding per place. A failure of the workflow that looks into findings enters none; it is only told.
   - The tasks it files stand in the queue where `repairs.queue` says. The owner's `queue.order` is not rewritten.
   - Without a repository in the settings nothing is entered.
5. **Every write that waits for the owner's yes has a setting,** and what the settings hold today stays. Where a setting asks
   for his yes, no role's answer counts as that yes.

## Contract

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `telegram.digest` | list | `["filed", "waits for repair"]` | the notices that go into the digest, by the name of the notice; `[]`: each is sent by itself |
| `telegram.digest_at` | list | `["09:00"]` | the times it is sent, local; `"Mon 09:00"` is one weekday; nothing to tell, nothing sent |
| `repository_defaults.repairs.told_at` | int ≥ 0 | `3` | tasks that wait for one cause before the notice of decision 3; 0: never |
| `repairs.repository` | str | `""` | the repository a failure of the engine is entered in; it is served here and enables a workflow for findings, else the load says so |
| `repairs.queue` | `first` \| `last` \| `none` | `last` | where the tasks of a repair stand when `queue.take = "order"`; `none`: only where the owner puts them |
| `repairs.helpers` | list of globs | the git and HTTP helpers | files passed over when the place is looked for |
| `repository_defaults.approvals.<action>` | `owner` \| `none` | `owner` | for `push`, `push target`, `post review`, `reply in threads`, `resolve threads` |

- `approvals.<action>` is the `standing` of the action, and passes the ask node of the workflow as well as the gate of the
  write. Only the value `none` is a standing yes. `merge_without_owner` and `cards.confirm` stay as they are.
- Three notices, each opened once and never opened again while it stands:
  - `filed`, token `filed:<finding>`: one for each finding. It closes when it was sent, alone or in a digest.
  - `waits for repair`, token `waits:<task>`: one for each task. It closes when the step has a result or the round ends.
  - `repair needed`, token `repair:<key>`, not in the shipped digest: when `told_at` tasks wait for one key. It names them and
    the cause, and closes when none waits.
- `telegram.notify` still says which notices are sent at all.
- `owner notice: filed` leaves the workflow `finding`; the edge goes to `done`.
- A finding of a repair that ended is entered again when the failure comes back (`findings.enter` with `again`).
- A finding of a repair carries `"repair": "<key>"` in its record. Its open tasks (`findings.tasks_of`) join the order the
  queue is read in, not the file. The order belongs to whoever owns it: with a hub, its settings say it.
- With `cards.confirm = "owner"` the tasks of a repair wait for his yes like any others.

## Consequences

- The digest is the only sign of a task that waits alone. Taking `waits for repair` out of `telegram.digest` sends each.
- A repair that is itself broken is told, not repaired.
