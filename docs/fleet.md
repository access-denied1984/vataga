# Fleet clocks

Fleet lease elapsed time uses `CLOCK_BOOTTIME` when available, so time spent asleep counts toward the lease cut-off. On platforms without `CLOCK_BOOTTIME`, it falls back to `time.monotonic()`, which may not count time spent asleep. On those platforms, a sleeping runner may not cut itself off promptly after waking.

## The hub

What a machine is follows from its settings: a runner when `hub.url` is set, else a hub when `hub.port` is above 0, else solo. The kind is read when the daemon starts.

At start the hub records its own machine row and, when there is none, the fleet's first term. It then adopts what its local journals show begun: each such task is leased to the hub, unless another machine has claimed or holds it, which is noted as a conflict.

A task is stepped on the hub only under the hub's lease. A task with no lease gets one when placement picks the hub and no other machine has begun it; otherwise the daemon logs why it waits. A task leased to another machine is read from that machine's replica.

## Placement

A task with no lease is placed among the candidates: the hub itself and each joined runner. `repositories.<name>.machines`, the
roles' `machines`, `on` and `prefer` pick among them (`vataga/engine/fleet/placement.py`). A runner is a candidate only when it
is online, has the repository in its `capabilities`, offers a model (`provider:model`; an external local provider only while it is up; a managed one only while its own verdict in `capabilities.local` is `open`: not paused, not failed, not inside `retry_after`, slots ignored; the hub's own candidate offers only models of providers declared in its own settings)
for every role the workflow runs, and reported a free slot in its latest poll. A repository only the hub is `on` for stays local.
Of the candidates that fit, `placement.rank` (shipped `["prefer", "slots"]`) orders them by its keys in turn: `models`, `prefer`, `slots` (see `docs/engine-settings.md`); the first is picked.

When a runner is picked, the hub grants it the lease (admission, C3), then queues one `start {reference, term, lease: {id, seq}}`
for it unless a `start` for that lease id is still unanswered. A task begun on the hub is never started on a runner. Later wakes of
a task leased to a runner are `wake {reference, why}` commands, one pending for each reference. A lease the hub adopted from a
runner's own journal gets no `start`.

The hub records each lease it started. When the runner's poll does not list such a lease (after a hub restart, a lost answer),
its `start` is queued again, at most once per `hub.lease_ttl`.

A task that cannot be placed waits, and the reason is the last Hold: `claimed by <machine>`, `leased to <machine>`,
`on <machine>`, `<machine> is being lost: <incident>`, or `no machine on for <repository>: <machine> <why>, ...` with `<why>` one of
`offline`, `off`, `no clone`, `no model for role <role>`, `no free slot`. `GET /api/tasks` and `GET /api/queue` show it as the
task's `hold` (`""` when none).

## Protected writes

Every outside write of the engine (tracker, code host, pushes) is admitted by the machine's write ledger before it is made
(`vataga/engine/writes/`), on a single machine too. A write whose outcome is unknown (a crash or a lost answer during the call)
stays open and is never sent again; overlapping writes wait (`write held: …`) until it is proven. The text a write posts ends with
the hidden marker `<!-- vataga-op:<id> -->`.

A held write is one state on every owner surface, under one id. Outside writes of people and integrations vataga does not
run are not covered.

- `GET /api/writes` lists, per repository, `writer`, `writer_online`, `handoff` (on the hub, `handoff waiting: <reason>`
  while a change of writer waits; else the machine the ledger was handed to, or null) and `open`: `{id, method, reference, scopes, since, legacy, verifiable}`, never an argument of a write. `open` is what
  this machine's own ledger holds, so the writer is the machine to ask. On a runner another machine reads as offline: only the
  hub knows who polls. `vataga engine writes` prints the same operations.
- `POST /api/writes/recheck {repository, id?, evidence?}` reads now and answers `{settled: {id: bool}}`.
- An operation open longer than `writes.notice_after` seconds (fleet; at least 60, shipped 900) gets one inbox notice in the
  repository's journal 0: `write held: <method> of <reference> waits for <id> (<reason>)`, with `recheck` and `seen`. `recheck`,
  or a text, runs the read for that operation and adds the result to the notice; the text is the evidence (the id of the
  review, comment, PR or issue the write made). Only a read that proves the outcome settles it, and the notice closes then.
  `seen` closes the notice alone: the operation stays open, and no second notice comes.
  While the service of the write is down, the operation gets no notice, and its time counts from the service's answer.
- To answer: the inbox (`POST /api/answer {qid, option?, text?}`), the bot (tap a button, or reply to the message with the
  text), or `vataga engine answer <repository>#0 recheck [text]`. With several notices open, the notice's id takes the place
  of `<repository>#0` (`vataga engine inbox` prints it).

## When the hub is gone

A runner is cut off when no poll succeeded for `hub.lease_ttl`, or none has succeeded since its start (the first failed poll starts the fallback, without waiting `hub.lease_ttl`), or the hub refused it. It then goes on by `hub.fallback`, a setting of its own machine:

| `hub.fallback` | New tasks | Tasks leased to it |
|---|---|---|
| `own` (shipped) | of the repositories whose `machines` is exactly this runner | go on in those repositories; in a shared one the running step ends and the next waits |
| `all` | of every repository it serves; a task may then run twice when the hub is alive behind a broken network | all go on |
| `none` | none | as with `own` |

The repositories' `machines` are read from the fleet keys last received, so the mode holds across a restart. Nothing is taken on the fallback before the first poll since the start has finished: its answer may bring a lease or a release. `repositories.<r>.on` and a workflow's `machines` do not narrow what a cut-off runner takes.

Writes pass the gate as always: a repository whose writer is this machine writes (see "One writer per repository"), another one waits with `writer unreachable`.

On reconnect the poll reports what the runner has begun (`begun_offsets`). The hub adopts those claims and names its leases in each poll answer (`leases`); a task taken on the fallback goes on once its lease is there, and until then it waits (`no lease`, and its writes are held). A lease named there that is newer than the one the runner holds (a task whose round ended and was taken anew while cut off) replaces it, and the task is woken; a step begun under the replaced one has its writes held and is tried again. One the hub cannot adopt, because another machine holds it, stays waiting. A `release` from the hub is applied before any further step of that task, and a released task is not taken on the fallback again.

## Answers to a question on another machine

An answer to a question another machine holds (its id ends in `~<machine>`, or its task is leased to that machine) is sent to that machine, which records it in its own journal. The hub never writes to the replica. An online machine's own result is the answer. For an offline machine the answer is queued: `202 {"queued": true, "command": id}` (a bot tap says `queued`), it is delivered at the machine's next poll, and `GET /api/commands/{id}` tells what became of it. A second answer to the same question is refused by the machine as `already answered`. Revoking a machine drops its queued answers.

## A machine's own settings

`GET /api/machines/{m}/settings[?section=]` and `PUT /api/machines/{m}/settings {version, set, reset}` on the hub read and write the settings of the machine `{m}` as `/api/settings` does. For the hub's own name they are the local ones. Another machine gets the command `settings.get` or `settings.put` and runs it as its own local listener; its answer is the owner's answer, and with no result within `hub.relay_wait` it is 202 as for other relayed actions.

`POST /api/providers/{p}/stop-runs` gives back the runs going on the managed provider `{p}` and answers `{stopped: [reference]}`. A hub that does not declare `{p}` itself finds the machine that reported it and sends it the command `provider.stop {provider}`; its answer is the owner's answer (offline: 409 `<machine> offline`; with no result within `hub.relay_wait`: 202). When several machines report `{p}` the answer is 409 `{p} is on <m1>, <m2>`; when none does, 404. `?machine=<m>` (another machine, on a hub) sends the command to that machine whatever the name is elsewhere; the bot's stop button uses it for a provider listed on a runner.

Only the machine's own keys are written this way: a fleet key is refused with 400 `<key> is decided by the hub`, and there is no `repository`. The hub refuses, before anything is sent, a secret value and what `web.settings_edit` and `web.public_readonly` of the hub forbid the listener of the request; from the public listener this includes the reset of a table such a pattern reaches into. An offline machine gives 409 `<m> offline`; the command is never queued.

`vataga machine settings <m> show [key]` reads the section of `key` (default `providers`) and prints each key under it with its value (JSON) and layer; `set <key>=<value> ...` and `reset <key> ...` write on the version `show` read, so a stale one is refused. A value is read as a TOML value (`3`, `true`, `"a b"`, `["x", "y"]`) and is a string when it is none. The refusal of the hub or the machine (`<m> offline`, an unknown key, a secret) is printed as it came. The same is possible from the own bot (`telegram.via = "bot"`): an owner's message `/machine <m> show [key]` or `/machine <m> set <key>=<value> ...` is relayed to the same route and the answer quotes the machine's reply or refusal; a message of anyone else is answered `not allowed`. Neither takes a secret: put it in a file the setting names.

The owner's message `/providers` lists each managed provider of the fleet (this machine's, and on a hub every runner's) as `<p> on <machine>: <state>[, paused until <t>]`, one message each, with the buttons `Not now — after the running role` (`providers.<p>.paused_until = "always"`), `Not now — stop the running role` (the same pause, then `POST /api/providers/<p>/stop-runs`) and `Resume` (unsets the pause). A pause on another machine is written through `PUT /api/machines/<m>/settings`. A button acts only while the provider is still at its place in the list the message was sent with; else the answer is `changed`.

## Chat with a session on another machine

`POST /api/chat` takes an optional `machine`; without it the message goes to the machine of the journal the task is read from. A session is opened only where it was recorded, so another machine's message is relayed there: its outbox and reply stay on that machine, and the hub never writes to the replica. An offline machine answers `409 "<machine> offline"` and nothing is queued for it. A machine counts as online for a while after its last poll: a message sent to one that just died waits and is delivered when it returns. A message delivered again after the machine restarted is not sent as a second one. The machine only admits the message (`202`, `queued`) and its daemon sends it when a slot is free; read it with `GET /api/chat`. A relay that takes longer than `hub.relay_wait` gives `202 {"command": id, "state": "sent"}`, and `GET /api/commands/{id}` returns the message once the machine has it. `GET /api/chat` takes the same `machine`. `GET /api/task` lists the sessions of every machine's journal; the `open` command of another machine's session is to be run on that machine.

## Moving a task

`POST /api/task/move {"ref", "machine", "ahead_seen"}` on the hub (`vataga machine move <ref> <machine>`) gives a leased task to another machine, which starts it at once. The CLI reads `ahead` (`{count, as_of}`: the commits of the task's worktree that the remote has not, from the holder's last poll; `GET /api/task` has it only for a leased task whose machine reported one) from `GET /api/task`, prints it, and moves only with `--yes`. Those commits stay on the old machine; the move does not carry them.

The whole move is one step under `claims.admission`, so two moves cannot interleave: the loser sees the new lease and is refused. Answers: `200 {"ok": true, "lease": {"machine", "seq"}}`; `404` for an unknown reference; `409 {"error": "ahead changed", "ahead", "as_of"}` when the old machine's last reported count differs from `ahead_seen` (no report counts as 0); `409 {"error": "<machine> may not run <repository>"}` when the target is outside the task's set (`repositories.<r>.machines` and the workflow's, narrowed by the `machines` of each role the workflow runs); `409` also for a task that holds no lease, one already on the target, a target that has not joined or is being lost, and a task another machine claims. Also `409` when the hub is the old machine and its step lock stays busy, so the local run cannot be stopped. The lease, the claims and the queue are as before an answer other than 200; the only trace is the legacy operations registered for the old machine's unprotected writes, which stay until that machine confirms them stopped.

In that step the hub registers the old machine's unprotected handles of the task, from its last kept report (`unprotected`), as open legacy operations at the repository's writer (W8), so they hold the overlapping writes of the new generation until the old machine confirms them stopped; it releases the old machine's claim (`claims.release`, which also records `released: {machine: [ref]}` in `claims.json`) and its lease, grants the lease to the target (a new id and seq; `on_grant` fences the writer), queues `release {reference}` to the old machine (`stop` is part of `release`) and sends `start` to the target, or wakes the task locally when the target is the hub. `release` is queued also for a machine that is offline: it takes it, before any step, when it returns. While a machine's `released` mark is set, `reconcile` ignores its claim of the reference (no adoption, no conflict, no hold on a grant); a report of that machine that no longer holds the reference clears the mark. A move to a machine whose mark is set clears it. When the hub is the old machine, the move stops its local run the way the owner's Stop does (no `release` is queued), and its commits ahead are not counted (the hub does not poll itself). A grant that fails after the old lease was dropped gives the lease back to the old machine and answers `409`.

## One writer per repository

One machine admits every protected outside write of a repository, on its own write ledger. The hub resolves it at first use and keeps it in `<state>/fleet/writers.json`: `repositories.<r>.writer` when set, else the repository's only allowed machine, else the hub. When that rule later names another machine, the writer is handed over (below). Each poll answer carries the resolved table as `writers`, and a runner keeps it in `runner.json`.

A runner asks the hub before each write (`POST /api/hub/write`) and reports how it ended (`POST /api/hub/write-outcome`), each waiting `hub.request_timeout`. The hub admits only an operation of the lease the runner holds now (else `refused`, `superseded`). When the hub cannot be reached or its answer cannot be read, the write is held and nothing is sent.

When another machine than the hub is the writer, the hub asks it by the commands `admit`, `settle` and `fence`, both for its own writes and for a runner's, and the writer's ledger admits them. Each is waited for up to `hub.relay_wait`; with no result the write is held (`writer <m> has not answered`; a runner gets `pending`). An unanswered `admit` is withdrawn, so a writer that has not taken it never grants it; a grant the writer reports afterwards is settled `failed`, as nothing was sent; `settle` and `fence` stay queued until the writer takes them. A runner polls about every `hub.poll_wait`, so set `hub.relay_wait` above it, and `hub.request_timeout` above `hub.relay_wait`.

A runner that is the writer of a repository, as the hub last said, does not wait for a hub it cannot reach: its own ledger admits and settles. A hub that answers, even with an error, is reached; a status of 502 or above is taken as the answer of a proxy or tunnel in front of a gone hub, not of the hub.

### Changing the writer

At each tick the hub compares the table with what the settings resolve to. For another machine it waits until the old writer is online and sends it `handoff {repository, to}` (a hub that is the old writer does the same on its own ledger). The old writer records `handed_over` only while no operation is open there, under the ledger's lock, so a write is either granted before (and the handoff waits) or refused after with `writer moved to <m>` (the task waits and the daemon tries it again at its next poll, so it asks the new writer once the table has changed); while it answers `open ops` the command is sent again at the next tick. Then the new writer is sent `handoff` with its own name (a ledger it handed over earlier admits again) and, as `fence`, the generation of every lease of the repository, and the table changes. Each step may be repeated, so a crash between them is completed at a later tick. Once the old writer may have handed over, the handoff is finished before the setting can move the writer again. A machine that has not joined the hub is neither handed from nor to. Why a handoff waits is kept in `<state>/fleet/handoffs.json`.

A repository hold bars every later admission of the repository on its writer's ledger (`hold` record: `incident`, `runner`, `epoch`, and the ids open when it was installed). The writer command `hold {repository, incident, runner, epoch}` answers `held` or, for a repeat of the same key, `already`, with `open` (the grants made before the hold, which may still settle); the record is on disk before the answer. It is written under the ledger's lock, so every admission (local, a runner's, queued or legacy) is either granted before it and listed in `open`, or held after it with `repository held after loss <incident>`. Settling, a handoff and a restart keep the hold; only a separate authoritative reconciliation releases it (`release`). A hold makes no operation up and carries no token.

A handover carries every hold. The old writer's `handoff` answer names it (`writer`) and lists the holds of its ledger (`holds`: `incident`, `runner`, `epoch`, `open`), read in the same step as the `handed_over` record; from that record on the old ledger installs no hold and releases none (`writer moved to <m>`, so the caller asks the new writer), and it keeps the holds it had. Before the table names the new writer, and before it is sent `handoff` or the fences, the hub installs each hold there with `hold {repository, incident, runner, epoch, open}`: `open` carries the ids the old writer had open,; any ledger accepts it. The hub moves on only when every acknowledgement is `held` or `already` from the new writer, for that very key and `open`; any other answer, a refusal, an offline writer or a late reply to a command it gave up leaves the old writer in the table and the hold is asked again at the next tick. An answer that does not list its holds as well formed is not used: the old writer is asked again (`already` lists them). The transfer is kept in `<state>/fleet/handoffs.json` (`transfer`), so a restart or a crash resumes it, and installing a hold twice changes nothing. No hold or token is ever released or written by a handover.

A runner is not lost before its holds are in place. `DELETE /api/machines/{m}` (and any lease removal or reassignment that loses a runner) first derives every isolation-required repository the machine may affect, from the settings (`repositories.<r>.machines`, and every required repository under `hub.fallback = "all"`), its leases and every claim recorded for it, never from a report, so a runner that never reported or reported late is covered; a repository that is no longer configured or whose settings cannot be read counts as required. Under the machine's poll lock and the admission the hub persists an incident (`<state>/fleet/incidents.json`: `loss-<id>`, the machine, its last runner epoch or `unreported`, the repositories, each writer's acknowledgement) and its admission barrier: while the incident is open no lease is granted to or adopted for the machine. With no lock held it installs `hold {repository, incident, runner, epoch}` at each repository's writer (the hub's own ledger directly, another machine by command, waiting up to `hub.relay_wait`). Under the same locks again it validates the incident, that the permissions did not grow, that each acknowledgement is of the writer the table names now (`held` or `already`, for this very key) and that no handoff of the repository is pending; only then does the transition run and the incident close. Otherwise the route answers `409 {"error", "retry": true}` and the call is repeated: it resumes the same incident, a crash or an offline writer, a refusal, a late or uncertain reply or a changed writer leaves the machine joined, and no hold is installed twice. Holds are never released by the loss, nor by a movement that follows it. A solo daemon has no runners and is unchanged.

Only fences pass to the new writer, not the recorded results of settled operations.

A hold a loss left is released only by the authoritative reconciliation (`fleet/reconcile.py`). The hub asks the lost runner for the legacy handles it sees itself, not through the replica of its journals, which may lag: a poll answer carries `unprotected: {asks}`, one `ask` for each closed incident of the machine with a hold left (an ask is made after every hold of the incident is in place), and the runner answers in its next poll with `unprotected: {asks, incomplete, handles}`: the asks it had received before it looked, the repositories whose journals or settings it could not read, and every handle `{reference, handle, generation, stopped}` of its journals started without isolation (`stopped`: the leader has ended and no process of the user carries its `VATAGA_RUN` token; the token itself is never sent). The hub keeps a report only when `claims.register` accepted it as new, so a stale, replayed or reordered one decides nothing, and uses it for a hold only when its epoch is the epoch the hold was installed for, it echoes the incident's ask and its repository is not `incomplete`. A runner whose state was lost (another epoch), one that never sent a sequenced report (`unreported`) or an incomplete report leaves the hold in force. From its tick, with no lock held, the hub makes the reconciliation at the repository's writer (`ledger.reconcile`, the writer command `reconcile` for another machine; nothing is done while a handover of the repository is pending): each reported handle that is not confirmed stopped is registered as the open legacy operation `legacy:<ref>:<handle>` (port `run`, method `legacy`, scope `repo`, the generation the runner reported, an empty digest, a detail holding the handle) and the hold is released, in one step under the ledger's lock, so a crash leaves the hold in force and the repeat finishes. Only reported handles are registered. An operation is settled `done` by `call` once a later report of the same runner and epoch lists its handle as stopped; until then it holds every overlapping write, across a restart and a writer handover (a ledger with an open operation is not handed over). A solo daemon has no runners and is unchanged.

## Promoting a runner to the hub

`vataga hub promote` makes this machine the hub. It needs `hub.port` and `hub.listen_url` (else `409 {"error": "set hub.port and hub.listen_url first"}`, exit 1). The local daemon (`POST /api/hub/promote`, local listener only) takes the term `(highest number seen + 1, own name)` from the runner's saved state and stores it (`store.set_term`) first. It then gives the hub's store the machine rows from the token hashes the runner last received (never a token) and `writers.json` from the runner's copy. Last it unsets `hub.url` in one `machine_file.transaction` and the daemon exits with 75 to restart as the hub. The keys the hub sent (`fleet/<repository>.toml`) stay as the repository layer of a machine with no settings repository. A crash before the settings change leaves a runner from which promote yields the same term. `vataga hub status` prints the role, the term and the hub URL.
