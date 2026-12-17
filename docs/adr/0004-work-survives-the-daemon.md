# 4. Work survives the daemon

Status: accepted when the owner merges the pull request that adds this file.

## Context

Runs are already apart from the daemon:
- agents and checks start in their own session (`start_new_session=True`, `vataga/engine/processes.py`) with a state folder per
  handle;
- the unit stops only the daemon (`KillMode=process`, `vataga/engine/daemon.py` `unit_text`);
- a new daemon finds a run again by its handle.

Four rules work against that:

1. **An update waits for runs.** `steps_ended` holds while `runs_alive()` finds a running agent or command
   (`vataga/engine/daemon.py:707-710`, `:654-680`). While it waits, no repository starts a step (`moved_to`, `daemon.py:1540`).
   From 10 to 17 December there were 89 updates. The median wait was 31 s, but three waits took 118, 21 and 11 minutes: 3.3 hours
   with every repository held. The owner stopped #885 and #883 on 14 December to let an update in.
2. **A start waits for the tracker.** The first poll runs inside the tick, before any dispatch. On 16 December it took 467 s
   with no step at all. After that, tasks waiting for the owner held slots of about 70 s each.
3. **A gone daemon is measured by ticks, and its runs end as the owner's stop.**
   - `orphaned` comes from the age of a heartbeat written once per tick end (`daemon.py:392`, `orphans.expired`), so a stuck
     tick looks like a death.
   - The engine then writes a `stopping` entry and a `stop` (`inbox.stop_orphaned`, `vataga/engine/inbox.py:844-856`), and
     replay reads every `stop` as the owner's (`vataga/engine/replay.py:97-98`).
   - On 14 December #889 ended "stopped by the owner" and waited 5 hours for a restart by hand.
4. **A lost run leaves its work in the worktree.**
   - A run that ended with no exit code is a `failed` result ("agent was killed or lost", `processes.py:609`).
   - Its files stay uncommitted; `merge base` then raises over them (`vataga/engine/adapters/git.py:243-256`), and three raises
     end in "gave up" (`daemon.py:1730-1755`).
   - Nothing keeps the work.

The unit also has no `TimeoutStopSec` and no `OOMPolicy`. A stopping daemon that waits for its steps is killed after 90 s, and an
OOM kill of any process of the unit stops the daemon.

## Decision

1. **An update waits only for the steps in flight**, at most `daemon.update_wait` seconds, then exits with 75. It never waits
   for a run.
   - The timeout of a command run is enforced by the watch pass of every daemon, not only while an update is due.
   - A run is taken over by the daemon that starts next.
2. **The state of a run is readable by the next release.**
   - `agent.json` and `run.json` carry `format`. A release reads every format up to its own and leaves a newer one alone, naming
     it in the log.
   - A contract test keeps a run folder written by the previous release and reads it.
3. **After a start, the daemon steps before it reads.** The first pass steps the begun tasks from the stored facts and their
   journals, before any read of a tracker or a code host. The order of every pass is:
   1. tasks with work: a run finished, or a started step has its result to record;
   2. other begun tasks;
   3. tasks that wait for the owner;
   4. tasks not begun, by `queue.take`.

   This builds on #1048 and #1053, which reach `master` first (#1054). How the daemon learns what it missed while it was down is
   the design "events instead of polling".
4. **A run whose process is gone and left no exit code is lost, not failed.**
   - Its daemon died, or the process was killed while the daemon lived (an OOM kill).
   - The journal records `lost` with why (`daemon gone`, `process gone`), and replay runs the step again, as after `aborted`.
   - `daemon.lost_limit` lost runs of one step in a row ask the owner `<step>: gave up`. Lost runs do not count toward
     `daemon.failures`.
   - Only the owner's action ends a task as stopped by the owner.
   - The pair an older daemon wrote (`stopping` and `stop` with `source: engine`, `reason: daemon gone`) is read as `lost`.
     Journals are never rewritten.
5. **A daemon is gone when nobody holds its lock**, not when its ticks stopped.
   - The watcher writes `<state>/daemon/gone_since` the first time it finds the lock free, and a daemon that takes the lock
     removes it.
   - `daemon.orphan_grace` is counted from `gone_since`. After the grace the runs are stopped and recorded as `lost`.
   - The watcher goes on until a daemon holds the lock again.
6. **The work of a lost run is kept** as a commit on the task's branch: `wip: work of a lost run (<step>, <handle>)`. The
   journal names it, and the next run of the step is told of it. A worktree with changes no run made makes `merge base` abort
   ("the worktree has changes") instead of raising, and that does not count as a failure.
7. **A stop of the daemon ends in time.**
   - The daemon waits for the steps in flight at most `daemon.stop_wait` seconds, then exits; its runs go on.
   - The unit gets `TimeoutStopSec` = `daemon.stop_wait` + 30 and `OOMPolicy=continue`, and keeps `KillMode=process`.
   - The unit on the engine's machine is written again by `vataga engine install` after this lands, with the owner's yes.
8. All of this changes legacy code (`daemon.py`, `replay.py`, `processes.py`, `orphans.py`, `inbox.py`, the git adapter). No new
   context: the run and the daemon are the engine's own.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml` `[daemon]`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `daemon.update_wait` | int ≥ 0 | `120` | seconds an update waits for the steps in flight; then the daemon exits with 75 anyway |
| `daemon.stop_wait` | int ≥ 0 | `60` | seconds a stopping daemon waits for the steps in flight; the unit's `TimeoutStopSec` is this + 30 |
| `daemon.lost_limit` | int ≥ 1 | `5` | lost runs of one step in a row before the owner is asked `<step>: gave up` |
| `daemon.orphan_grace` (existing) | int ≥ 0 | `600` | seconds since nobody held the lock (`gone_since`) after which the runs are stopped and recorded as lost |

### Agent port (`vataga/engine/agent.py`) and the command runner

```python
RUNNING, FINISHED, UNKNOWN, LOST = "running", "finished", "unknown", "lost"
def poll(self, handle: str) -> str: ...     # LOST: the leader is gone and neither `exit` nor the result file exists
```

`result(handle)` is asked only for `FINISHED`. `agent.json` and `run.json` gain `"format": 1`.

### Git port (`vataga/engine/ports.py` `Git`)

```python
def keep_work(self, folder: str, message: str) -> str | None: ...   # commits every change (tracked and untracked, not ignored); the commit, None when clean
```

`merge_base` returns `"dirty"` instead of raising when the worktree has changes before the merge. The step records it as
`aborted`, with the reason "the worktree has changes".

### Journal

```json
{"lost": "<node>", "handle": "<h>", "runs": "agent" | "command", "reason": "daemon gone" | "process gone", "source": "engine", "token": "<fork/edge>"?, "at": "<iso>"}
{"kept": "<node>", "handle": "<h>", "commit": "<sha>", "paths": <int>, "source": "engine", "at": "<iso>"}
```

- Replay reads `lost` as `aborted` of its node: the node runs again, and its visits do not change. `kept` is like a note.
- `report` and `outcomes` count `lost` beside `aborted`.
- Legacy read: `{"stopping": [...], "source": "engine", "reason": "daemon gone"}` followed by `{"action": "stop", "source":
  "engine", "reason": "daemon gone"}` is read as a `lost` of each node it names.

### Files

`<state>/daemon/gone_since`: a float, written by the watcher, removed by the daemon that takes the lock. The heartbeat `alive`
stays for `engine status` and is no longer a criterion.

### Unit (`daemon.unit_text`)

```
Restart=on-failure
RestartForceExitStatus=75
RestartSec=10
KillMode=process
TimeoutStopSec=<daemon.stop_wait + 30>
OOMPolicy=continue
```

### Dispatch order (`Daemon.sort_key`)

`(class, …the order of today)`. The classes:
- 0: a begun task with a finished run or a step to finish;
- 1: another begun task;
- 2: a begun task with an open ask of the owner;
- 3: a task not begun.

## Consequences

- An update costs seconds; no repository is held longer than one step.
- A bad release can strand runs it cannot read. The contract test is the guard, and a newer format is left alone, not
  misread.
- A step cut off by `update_wait` or `stop_wait` is recovered from its `started` entry. The task of decision 1 lists the step
  kinds that are not safe to run again and says how each recovers.
- A `wip:` commit can reach the target's history (`merge_method = "merge"`).
- The unit already on a machine does not change by itself: `vataga engine install` writes it.
