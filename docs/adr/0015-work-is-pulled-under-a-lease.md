# 15. Work is pulled under a lease

Status: accepted when the owner merges the pull request that adds this file. It replaces the daemon's loop
(`Daemon.tick`) for the repositories it serves, and in the end everywhere; `0016-a-source-reads-within-its-budget.md`
is its other half (what the outside world is read through).

## Context

The daemon does everything in one loop, one phase after another (`vataga/engine/daemon.py:1824-1868`): it reloads the
settings, polls every tracker and code host, handles the webhooks, rechecks the open writes, runs the fleet, watches
the agents, harvests and dispatches the steps, updates its code, notifies the owner and, last, writes its heartbeat.
Only `run.step` and `chat.flush` run apart, in a pool of 32 threads (`daemon.py:384`).

- **One slow thing holds everything.** Every read of the poll and of a webhook runs in the loop's thread
  (`daemon.py:844-858`, `:1129-1156`). The CtrlN adapter sleeps on a 429 in whatever thread called it, five sleeps of
  up to 61 s, about 305 s per request (`vataga_ctrln/engine.py:87-98`); a cold poll of `rzd-pak` on 21 December took
  about 600 s, and from 18:46 to 19:41 the loop hung.
- **A long loop looks like a dead daemon.** The heartbeat is written once per loop, at its end (`daemon.py:1868`);
  a restarted daemon judges the one before by its age (`orphans.expired`). At 15:22 and at 19:4x on 21 December
  restarts stopped tasks in flight "stopped by the owner". ADR 0004 decisions 3-5 (#1124, #1125) patch this inside the
  loop.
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
  - A lease's generation (`term`, `seq`; `fleet/store.py:234-236`, the seq from `lease-seq.json`, bumped before the
    grant, `:205-206`) fences the writes of an older holder at the repository's writer (`writes/ledger.py:222-225`).
    A machine that is no hub's runner writes with the constant `NO_GENERATION` (`writes/context.py:53-57`); only a hub
    or a runner installs a generation source (`hub.py:152`, `runner.py:553`).
- **What stays.** `run.step` (one step of one task, journalled before and after, recovering its started runs,
  `run.py:2926-2953`), the journals, the write ledger and its fence, the runs apart from the daemon (ADR 0004).

vataga is open source: the design is for any number of machines; one machine is the case of one.

## Decision

1. **A core serves a repository whose settings say so.**
   - The core is a process of its own, `vataga engine core`, one per machine, under its own lock
     (`<state>/core/lock`) and its own unit.
   - A repository is **pulled** when `repositories.<r>.core = "pull"`: the core steps it and reads for it; the daemon's
     loop skips it in every phase. Taking it back is removing the key. A pulled repository must be handed over
     (`repositories.<r>.engine = "new"`, `settings.py:40`); one that is not is refused at load with
     `repositories.<r>.core = "pull" needs repositories.<r>.engine = "new"`.
   - The owner pulls a repository only after the tasks of this design up to `@task-intake-budget` are on `master`, and
     a repository whose tracker is CtrlN only after `@task-ctrln` too (until then its adapter sleeps on a 429, now in a
     thread of the core's pool); the order of the tasks makes the core complete for one repository before then.
   - An interim limit of `@task-core-serve`, lifted by `@task-fleet-pull` as this design says: a repository that a runner
     is on for (`repositories.<r>.on` names a machine other than the hub) is refused when pulled, with
     `repositories.<r>.core = "pull" needs the leases of the hub (docs/adr/0015-work-is-pulled-under-a-lease.md decision
     10)`, so the fleet's leases and the core's never hold one repository. It is no rule of the product: no example
     keeps it, and a unit test of `@task-core-serve` checks it until `@task-fleet-pull` removes it with the test.
   - Two processes never step one task: `run.step` takes the task's lock without waiting (`run.py:2929-2931`), and
     the ledger admits a write under its own lock (`writes/ledger.py:175`).
2. **While the daemon still runs, it is the core's front door, and the core does the rest.**
   - The daemon keeps the API, the bot and its own update. Its `served()` (`daemon.py:509-515`) still lists a pulled
     repository, so the API's engines, routes and views see it; its loop's phases use `looped()`, the served
     repositories that are not pulled.
   - What the API or a command does for a pulled repository is an event in the core's store, written with
     `dispatch.application.record_event` (SQLite in WAL allows both processes): a webhook (`hook`, ADR 0016), an
     answer or a wake (`daemon.wake(state, reference)` writes `answered` instead of the wake file), a message to a
     task's chat (`chat`, instead of `Daemon.ask_chat`), the owner's stop or release (`stop`, after the `stopping` or
     `releasing` entry the route writes as today).
   - The rows of a pulled repository's tasks in `GET /api/tasks` and `GET /api/queue` (`api.py:144-163,262`) take
     their `hold` and their facts from the core's store (`dispatch.application.rows`, `intake.application.facts_of`)
     instead of `daemon.known` and `facts.json`.
   - The owner is told as today: the daemon's journal watcher (`daemon.py:1927-1930`) sees the lines the core writes
     and runs `notify_owner`.
   - When the daemon updates the checkout (`update_code`, `daemon.py:779-813`), the core sees its runtime checkout's
     `HEAD` move (a local read, every `core.watch_interval`), waits for its steps in flight up to
     `daemon.update_wait`, and exits 75 to start again on the new code.
3. **The core does for its repositories what the loop did for them.**

   | Duty | In the loop | In the core | Task |
   |---|---|---|---|
   | find the tasks to work (`find`, `daemon.py:322-339`) | the poll | a **discovery pass** of the repository: `find` run on the core's pool, on the repository's interval and on a `hook` or `changed` event of a list; new references are ready | @task-core-serve (reads the ports directly), @task-intake-cache (from the cache) |
   | the owner's answers and wakes (`read_wakes`, `:1275`) | wake files | `answered` events | @task-core-door |
   | chats (`flush_chat`, `ask_chat`, `:1721-1752`) | after a harvest | a `chat` event, and after each step of the task, runs `chat.flush` on the pool | @task-core-door |
   | the owner's stop and release (`finish_stops`, `release_rounds`, `stop_round`, `:1402-1473`) | every loop | a `stop` event runs `stop_round` for the task, moved to `vataga/engine/stopping.py` | @task-core-door |
   | journal migrations (`migrate`, `:520-544`) | every loop | once at the core's start for each pulled repository, before any step | @task-core-door |
   | settings changes (`reload`, `:470-496`) | every loop | the core looks at the settings files' signature every `core.watch_interval`; a change is a `settings` event that makes every task of the changed repositories ready | @task-core-door |
   | the open writes (`recheck_writes`, `notice_writes`, `:1891-1925`) | every `writes.recheck_after` | a timed job per repository, on the pool | @task-core-door |
   | an idle queue, newer runs (`watch_idle`, `close_newer`, `:660-699`, `:1660-1683`) | every loop | timed jobs per repository after each discovery pass | @task-core-door |
   | an adapter's `changed` (`read_adapter_events`, `:1287`) | every loop | a `changed` event of the references it names, or a discovery pass | @task-intake-events |
   | the end of runs (`watch_agents`, `:1329-1349`) | every loop | decision 7 | @task-core-runs |
   | the chats the daemon flushes by itself (`flush_chats`, `:1752-1761`, called at `:812`, `:1569`, `:2051`) | at start, after an update, in a dispatch | they iterate `looped()`; a pulled repository's chats are flushed only by the core | @task-core-door |
   | the safety sweep (`wake_all`, every `daemon.safety_interval`, `:1848-1850`) | every loop | a timed job that makes every begun task of the repository ready | @task-core-door |
   | the stands (`reconcile_stands`, `:1475-1496`), the local models (`tend_models`, `:1870-1880`), the leftovers of runs (`scrub_leftovers`, `:1385-1400`), the legacy writes (`sweep_legacy_runs`, `:1903-1915`) | every loop, for the whole machine | the daemon keeps them for the whole machine while it runs; `scrub_leftovers` keeps every handle of a pulled repository's journals (not only `known`); the core takes them over as timed jobs when it serves alone | @task-core-door (the scrub), @task-core-alone |

   A timed job or a pass runs as a step does: on the core's pool (decision 6), one at a time per repository and kind,
   and it holds no lease.
4. **The core's store is SQLite and holds no truth.**
   - `<state>/core/core.db` in WAL mode holds the events, the ready tasks, the leases, the sources' state and the
     cache (ADR 0016).
   - The journals of the tasks and the write ledger stay the truth. A store that is gone or unreadable is made again:
     the ready tasks from the journals (every journal of a pulled repository whose round has not ended is ready), the
     rest by the sources' next reads. A hub whose store was made again grants no lease for `lease.ttl` seconds, so every
     runner that still holds one renews it first (a renewal of a lease the store does not hold puts it back, when its
     generation is the newest for that task).
5. **An event makes a task ready; one row per task.**
   - The kinds: `hook`, `changed`, `read` (ADR 0016), `answered`, `chat`, `stop`, `run ended` (decision 7),
     `step ended` (a step's outcome with `more` or a next step), `retry` (a time came), `lease lost` (decision 8),
     `settings`.
   - An event of a task inserts or updates its ready row (`reason` the last kind, `since` the first, `due` the
     earliest); many events before the task is taken are one step.
   - The ready tasks are taken in the order the daemon uses today (`Daemon.sort_key`, `daemon.py:1538-1547`) with the
     classes of ADR 0004 decision 3 first: a task with a finished run or a step to record, another begun task, a task
     that waits for the owner, a task not begun.
   - A step that waits for a time: `Outcome.retry_at` (new, Contract) sets `due`; a `retry` with no time (today's
     "at the next poll") is due at the repository's next discovery pass.
6. **An executor steps one task at a time per lease, on a sized pool.**
   - The core is one asyncio loop; it makes no outside call and no blocking call beyond its store. A step, a chat
     flush, a pass or a timed job runs with `loop.run_in_executor` on the core's own `ThreadPoolExecutor`
     (`max_workers` = `queue.parallel` + `core.spare_threads`), never on the default executor.
   - The slots are today's (`queue.parallel`, `repositories.<r>.parallel`); a ready task is taken only into a free
     slot.
   - The outcome is applied in one transaction: the lease is renewed or released (`End`, or nothing of the task left
     running), the task is ready again (`more`, a next step) or due at `retry_at`.
   - A step that raises is journalled as today (`Daemon.failed`, `daemon.py:1791-1803`) and counted by `failures`.
   - **A step that runs longer than `core.step_timeout` is hung.** Its slot is freed and its thread no longer counts
     toward the slots; its lease is kept and renewed, so no other executor takes the task while the thread may still
     write; the task is not stepped again until the thread ends; journal 0 of the repository holds one inbox notice
     `step <node> of <reference> hung for <minutes> min` with the option `seen`, closed when the thread ends. When the
     thread ends, its outcome is applied as any. A thread is never killed. With every thread of the pool hung the core
     starts no step and the notice says so.
   - The owner's stop of a task whose step is hung signals the task's runs at once (`stopping.stop_round` with no lock);
     its `stop` entry is written when the hung thread ends and frees the journal's lock.
7. **A run's end is an event; the core reaps only the leaders of runs.**
   - A run's end reaches the core by the first of three ways, each a `run ended` event of the task whose journal holds
     the handle:
     1. **the end mark** `<state>/core/ended/<handle>`, written after `exit` by the command wrapper
        (`processes.wrapper`, used by `command_for` and `argv_command_for`, `adapters/command_check.py:18-29`) and by
        vataga's own agent program after it wrote the agent's `exit` (`vataga/agents/cli.py:112`); an adapter agent's
        wrapper `exec`s its program (`processes.py:45-48`) and writes none. An isolated run may write the folder:
        `<state>/core/ended` is added to the writable paths `isolation.launch` is given for a command and for an adapter
        agent. The core learns of a mark at once (inotify on Linux, else a look at the folder every
        `core.watch_interval`);
     2. **a leader of `processes.LEADERS` that exited**, seen when the core polls them every `core.watch_interval`;
     3. **the run check** below, for a run of an earlier epoch or a plugin's agent.
   - Every `core.run_check_interval` seconds the core looks at each run of a task it holds: a run whose leader is
     gone with no end mark is a `run ended` event too (its step then records it lost, ADR 0004 decision 4).
   - The leaders a process started are kept in one registry of the process, `processes.LEADERS` (handle → `Popen`),
     filled by `command_check` (`:63,83`) and `adapter_agent` (`:125`) instead of each object's `children`; the core
     polls each of them every `core.watch_interval`, so a leader whose engine object was dropped is reaped too. No
     other child is reaped: the `git`, `gh` and command subprocesses of a step's thread keep their own exit codes.
8. **A task is stepped only under a lease.**
   - A lease is a row: the task, the executor (`<machine>/<epoch>`, the epoch a number the core takes at each start,
     kept in the store and, when the store is made again, taken above the epoch of the core's lock file
     `<state>/core/epoch`), the generation, `since`, `until`.
   - The generation is today's: on a machine that is no hub's runner, `NO_GENERATION`, as the daemon writes now, so a
     repository taken back by the daemon writes as before; on a hub, `(term, seq)` with the term of `term.json` and
     the seq of `lease-seq.json` (`fleet/store.py:205-206,253-261`), which live outside the store and rise across a
     lost store and a move. The core installs `writes.context.set_generation_source` from its leases.
   - It is granted in one `BEGIN IMMEDIATE` transaction that reads that no live lease of the task is held by another
     executor; two executors never hold one task.
   - The executor renews it every `lease.ttl / 3` seconds while it holds the task (a step in flight, a run of the
     task's that goes on, or a hung thread).
   - The hub's own executor takes leases from the same table, in process, by the same functions; a runner takes them
     by HTTP (decision 10). There is one path.
   - **After a restart** the core takes back at once the leases of its own machine's earlier epochs: holding
     `<state>/core/lock` proves that no earlier core of this machine runs. It waits for nothing.
   - **A lease that expired** returns its task to the ready tasks, to be taken by any executor that may run it
     (placement, as today, `fleet/placement.py:90-124`). It continues from its pushed branch; the work the lost machine
     had not pushed is lost.
   - **The generation fences the old holder.** Every grant on a hub raises the fence at the repository's writer, as
     today (`hub.py:603-614`); a write or a push of an older generation is refused (`writes/ledger.py:222-225`;
     `("git", "push")` is a gated write, `writes/scopes.py:144`).
   - **A machine that comes back** after its lease was given away (its first renewal answers `lost`) stops its runs of
     that task (`processes.stop_run`), records nothing for them in the task's journal, and leaves the task's worktree
     to the kept-work rules of ADR 0004 decision 6.
   - `hub.on_lost` goes: no lost machine waits for the owner's answer.
9. **Nothing stops a run because a process went away.**
   - The core writes no heartbeat and runs no orphan watcher; a restart of the core stops nothing.
   - A run is stopped only by the owner (a stop of the task), by its timeout, or by its machine after the machine lost
     the task's lease (decision 8).
   - The daemon keeps ADR 0004 decisions 3-5 (#1124, #1125) for the repositories it still loops over. Its orphan
     watcher (`orphans.watch`, `orphans.py:106-120`) knows no repository, so the core marks every run of a task it
     holds with the file `<run folder>/core` (at the take, and for each run started under its lease), and
     `orphans.candidates` (`orphans.py:70-79`) skips a folder that holds it: the daemon's death stops no run of the
     core.
10. **A runner pulls leases from the hub and does nothing on its own.**
    - A runner's executor takes with `POST /api/hub/take`, renews with `POST /api/hub/renew` and reports with
      `POST /api/hub/done` (Contract); the hub answers from its store in the same transactions as decision 8.
    - A runner that cannot reach the hub finishes its step in flight and starts no step after its lease's `until`; its
      runs go on. When the hub answers again and the lease was not given away, it renews it and goes on.
    - `hub.fallback` goes: no runner discovers or steps a task the hub did not lease to it.
    - The hub's `leases.json`, `admission.grant_if_clear`, `lease_lifecycle` and the lease part of `/api/hub/poll` (its
      `start` commands and `leases`) go; `/api/hub/poll` keeps the settings, the writers, the replicas, the commands
      that are no start and the readings.
    - These tasks come after every repository of the owner's machine is pulled, and before the daemon's loop goes
     (`@task-core-alone`): the fleet runs inside that loop today (`daemon.py:1857`, `fleet/runner.py`), so a repository
     a runner is on for is pulled, and its runner takes leases from the hub's store, before the loop is deleted.
   - Each grant of the hub's store raises the fence at the repository's writer, as `admission.on_grant` does today
     (`hub.fence_writer`, `hub.py:153,603-614`), so a write of the old holder is refused even before the new one
     wrote.
11. **The code is two contexts** (ADR 0002): `vataga/dispatch` (core: the events, the ready tasks, the leases, the
    executors, the ends of runs) and `vataga/intake` (supporting: ADR 0016). `run.step`, the journals, the ledger, the
    processes and the fleet's HTTP protocol are legacy code the `adapters` of `vataga/dispatch` call. The name
    `vataga/core` is not used: the old core of that name was deleted on 11 December (`6da73f60`).
12. **No screen changes.** Why a task waits is the `hold` it already has in `GET /api/tasks` and `GET /api/queue`
    (`docs/fleet.md`), with new texts (Contract). No story is added.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repositories.<r>.core` | `"pull"` or absent | absent | the core serves the repository; absent, the daemon does |
| `lease.ttl` | int ≥ 10 | `120` | seconds a lease lasts without a renewal; renewed every third of it. Replaces `hub.lease_ttl` (read as this key while it is set) |
| `core.step_timeout` | int ≥ 60 | `1800` | seconds after which a step in flight is hung (decision 6) |
| `core.spare_threads` | int ≥ 1 | `4` | threads of the core's pool beyond `queue.parallel`, for passes, timed jobs and hung steps |
| `core.watch_interval` | int ≥ 1 | `1` | seconds between looks at `<state>/core/ended/` where inotify is not there, at the leaders, the settings and the checkout's `HEAD` |
| `core.run_check_interval` | int ≥ 5 | `30` | seconds between looks at the leaders of the runs of the held tasks |
| `core.events_keep` | int ≥ 100 | `10000` | the events kept in the store; the oldest go first |
| `hub.on_lost`, `hub.fallback` | — | removed | a settings file that sets them is refused with `<key> is gone: a lease that expires returns its task (docs/adr/0015-work-is-pulled-under-a-lease.md)` |

### Store (`vataga/dispatch/adapters/store.py`, `<state>/core/core.db`, WAL)

```sql
CREATE TABLE ready   (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, reason TEXT NOT NULL, since REAL NOT NULL,
                      due REAL NOT NULL);
CREATE TABLE leases  (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, machine TEXT NOT NULL, epoch INTEGER NOT NULL,
                      term_number INTEGER NOT NULL, term_name TEXT NOT NULL, seq INTEGER NOT NULL,
                      since REAL NOT NULL, until REAL NOT NULL);
CREATE TABLE epochs  (machine TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
CREATE TABLE hung    (reference TEXT PRIMARY KEY, node TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE refs    (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, workflow TEXT NOT NULL, ended INTEGER NOT NULL);
                                                    -- every reference of a pulled repository with a journal or found by a pass
CREATE TABLE events  (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, reference TEXT, repository TEXT,
                      body TEXT);                   -- JSON; the last `core.events_keep` rows are kept
CREATE TABLE meta    (key TEXT PRIMARY KEY, value TEXT NOT NULL);   -- `grants_after` (decision 4)
```

`<state>/core/epoch` holds the last epoch the machine's core took (a number, written before the core serves).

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
    generation: tuple[int, str, int]      # NO_GENERATION off a hub; else (term number, term name, seq)
    since: float
    until: float

@dataclass(frozen=True)
class Ready:
    reference: str
    repository: str
    reason: str
    since: float
    due: float

class Taken(NamedTuple):
    lease: Lease

class Busy(NamedTuple):
    holder: Executor                       # another machine holds a live lease

class Lost(NamedTuple):
    reference: str
    holder: Executor | None                # a renewal of a lease given away (or dropped)

EVENT_KINDS = ("hook", "changed", "read", "answered", "chat", "stop", "run ended", "step ended", "retry", "lease lost",
               "settings")

def take(held: Lease | None, executor: Executor, now: float, ttl: int, generation: tuple[int, str, int]) -> Taken | Busy: ...
    # a live lease of another machine is Busy; one of the same machine's earlier epoch, or an expired one, is taken
def renew(held: Lease | None, executor: Executor, generation: tuple[int, str, int], now: float, ttl: int,
          newest: tuple[int, str, int]) -> Taken | Lost: ...
    # the holder with that generation renews; absent and `generation` == `newest` known for the task: put back
def order(ready: list[Ready], class_of: Callable[[str], int], sort_key: Callable[[str], tuple]) -> list[Ready]: ...
```

### Use cases (`vataga/dispatch/application`)

```python
def record_event(store, kind: str, repository: str, reference: str | None, body: dict, now: float) -> None: ...
def take_ready(store, executor: Executor, free: dict[str, int], now: float) -> list[Lease]: ...
def renew_leases(store, executor: Executor, held: list[tuple[str, tuple[int, str, int]]], newest: Callable[[str], tuple[int, str, int]],
                 now: float) -> list[Lost]: ...
    # held: the references and generations the executor holds; newest: the fence the writer's ledger keeps for a reference
    # (`writes/ledger.py:222-225`), the only record of a task's generation outside the store
def settle(store, lease: Lease, outcome: Outcome, now: float) -> None: ...      # decisions 5 and 6
def hang(store, lease: Lease, node: str, now: float) -> None: ...                # decision 6: the slot freed, the notice
def restore(store, journals: Iterable[tuple[str, list[dict]]], hub: bool, now: float) -> int: ...   # decision 4
def rows(store, repository: str, now: float) -> list[Row]: ...                   # what the API shows

@dataclass(frozen=True)
class Row:
    reference: str
    hold: str              # "" when none; the texts below
    ready_since: float | None
    lease: Lease | None
```

### Outcome (`vataga/engine/run.py`)

`Outcome` gains `retry_at: float | None = None`: a wait that is due at that time (a busy source, ADR 0016). `retry`
keeps its meaning for the daemon.

### Process (`vataga/dispatch/adapters/serve.py`, `vataga/cli.py`, `vataga/engine/daemon.py`, `vataga/engine/api.py`)

- `vataga engine core [--config <machine file>]`: takes `<state>/core/lock` (exit 3 when held), raises its epoch, runs
  the journal migrations of the pulled repositories, restores the store when it is gone, then serves. Exits 75 when
  the runtime checkout's `HEAD` moved and its steps in flight ended (or `daemon.update_wait` passed).
- `vataga engine install` writes the unit `vataga-core.service` beside `vataga-engine.service`: `KillMode=process`,
  `Restart=on-failure`, `RestartForceExitStatus=75`, `OOMPolicy=continue`, `TimeoutStopSec` = `daemon.stop_wait` + 30.
- `Daemon.looped()`: the served repositories that are not pulled; every phase of `tick` iterates it. `served()` and
  `engines()` keep every handed repository for the API.
- `daemon.wake(state, reference)`: for a pulled repository, `record_event("answered", …)` instead of the wake file.
- `Daemon.ask_chat(ref)`: for a pulled repository, `record_event("chat", …)`.
- The routes that stop or release a task write their journal entry as today and, for a pulled repository,
  `record_event("stop", …)`.
- `vataga/engine/stopping.py`: `stop_round(engine, reference, ref, log)`, `finish_stops(engine, references, log)`,
  `release_rounds(engine, references, log)`, moved from `Daemon` (`daemon.py:1402-1473`) and called by both.
- The API's task and queue rows of a pulled repository: `dispatch.application.rows` and `intake.application.facts_of`.

### Run end (`vataga/engine/processes.py`, `vataga/agents/cli.py`, `vataga/engine/orphans.py`)

- `processes.wrapper` appends, after it moved `exit` into place, and `vataga/agents/cli.py` does the same after it wrote
  the agent's `exit`:
  `mkdir -p "$VATAGA_ENDED" && : > "$VATAGA_ENDED/$HANDLE.tmp" && mv "$VATAGA_ENDED/$HANDLE.tmp" "$VATAGA_ENDED/$HANDLE"`,
  with `VATAGA_ENDED=<state>/core/ended` and `HANDLE` in the run's environment. A run of an older format writes none;
  the run check covers it.
- `LEADERS: dict[str, subprocess.Popen]`: the leaders this process started, by handle.
- `reap_leaders() -> list[str]`: polls each leader of `LEADERS`, drops and returns the handles of those that exited.
- `<run folder>/core`: an empty file the core writes into the state folder of each run of a task it holds;
  `orphans.candidates` skips a folder that holds it.

### Hub (`vataga/engine/fleet/routes.py`)

```
POST /api/hub/take   {"executor": {"machine": "beta", "epoch": 8}, "slots": {"<repository>": n}, "capabilities": {...}}
                     -> {"leases": [{"reference", "generation": [n, "name", seq], "until"}]}
POST /api/hub/renew  {"executor": {...}, "leases": [{"reference", "generation": [n, "name", seq]}]}
                     -> {"renewed": [{"reference", "until"}], "lost": ["<reference>"]}
POST /api/hub/done   {"executor": {...}, "reference": "<ref>", "generation": [n, "name", seq], "outcome": {...}}
                     -> {"ok": true}
```

Each with the `Machine <token>` header, as every hub route but join (`api.py:1273-1284`). A `take` from an epoch higher
than the store's for that machine gives the machine its leases of earlier epochs back at once.

### Why a task waits (`Row.hold`; `hold` in `GET /api/tasks`, `GET /api/queue`)

- `leased to <machine> until <HH:MM>`
- `ready since <HH:MM>: no free slot`
- `step <node> hung since <HH:MM>`
- `waits for facts: <source>` and `source <name> busy until <HH:MM>` (ADR 0016)

### Notice (journal 0)

```json
{"ask": "step hung", "reference": "<ref>", "node": "<node>", "reason": "step <node> of <ref> hung for <m> min", "options": ["seen"], "source": "core"}
{"step": "step hung", "result": "ended", "reference": "<ref>", "source": "core"}
```

### Journal

No new entry of a task. A run a machine stopped after it lost the lease writes nothing in the task's journal (the new
holder's step records the run lost by its handle, ADR 0004 decision 4).

## Consequences

- A slow or dead source holds only the tasks that wait on it; no restart stops a run.
- The core and the daemon run side by side while repositories move; the daemon is the front door, the core does the
  work of the pulled ones.
- `orphans.py`, the heartbeat, `stop_orphans`, `watch_agents`, `harvest`, `dispatch` and the poll go with the daemon's
  loop when the last repository is pulled.
- A machine that loses a lease loses the work it had not pushed.
- A runner without the hub does no new work; `hub.fallback = "all"` users lose that mode.
- A hung step keeps its task's lease until its thread ends; the owner is told.
