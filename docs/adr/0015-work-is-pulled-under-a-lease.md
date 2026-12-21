# 15. Work is pulled under a lease

Status: accepted when the owner merges the pull request that adds this file. It replaces the daemon's loop
(`Daemon.tick`) for the repositories it serves, and in the end everywhere; ADR 0016 is its other half (what the
outside world is read through).

## Context

The daemon does everything in one loop, one phase after another (`vataga/engine/daemon.py:1824-1868`): it reloads the
settings, polls every tracker and code host, handles the webhooks, rechecks the open writes, runs the fleet, watches
the agents, harvests and dispatches the steps, updates its code, notifies the owner and, last, writes its heartbeat.
Only `run.step` and `chat.flush` run apart, in a pool of 32 threads (`daemon.py:384`).

- **One slow thing holds everything.** Every read of the poll and of a webhook runs in the loop's thread
  (`daemon.py:844-858`, `:1129-1156`). The CtrlN adapter sleeps on a 429 in whatever thread called it, up to six
  tries of 61 s (`vataga_ctrln/engine.py:80-103`); a cold poll of `rzd-pak` on 21 December took about 600 s, and from
  18:46 to 19:41 the loop hung.
- **A long loop looks like a dead daemon.** The heartbeat is written once per loop, at its end (`daemon.py:1868`,
  `orphans.beat`); a restarted daemon judges the one before by its age (`orphans.expired`). At 15:22 and at 19:4x on
  21 December restarts stopped tasks in flight "stopped by the owner". ADR 0004 decisions 3-5 (#1124, #1125) patch
  this inside the loop.
- **Finished checks stay zombies.** A command or an adapter agent is a child of the engine object that started it and
  is reaped only by that object's `poll` (`adapters/command_check.py:45,98`, `adapter_agent.py:78,147`). A settings
  reload drops every engine object (`daemon.py:486`), so the children of the dropped ones are never reaped. On
  21 December the checks of #1115, #1116, #1124 and #1133 stood as `<defunct>` while their tasks waited.
- **The state between loops is in memory, unguarded.** `known`, `woken`, `busy`, `flying` and about forty other fields
  live on the `Daemon` object (`daemon.py:380-449`); the API threads call `reload()` on it from their own thread
  (`api.py:661,669,694,713,924`).
- **The fleet is already pulled, but not on one path.**
  - A runner polls the hub and runs the tasks leased to it (`fleet/runner.py:827-853`); it runs the same `run.step`
    as the hub (`daemon.py:1625`).
  - The hub runs its own tasks in its loop, under a lease row that is never renewed and has no cut-off
    (`fleet/hub.py:478-491`).
  - No lease expires: `drop_lease` is called only when a round ends, on a conflict, or on a move
    (`fleet/lease_lifecycle.py:35-89`, `hub.py:255,526,565`). A runner that went away keeps its tasks until the owner
    answers `wait`, `stop` or `move` (`hub.on_lost = "ask"`, `hub.py:272-325`).
  - A runner that lost the hub goes on by `hub.fallback` (`own`, `all`, `none`) and may discover tasks by itself
    (`runner.py:432-464`), while the hub may have given them to another machine.
- **What stays.** `run.step` (one step of one task, journalled before and after, recovering its started runs,
  `run.py:2926-2953`), the journals, the write ledger and its fence (`writes/ledger.py:204-253`), the runs apart from
  the daemon (ADR 0004) and the hub-runner protocol (`fleet/routes.py:474-475`).

vataga is open source: the design is for any number of machines; one machine is the case of one.

## Decision

1. **A core serves a repository whose settings say so.**
   - The core is a process of its own, `vataga engine core`, one per machine, under its own lock
     (`<state>/core/lock`) and its own unit.
   - A repository is served by the core when `repositories.<r>.core = "pull"`; else by the daemon. The daemon skips a
     pulled repository in every phase (poll, hooks, dispatch, recheck, notices, fleet); the core serves nothing else.
     Taking it back is removing the key.
   - Two processes never step one task: `run.step` takes the task's lock without waiting (`run.py:2929-2931`), and
     the ledger admits a write under its own lock (`writes/ledger.py:175`).
   - Until every repository is pulled, the daemon keeps the API, the bot, chats and its own update. A webhook of a
     pulled repository reaching the API is written as an event into the core's store (ADR 0016 decision 1), and the
     daemon reads nothing for it.
   - When no repository is left to the daemon, the core serves the API, the bot, chats and the update, and
     `Daemon.tick` goes.
2. **The core's store is SQLite and holds no truth.**
   - `<state>/core/core.db` in WAL mode holds the events, the ready tasks, the leases, the sources' state and the
     facts cache (ADR 0016).
   - The journals of the tasks and the write ledger stay the truth. A store that is gone or unreadable is made again:
     the ready tasks from the journals (every begun journal whose round has not ended is ready), the rest by the
     sources' next reads. Nothing in it is needed to step a task right, only to step it soon.
3. **An event makes a task ready; one row per task.**
   - The kinds: `hook` (a webhook), `changed` (a source read a fact that differs), `answered` (the owner's answer or a
     wake file), `run ended` (decision 6), `step ended` (an executor's result with `more` or a next step),
     `retry` (a `Wait` with `retry` came due), `lease lost` (decision 4), `settings` (the settings changed).
   - An event of a task inserts or updates its ready row (`reason` the last kind, `since` the first); many events
     before the task is taken are one step.
   - The ready tasks are taken in the order the daemon uses today (`Daemon.sort_key`, `daemon.py:1538-1547`) with the
     classes of ADR 0004 decision 3 first: a task with a finished run or a step to record, another begun task, a task
     that waits for the owner, a task not begun.
4. **A task is stepped only under a lease.**
   - A lease is a row: the task, the executor (`<machine>/<epoch>`, the epoch a number the core takes at its start),
     the generation (`term`, `seq`, as today, `fleet/store.py:234-236`), `since`, `until`.
   - It is granted in one `BEGIN IMMEDIATE` transaction that reads that no live lease of the task is held by another
     executor; two executors never hold one task.
   - The executor renews it every `lease.ttl / 3` seconds while it holds the task (a step in flight, or a run of the
     task's that goes on).
   - The hub's own executor takes leases from the same table, in process, by the same functions; a runner takes them
     by HTTP (decision 8). There is one path.
   - **After a restart** the core takes back at once the leases of its own machine's earlier epochs: holding
     `<state>/core/lock` proves that no earlier core of this machine runs. It waits for nothing.
   - **A lease that expired** returns its task to the ready tasks, to be taken by any executor that may run it
     (placement, as today, `fleet/placement.py:90-124`). It continues from its pushed branch; the work the lost
     machine had not pushed is lost.
   - **The generation fences the old holder.** Every grant raises the fence at the repository's writer, as today
     (`hub.py:603-614`); a write or a push of an older generation is refused (`writes/ledger.py:218-222`;
     `("git", "push")` is a gated write, `writes/scopes.py:144`).
   - **A machine that comes back** after its lease was given away (it learns it at its first renewal, which answers
     `lost`) stops its runs of that task (`processes.stop_run`), records nothing for them in the task's journal, and
     drops the task's worktree to the kept-work rules of ADR 0004 decision 6.
   - `hub.on_lost` goes: no lost machine waits for the owner's answer.
5. **An executor steps one task at a time per lease, in a thread.**
   - The core is one asyncio loop. A step is `asyncio.to_thread(run.step, engine, reference)`; a chat flush the same.
     The loop itself makes no outside call and no blocking file call beyond its store.
   - The slots are today's (`queue.parallel`, `repositories.<r>.parallel`); a ready task is taken only into a free
     slot.
   - The outcome is applied in one transaction: the lease is renewed or released (`End`, or nothing left running), the
     task is ready again (`more`, a next step), or a `retry` event is set for `Wait(retry)`.
   - A step that raises is journalled as today (`Daemon.failed`, `daemon.py:1791-1803`) and counted by `failures`.
   - A step that runs longer than `core.step_timeout` is logged, its lease is kept, and the executor takes no other
     task in its slot until it ends; the thread is not killed.
6. **A run's end is an event; the core reaps its children.**
   - Every wrapper (`processes.wrapper`, `capture_command_for`, `command_for`, `argv_command_for`) writes, after
     `exit`, the end mark `<state>/core/ended/<handle>`. The core learns of it at once (inotify on Linux, else a look
     at the folder every `core.watch_interval`) and writes a `run ended` event of the task that holds the handle.
   - Every `core.run_check_interval` seconds the core looks at each run of a held task: a run whose leader is gone
     with no end mark is a `run ended` event too (its step then records it lost, ADR 0004 decision 4).
   - The core reaps every child it has, whichever engine object started it (`os.waitpid(-1, WNOHANG)` on `SIGCHLD`),
     so no finished run is a zombie.
7. **Nothing stops a run because a process went away.**
   - The core writes no heartbeat and runs no orphan watcher; a restart of the core stops nothing.
   - A run is stopped only by the owner (a stop of the task), by its timeout, by its task's stop, or by its machine
     after the machine lost the task's lease (decision 4).
   - The daemon keeps ADR 0004 decisions 3-5 (#1124, #1125) for the repositories it still serves.
8. **A runner pulls leases from the hub and does nothing on its own.**
   - A runner's executor asks the hub `POST /api/hub/take`, renews with `POST /api/hub/renew` and reports with
     `POST /api/hub/done`; the hub answers from its store in the same transactions as decision 4.
   - A runner that cannot reach the hub finishes its step in flight and starts no step after its lease's `until`; its
     runs go on. When the hub answers again and the lease was not given away, it renews it and goes on.
   - `hub.fallback` goes: no runner discovers or steps a task the hub did not lease to it.
   - These tasks come after every repository of the owner's machine is pulled (decision 1).
9. **The code is two contexts** (ADR 0002): `vataga/dispatch` (core: the ready tasks, the leases, the executors, the
   run ends) and `vataga/intake` (supporting: ADR 0016). `run.step`, the journals, the ledger, the processes and the
   fleet's HTTP protocol are legacy code the `adapters` of `vataga/dispatch` call. The name `vataga/core` is not used:
   the old core of that name was deleted on 11 December (`6da73f60`).
10. **No screen changes.** Why a task waits is the `hold` it already has in `GET /api/tasks` and `GET /api/queue`
    (`docs/fleet.md`), with new texts (Contract). No story is added.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repositories.<r>.core` | `"pull"` or absent | absent | the core serves the repository; absent, the daemon does |
| `lease.ttl` | int ≥ 10 | `120` | seconds a lease lasts without a renewal; renewed every third of it. Replaces `hub.lease_ttl` (read as this key while it is set) |
| `core.step_timeout` | int ≥ 60 | `1800` | seconds after which a step in flight is logged as slow; its slot stays taken |
| `core.watch_interval` | int ≥ 1 | `1` | seconds between looks at `<state>/core/ended/` where inotify is not there |
| `core.run_check_interval` | int ≥ 5 | `30` | seconds between looks at the leaders of the runs of the held tasks |
| `core.events_keep` | int ≥ 100 | `10000` | the events kept in the store; the oldest go first |
| `hub.on_lost`, `hub.fallback` | — | removed | a settings file that sets them is refused with the text `<key> is gone: a lease that expires returns its task (docs/adr/0015-work-is-pulled-under-a-lease.md)` |

### Store (`vataga/dispatch/adapters/store.py`, `<state>/core/core.db`, WAL)

```sql
CREATE TABLE ready   (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, reason TEXT NOT NULL, since REAL NOT NULL,
                      due REAL NOT NULL);           -- due: now, or the time of a retry
CREATE TABLE leases  (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, executor TEXT NOT NULL,
                      term_number INTEGER NOT NULL, term_name TEXT NOT NULL, seq INTEGER NOT NULL,
                      since REAL NOT NULL, until REAL NOT NULL);
CREATE TABLE lease_seq (one INTEGER PRIMARY KEY CHECK (one = 1), seq INTEGER NOT NULL);
CREATE TABLE epochs  (machine TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
CREATE TABLE events  (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, reference TEXT, repository TEXT,
                      body TEXT);                   -- JSON; kept `core.events_keep` rows
```

### Domain (`vataga/dispatch/domain`)

```python
@dataclass(frozen=True)
class Executor:
    machine: str
    epoch: int

@dataclass(frozen=True)
class Lease:
    reference: str
    executor: Executor
    generation: tuple[int, str, int]      # (term number, term name, seq)
    since: float
    until: float

class Taken(NamedTuple):  lease: Lease
class Busy(NamedTuple):   holder: Executor          # another executor holds a live lease
class Lost(NamedTuple):   holder: Executor | None   # a renewal of a lease that was given away (or dropped)

EVENT_KINDS = ("hook", "changed", "answered", "run ended", "step ended", "retry", "lease lost", "settings")

def take(held: Lease | None, executor: Executor, now: float, ttl: int, seq: int, term) -> Taken | Busy: ...
    # a live lease of another executor is Busy; one of the same machine's earlier epoch, or an expired one, is taken
def renew(held: Lease | None, executor: Executor, now: float, ttl: int) -> Taken | Lost: ...
def order(ready: list[Ready], classes: Callable[[str], int]) -> list[Ready]: ...   # ADR 0004 classes, then sort_key
```

### Use cases (`vataga/dispatch/application`)

```python
def record_event(store, kind: str, reference: str | None, repository: str, body: dict, now: float) -> None: ...
def take_ready(store, executor: Executor, free: dict[str, int], now: float) -> list[Lease]: ...
def renew_leases(store, executor: Executor, now: float) -> list[Lost]: ...
def settle(store, lease: Lease, outcome: Outcome, now: float) -> None: ...    # decision 5
def restore(store, journals: Iterable[tuple[str, list[dict]]], now: float) -> int: ...   # decision 2; the ready rows made
```

### Process (`vataga/dispatch/adapters/serve.py`, `vataga/cli.py`)

- `vataga engine core [--config <machine file>]`: takes `<state>/core/lock` (exit 3 when held), writes its epoch,
  restores the store when it is gone, then serves.
- `vataga engine install` writes the unit `vataga-core.service` beside `vataga-engine.service`: `KillMode=process`,
  `Restart=on-failure`, `OOMPolicy=continue`, `TimeoutStopSec` = `daemon.stop_wait` + 30.
- The daemon's `served` skips a repository with `core = "pull"` (`settings.py:1892` and the daemon's `engines()`).

### Run end (`vataga/engine/processes.py`)

- Each wrapper appends, after it moved `exit` into place:
  `mkdir -p "$VATAGA_ENDED" && : > "$VATAGA_ENDED/<handle>.tmp" && mv "$VATAGA_ENDED/<handle>.tmp" "$VATAGA_ENDED/<handle>"`,
  with `VATAGA_ENDED=<state>/core/ended` in the run's environment. A wrapper of an older format writes none; the run
  check (decision 6) covers it.
- `processes.reap_children() -> list[int]`: every exited child of this process, reaped.

### Hub (`vataga/engine/fleet/routes.py`)

```
POST /api/hub/take   {"slots": {"<repository>": n}, "capabilities": {...}}   -> {"leases": [Lease]}
POST /api/hub/renew  {"leases": ["<reference>", ...]}                          -> {"renewed": [Lease], "lost": ["<reference>"]}
POST /api/hub/done   {"reference": "<ref>", "generation": [n, "name", seq], "outcome": {...}} -> {"ok": true}
```

Each with the `Machine <token>` header, as every hub route but join (`api.py:1273-1284`).

### Why a task waits (`hold` in `GET /api/tasks`, `GET /api/queue`)

- `leased to <machine> until <HH:MM>`
- `ready since <HH:MM>: no free slot`
- `waits for facts: <source>` and `source <name> busy until <HH:MM>` (ADR 0016)

### Journal

No new entry. A step's entries are `run.step`'s; a run a machine stopped after it lost the lease writes nothing in the
task's journal (the new holder's step records the run lost by its handle, ADR 0004 decision 4).

## Consequences

- A slow or dead source holds only the tasks that wait on it; no restart stops a run.
- The core and the daemon run side by side while repositories move; each serves its own.
- `orphans.py`, the heartbeat, `stop_orphans`, `watch_agents`, `harvest`, `dispatch` and the poll go with the daemon's
  loop when the last repository is pulled.
- A machine that loses a lease loses the work it had not pushed.
- A runner without the hub does no new work; `hub.fallback = "all"` users lose that mode.
