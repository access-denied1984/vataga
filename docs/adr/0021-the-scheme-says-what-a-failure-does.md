# 21. The scheme says what a failure does

Status: accepted when the owner merges the pull request that adds this file. It amends decisions 1 and 5 of
`0003-a-question-reaches-whoever-can-answer-it.md`, decision 4 of `0004-work-survives-the-daemon.md`, decision 6 of
`0006-a-task-is-cut-by-whoever-files-it.md`, decisions 4 and 5 of `0009-a-run-says-why-it-ended.md`, decision 6 of
`0015-work-is-pulled-under-a-lease.md`, decisions 8 and 9 of `0018-the-target-is-taken-in-once.md` and decision 4 of
`0020-a-branch-somebody-else-pushed-to.md`: wherever they say that a step ends in `<step>: gave up`, or that a result with
no edge is a question, this file says what happens instead.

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
  `<step>: gave up` (`Daemon.fail`). The core counts only a step that raised, and tries the others again without end
  (`Core.harvest`).
- **A node with `next` and no default edge of its own gets a hidden one to `@owner`** (`vataga/engine/scheme.py`, `parse`).
- **The rounds of the answering role are counted over the whole round of the task,** and are checked after it answered. From
  its fifth run on, its valid answer to a role is dropped and the owner gets the question.
- **That count is also the only bound of the loops through the answering role:** its "one more round" sets the count of the
  worker or the reviewer back to zero. #1150 removes the count. Simulated on its branch, a task whose reviewer never passes
  was still going after 600 steps, and so were the loops through `stands up` and `qa`.

## Decision

1. **The engine names no one.** Who is asked, what is tried and when it is tried again are nodes, edges and interrupts of the
   scheme. No second list of failures and reactions stands beside it.
2. **A condition can read a failure:** how many times in a row a step failed, why, how long ago, and on which commit of the
   engine. The daemon and the core count with the same function.
   - A step's count ends with a result of that same step or an answer of the owner. A result of another step does not end it.
     Failed reads of the facts are counted until a read works.
   - The facts say 0 once something else came after the failure: a result of any step, an answer or an action of the owner.
     An old failure holds nothing.
3. **A task whose step keeps failing waits for repair, and nobody is asked.** Each shipped workflow has one interrupt for all
   its steps, which leads to a `wait`. It comes before every other rule, so it also covers a setup, a retarget, giving back
   a stand and the closing step. The task takes no slot. It is tried again, once each time:
   - when the engine runs another commit;
   - after an hour.

   A run that was lost or refused five times is tried again only after six hours: it costs an agent each time. A repository
   that wants to be asked points the interrupt at an ask; that question holds the task until it is answered. The scheme can
   give it to the answering role. When that role cannot be started or fails too, the question is the owner's. `retry` puts the
   task back where it was, whoever says it.
4. **Every result has an edge.** The hidden edge goes. The scheme check refuses a node with a result no edge takes, and names
   both. A written edge to `@owner` stays valid: it is how a role's own question reaches him.
   - The shipped workflows get a named ask for each result that has none today. It is a decision: the answering role gets it
     first, where the workflow has one.
   - A limit without `on_limit` is refused too, except the answering role's: past it the owner gets the asker's question.
5. **An answer that was given is never dropped.** `rounds` of the answering role bounds its runs on one question that gave no
   valid answer. Every other bound is read before the role is asked, on the edge that leads to it:
   - it answers each ask of the scheme, a round limit or a failed stand, at most twice in a round of the task;
   - it is given a role's own question while it was started fewer than 12 times in the round, for whatever reason.

   Past that the question is the owner's. The scheme check refuses an edge that hands a question to the answering role
   (one that reads `role_answers`) and reads no `visits`.
6. **A forbidden word is avoided by who writes, and mended by who wrote.**
   - A role whose text or commits go to a `public` repository is given the words of the deny list with its task, and so is the
     reviewer. A setting of the provider can withhold them.
   - The engine checks what a role hands over, its answer and the messages of its commits, when its run ends and before it is
     recorded. When it finds a word, the role is run again and told the place and the word. After two such returns it is an
     ask, for the answering role first and then the owner.
   - The check of every outside write stays the last one. What it finds there no role can mend, such as a title: it is that ask.
   - Missing skills are a need of the machine (ADR 0025). An answering role that cannot start waits for its model like any role.
7. **A workflow that does not load stops its repository, not the engine.** The others go on, and the owner gets one notice
   that names the problem. The settings of the machine itself are checked before an update restarts the engine: the old
   one stays when the new one could not load them.
8. **What fails outside a step is a failure too.** When the facts of a task cannot be read, that is recorded and counted like
   a step that raised, and decision 3 holds the task.

## Contract

### Facts (`journal_facts`, `fact_registry`; `pin.REGISTRY` rises by one)

| Fact | Type | Meaning |
|---|---|---|
| `failures_in_row` | int | failures of the step that failed last: raised, refused, or `failed` of a node tagged `retries` |
| `aborts_in_row` | int | the same for runs that ended `lost`. A refusal of the provider (`limit`, `unavailable`, `auth`) is a failure of a service |
| `failure_cause` | string | `error`, `refused`, or the failure kind; `""` with no failure |
| `failure_age` | int | seconds since that failure |
| `failed_on` | string | the engine's commit it happened on; `""` in an entry made before this ADR |
| `words_in_row(node)` | int | results `forbidden word` of the node since its last other result |
| `engine_commit` | string | the commit the serving process runs |

- A failure of a service (GitHub, git's remote, the tracker, a provider) counts in neither: ADR 0024.
- A conflict is no failure. The abort that leaves a merge open for a role is marked `"conflict": true` and counts in neither:
  in `task`, `task local` and `pr comments` it goes to the role that writes the code, bounded by `fired('conflict') >= 5`.
  - The epics have no such role. A conflict met again after `retry` leads back to the ask `base conflict`, whose edge to the
    answering role reads `visits` as every other.
  - A conflict met by the merge itself (`merge locally`, and `merge` with `merge_via = "push"`) is the result `behind`: the target
    is taken in at `merge base`, and the conflict is met there.
- The entries `error` and `aborted` gain `"engine": "<commit>"`; `error` also `"at": "<file>:<line>"` (ADR 0022).

### Scheme

```toml
[workflows.task.interrupts."step fails"]         # in every shipped workflow that runs steps
phase = "first"
order = -1
when = "(failures_in_row >= 3 && failed_on == engine_commit && failure_age < 3600) || (aborts_in_row >= 5 && failure_age < 21600)"
to = "wait for repair"

[workflows.task.nodes."wait for repair"]
kind = "wait"
until = "false"                                  # left when the interrupt no longer holds: the task goes on where it was
recheck = 300                                    # new key of a wait: seconds after which it is decided again
next = "stopped"                                 # any end of the workflow; never taken

[workflows.task.edges."worker: round limit: orchestrator"]       # every ask with an edge to the answering role
when = "role_answers('worker: round limit') && visits('worker: round limit') < 2"

[workflows.task.edges."worker: ask orchestrator"]                # and every role's question
when = "result == 'ask_owner' && role_answers('worker') && result != 'no progress' && visits('orchestrator') < 12"
```

- An interrupt of the phase `first` whose condition reads only the facts above is decided from the journal alone
  (`run.step_of`), before the facts of the task are read and before a started step is recovered. The scheme check refuses
  another fact beside `failures_in_row`. A run that still goes on, a Stop and an ended round's own end come before it.
- The entries `started`, `waiting`, `note`, `notice`, `repair`, `released`, `asked` and the daemon's own end no count and leave
  the facts as they are. The `asked` entry of an ask this interrupt leads to is held as a question of the daemon is (`_held`).
- A read of the facts that fails is `{"error": "facts", ...}`; the first one that works after it is `{"read": "facts"}`, which ends the
  count and the wait. In the core the read is made by the pass (ADR 0016): it gives its failure to each task that waits for
  the key, and the entry is written there.
- An ask this interrupt leads to needs no edge to the answering role, and `scheme_check` demands none. Where the scheme has one, the
  `asked` entry is written before the role is started, and a role that raised, was refused, was lost or whose facts cannot be
  read is not started again for that ask: it is then the owner's. Its `retry` counts as a visit of the ask, the owner's does not.
  The shipped workflows have no such ask: a repository adds the node and its edges, and `docs/engine-settings.md` shows them.
- A task that comes to `wait for repair` gets one entry `{"repair": "<step>", "cause": "<cause>", "key": "<key>", "engine": "<commit>"}`.
  Tasks with one key wait for one cause. For a step that raised the key is the type of the error and the function at its place
  (ADR 0022, decision 4), whatever the step; for any other failure it is the step and the cause. The task waits until its step
  has a result, or its facts are read: a try that fails again is no new wait. The row of the task offers `retry`, `repin` and
  `stop`, and the problem is shown as ADR 0022 says.
- A workflow that does not load is a problem of the kind `settings` in the store of ADR 0024, shown at once in every place; it
  closes when the settings load.
- For such a scheme `Daemon.fail` and `Core.failed` write no `gave up`; the problem is shown by the same task, so that no
  release waits in silence. The tries before the interrupt holds are as today.
- `scheme_check`: a node needs a default edge only when a result is left without an edge; a scheme that runs steps needs an
  interrupt that reads `failures_in_row`. Results no code gives (`no question asked`, `setup: failed` outside its interrupt)
  need none.
- A round that began under an older pin keeps `gave up`, `daemon.failures`, `daemon.lost_limit` and the hidden edge until it
  ends or the owner repins it. New rounds do not read the two settings; the load says so once where a file sets them.

### Results that have no edge today

| Workflow | Results |
|---|---|
| `task` | `branch: no target`; `checks: none`; `push: not shown`; `merge`: `closed`, `refused`, `unchecked` |
| `task local` | `branch: no target`; `checks: none`; `merge locally: checkout not updated` |
| `epic` | `epic branch: no target`; `checks`: `base moved`, `failed`, `none`; `push: not shown`; `merge` as in `task` |
| `epic local` | `epic branch: no target`; `checks` as in `epic`; `merge locally: checkout not updated` |
| `epic close` | `checkout target: no target`; `add tasks: partial` |
| `pr comments` | `pr branch: no target`; `checks: base moved`; `push: not shown` |
| `finding` | `add tasks`: `partial`, `none`; `comment on task: no task` (no answering role here until #1166) |

- `stands up again` (`failed`, `no scenario`, `no tool`) leads to the asks of `stands up` wherever it stands.
- `worker: ask_owner`, `reviewer: escalate` and `fixer: ask_owner` get a written edge to `@owner` after the one to the
  answering role.
- A role's run whose answer or commit messages hold a forbidden word ends as `forbidden word`, beside `invalid question`. Its edge
  leads back to the same role with `counts = false`, so it spends no round, while the new fact `words_in_row(node)` is below 2: the
  results `forbidden word` of the node since its last other result. The answer is not recorded, only its places.
  - A run sent by `conflict` follows no edge; its word is found at the push. A planned step that is run again only for its words
    needs no new commit.
  - `<step>: forbidden word` stays an ask, now of the scheme, for what the check of the write finds. An action checks all its
    texts before its first write, so nothing is written twice. The update of a pull request's body leaves the old body and
    leads to that ask.
  - `providers.<p>.deny_terms` (bool, shipped `true`): the roles run by that provider are given the words.
  - The journal and the inbox name the place and never the word; the prompt reads it from the list when the role starts.
  - A deny list that cannot be read is a need of the machine (ADR 0025).
- `add tasks`, `split task` and `members` let a failure of a service through: the marker of each write finds what is there, and the
  next try goes on. `partial` is left for what the tracker refused.
- `rewritten` and `dropped` of ADR 0020 and `refused` of ADR 0018 get named asks in the tasks that build them.
- `push` gains the results `refused` (#1402, whose edge is a named ask) and `content refused`: the code host answers and does not take the branch for what its commits hold, such
  as a secret. Its edge leads to the worker, who is told the host's answer, and the review follows. It spends a round of the
  worker, so `worker: round limit` bounds it. A refusal the adapter does not recognise stays `refused`.
  - A new commit on top does not help, since the host reads every commit. The worker writes the commits anew that were never
    pushed; it is told which. `dropped` of ADR 0020 is about pushed commits only.

## Consequences

- A task the tracker closed while it waits for repair ends at its next try.
- A task can stand for up to an hour before the phone says so. The queue shows it at once, with the cause; the inbox and the phone follow (ADR 0022).
- A repair reaches the waiting tasks when the engine runs it, not when its task is closed.
- A failure that no engine change cures is tried once an hour until somebody acts on the notice.
- A workflow of a repository that relied on the hidden edge stops that repository until it names an edge. The recipe `push
  target` in `docs/engine-trackers.md` is changed with it.
- One end stays outside the scheme, because the scheme cannot be read there: a pin this engine cannot run (#1067).
- A conflict that nobody can solve in an epic is asked at most twice of the answering role, then of the owner.
