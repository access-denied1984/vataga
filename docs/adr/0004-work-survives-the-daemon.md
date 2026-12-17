# 4. Work survives the daemon

Status: accepted when the owner merges the pull request that adds this file.

## Context

Runs are already apart from the daemon:
- agents and checks start in their own session (`start_new_session=True`, `vataga/engine/processes.py:449,497`), with a state
  folder per handle;
- the unit stops only the daemon (`KillMode=process`, `vataga/engine/daemon.py` `unit_text`);
- a new daemon finds a run again by its handle and records its result (`run.role_recover`, `vataga/engine/run.py:2028-2078`);
- a chat turn records its handle in its message before it starts, and a new daemon reads its reply instead of sending it again
  (`chat.flush`, `vataga/engine/chat.py:241-272`).

Four rules work against that:

1. **An update waits for runs.** `steps_ended` holds while `runs_alive()` finds a running agent or command, or a chat turn
   runs (`vataga/engine/daemon.py:654-680`, `:707-710`); `chat.hold_sends` waits for every turn in flight, which holds the send
   gate for the whole turn (`chat.py:255`). While it waits, no repository starts a new step (`moved_to`, `daemon.py:1540`);
   begun work still finishes (`to_finish`, `engine.hold`).
   - From 10 to 17 December there were 89 updates, holding the repositories 3.3 hours in all.
   - The median wait was 31 s; three waits took 118, 21 and 11 minutes (2.5 hours together).
   - The owner stopped #885 and #883 on 14 December to let an update in.
   - A command's timeout is enforced only while an update is due: `kill_overdue` has one caller, `runs_alive` (`daemon.py:675`).
2. **A start waits for the tracker.** The first poll runs inside the tick, before any dispatch (`daemon.py:1775-1777`). Only the
   poll adds tasks to `known` (`discover`, `daemon.py:883-917`), so nothing can be stepped before it. On 16 December it took
   467 s with no step at all.
3. **A gone daemon's runs end as the owner's stop.**
   - At its start, a daemon judges the one before it by the age of its heartbeat, written once per tick end
     (`daemon.py:392`, `orphans.expired`), so a stuck tick looks like a death. The watcher already asks for a free lock
     (`orphans.watch_once`), but it ends after one stop and only `run_daemon` spawns it.
   - The engine then writes a `stopping` entry (`inbox.stop_orphaned`, `vataga/engine/inbox.py:844-856`) and a `stop`
     (`daemon.py:1418-1421`), both with `source: engine` and `reason: daemon gone`. Replay reads every `stop` as the owner's
     (`vataga/engine/replay.py:97-98`).
   - On 14 December #889 ended "stopped by the owner" and waited 5 hours for a restart by hand. It is the only such journal on
     the engine's machine, and its round has ended.
4. **A lost run is a failure and leaves its work in the worktree.**
   - An agent whose wrapper wrote no exit code is `failed` ("agent was killed or lost", `processes.py:609`). One killed by a
     signal has exit 137 or 143 and is `failed` too ("agent exited with code 137").
   - A check or a setup that lost its process is `failed` too (`command_recover`, `run.py:1079-1098`; `setup_recover`,
     `run.py:2099-2129`). A lost command node is already run again, with no entry (`command_node.recover`,
     `vataga/engine/command_node.py:128-155`).
   - Its files stay uncommitted. `merge base` raises when git refuses to merge over them (`vataga/engine/adapters/git.py:243-256`),
     and three raises end in "gave up" (`Daemon.fail`, `daemon.py:1744-1756`).

The unit has no `OOMPolicy`, so an OOM kill of any process of the unit stops the daemon. A stopping daemon waits for its step
threads (`pool.shutdown(wait=True)`, `daemon.py:1988`), and systemd kills it after 90 s, its default.

## Decision

1. **An update waits only for the steps in flight**, at most `daemon.update_wait` seconds, then exits with 75. It never waits for
   a run.
   - A chat turn is a run. `chat.flush` holds the send gate only while it records the turn's handle and starts its agent, not
     while the turn runs, so `hold_sends` waits for seconds at most. `steps_ended` no longer waits for a chat flush. A turn in
     flight goes on, and the next daemon reads its reply, as `flush` already does for a `sending` message with a handle.
   - The timeout of a command run (`daemon.setup_timeout`, a command node's `timeout`, a stand's) is enforced by the watch pass
     of every daemon: `kill_overdue` moves out of `runs_alive`.
   - Exiting with a step in flight cuts it off between its write and its result. A step that has a recover already reads what
     it wrote and does not write again (`push` `run.py:793-795`, `merge locally` `run.py:947`, `open PR` `run.py:1346`,
     `merge` `run.py:1360`; `tests/engine/test_local_merge.py:446,461`). The steps that write and have no recover get one:
     `set status`, `close task`, `split task` and `branch` read what is already done and record it instead of writing again.
2. **The state of a run is readable by the next release.**
   - `agent.json` of an agent and `run.json` of a command run carry `format`; a folder with none is format 0. The `run.json`
     of an adapter run is the adapter's own spec (`agents/protocol.py`) and gets no `format`.
   - One reader, `processes.read_launch(home) -> dict`, serves every caller (`processes.py`, `command_check.py:95,106,114`,
     `adapter_agent.py:113`, `agents.py:108`, `orphans.candidates`, `writes/legacy.py:24`).
   - A release reads every format up to its own. For a newer one `read_launch` raises `NewerFormat`. The recovers of a step
     answer it with a wait, so nothing else is started in the task's worktree; one inbox notice names the run. Every other
     caller leaves such a run alone.
   - A contract test keeps a run folder written by today's code (format 0) and reads it.
3. **After a start, the daemon records first and reads the queue after.**
   - Before the first poll the daemon knows the tasks whose journal has a started step with no result (`run.unfinished`), from
     the journals and the facts stored before the restart (`Daemon.add`, `daemon.py:540-550`). Nothing is read from the
     tracker for them.
   - The first pass runs on those, in hold mode (`engine.hold`): it records the results of runs that finished while the
     daemon was down, and starts nothing new. A step still reads the facts of its own task; only the poll of the queues waits.
   - New runs start only after the poll, so stale facts start nothing.
   - The order of every pass is:
     1. tasks with work: a run finished, or a started step has its result to record;
     2. other begun tasks;
     3. tasks that wait for the owner;
     4. tasks not begun, by `queue.take`.
   - This builds on #1048 and #1053, which reach `master` first (#1054). How the daemon learns what it missed is the design
     "events instead of polling".
4. **A lost run is run again, and it is not a failure.**
   - An agent is lost when its wrapper wrote no exit code, or its exit code says a signal killed it (137, 143) and it left no
     result file (the file is removed at its start, `processes.py:431`).
   - A command run is lost when it has no exit code and no `timeout` mark. A command that exits 137 by itself has failed, and
     one killed for its timeout keeps today's result (`failed` for setup and checks, `timeout` for a command node).
   - The step's recover first stops what is left of the run (`processes.stop_run` by its token): with `gone` it records the
     loss, keeps the work (decision 6), and the daemon runs the step again at once. With `signalled` it waits and stops the
     rest with `force` at the next pass. With `unknown` (the owner of a process cannot be told) it refuses the step, which
     counts as a failure, so the third one asks the owner `<step>: gave up`.
   - The loss is an `aborted` entry with `lost` and a reason:
     - `daemon gone`: the watcher stopped the run;
     - `process gone`: any other loss.

     Every reader of `aborted` already handles it.
   - `Daemon.fail` (`daemon.py:1744-1756`) reads the loss: `failures` does not count a lost entry, and `daemon.lost_limit` lost
     entries of one step in a row ask the owner `<step>: gave up`. Any other result of the step, or an answer of the owner,
     ends the row.
   - Only the owner's action ends a task as stopped by the owner. The engine writes no `stop` and no `stopping` for a gone
     daemon any more: `stop_orphans` (`daemon.py:1299`), `inbox.stop_orphaned` (`inbox.py:844`) and `Daemon.orphaned`
     (`daemon.py:392`) go. A stop an older engine wrote stays as it is: it is read as today, and the owner restarts the task
     from its page.
   - A lost command node is run again as today, with no entry and no count.
5. **A daemon is gone when nobody holds its lock**, not when its ticks stopped.
   - A watcher runs beside every daemon and goes on until a daemon holds the lock again.
   - The watcher writes `<state>/daemon/gone_since` the first time it finds the lock free; a daemon that takes the lock removes
     it.
   - `daemon.orphan_grace` is counted from `gone_since`. After the grace the watcher stops the runs and marks each one
     `stopped_by = "watcher"` in its state folder, so the next daemon records it as lost, `daemon gone`.
   - The heartbeat file is no longer written: nothing reads it.
6. **The work of a lost run of a role that writes code is kept** as a commit on the task's branch.
   - The commit message is the setting `kept_message`. `.vataga/` stays out (`keep_result_out_of_git` runs first), and the
     commit uses the engine's identity (as `merge_base` does).
   - The journal names the commit, and the next run of the step is told of it in its history.
   - Nothing is kept for a role that writes no code, for a command run, or for a worktree that is not on the task's branch (an
     epic target, a detached PR checkout).
   - A commit that fails is journalled with why, and the step runs again on the worktree as it is.
7. **A stop of the daemon ends in time.**
   - The daemon waits for the steps in flight at most `daemon.stop_wait` seconds, then leaves without waiting for its threads;
     its runs go on.
   - The update and the stop leave through one `Daemon.leave(code)`: it stops the adapters (`bridge.stop_all`), flushes the
     log, then `os._exit(code)`. A test replaces it.
   - `unit_text` takes the loaded settings and writes `TimeoutStopSec` = `daemon.stop_wait` + 30, and `OOMPolicy=continue`; it
     keeps `KillMode=process`.
   - The unit on the engine's machine is written again by `vataga engine install` after this lands, with the owner's yes.
8. All of this changes legacy code (`daemon.py`, `replay.py`, `processes.py`, `orphans.py`, `inbox.py`, `run.py`, `chat.py`,
   the git adapter). There is no new context: the run and the daemon are the engine's own. Taking a run over whose process
   environment cannot be read ("ownership unknown" in #1064) is left out; decision 4 only bounds it.
9. No screen changes. The notice of a newer run is a notice of the inbox, a state the inbox already has; the report's count of
   aborted steps now includes lost runs. No story is added.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `daemon.update_wait` | int ≥ 0 | `120` | seconds an update waits for the steps in flight; then the daemon exits with 75 anyway |
| `daemon.stop_wait` | int ≥ 0 | `60` | seconds a stopping daemon waits for the steps in flight; the unit's `TimeoutStopSec` is this + 30, written at install |
| `daemon.lost_limit` | int ≥ 1 | `5` | lost entries of one step in a row before the owner is asked `<step>: gave up` |
| `daemon.orphan_grace` (existing) | int ≥ 0 | `600` | seconds since nobody held the lock (`gone_since`) after which the watcher stops the runs |
| `repository_defaults.kept_message`, `repositories.<r>.kept_message` | str, placeholders `{step}`, `{handle}` | `"wip: work of a lost run ({step}, {handle})"` | the message of the commit that keeps a lost run's work |

### Runs (`vataga/engine/processes.py`, `vataga/engine/adapters/command_check.py`, `vataga/engine/adapters/adapter_agent.py`)

```python
FORMAT = 1

class NewerFormat(Exception):
    handle: str
    format: int                       # the format the folder holds, above FORMAT

def read_launch(home: Path) -> dict: ...   # agent.json / run.json with "format" (0 when absent); NewerFormat above FORMAT
```

- `poll(handle)` keeps its answers (`running`, `finished`, `unknown`).
- An agent's `result(handle)` (`processes.py` and `adapter_agent.py`) of a lost run gives
  `{"verdict": "lost", "data": {"reason": "process gone" | "daemon gone", "exit": int | None}}` instead of `failed`.
  `daemon gone` comes when the state folder holds `stopped_by` = `watcher`. Callers that compare with `failed` (`probe.py:50`,
  `chat.py:221`) treat `lost` as a failure.
- The command runner's `result(handle)` gains `"lost": "process gone" | "daemon gone"` when it has no exit code and no `timeout`.
- The recovers that turn a loss into an `aborted` entry: `role_recover`, `command_recover`, `setup_recover`. They catch
  `NewerFormat` and return `Pending("a newer release started the run <handle>")`. `command_node.recover` and the stand
  recovers keep today's rule and wait on `NewerFormat` too.

```python
@dataclass(frozen=True)
class Aborted:                        # run.py
    reason: str
    lost: str | None = None           # "process gone" | "daemon gone": a lost run, not a refusal
    handle: str | None = None
```

### Notices (`vataga/engine/run.py`, journal 0)

`run.newer_run(ctx, handle)` appends `{"asked": "a newer release started a run", "options": {}, "reason": "<repository>#<task>
<step> <handle>", "source": "engine"}` unless an open ask of that name already names the handle; the recovers call it with
their `Pending`.

### Git port (`vataga/engine/ports.py` `Git`)

```python
def keep_work(self, folder: str, branch: str, message: str) -> str | None: ...
    # commits every change of the worktree but ignored files and `.vataga/`, with the engine's identity, when HEAD is `branch`;
    # the commit, None when nothing changed or HEAD is not `branch`; raises KeepFailed(why) when the commit fails
```

### Journal

```json
{"aborted": "<node>", "lost": "process gone" | "daemon gone", "reason": "<text>", "handle": "<h>", "source": "engine", "token": "<t>"}
{"kept": "<node>", "handle": "<h>", "commit": "<sha>", "paths": 3, "source": "engine", "token": "<t>"}
{"kept": "<node>", "handle": "<h>", "failed": "<why>", "source": "engine", "token": "<t>"}
```

`token` is there only for a branch's step, as in every entry `settle` writes (`run.py:2443`). `failures()`
(`daemon.py:157-170`) skips an `aborted` entry with `lost`. `lost_in_a_row(entries, step) -> int` counts them and stops, as
`failures` does, at an entry of the owner. Replay, `outcomes`, `rounds`, `model_use` and `report` read the entry as any
`aborted`. `run.history` prints a `kept` entry as `- <node>: the work of a lost run was kept as <commit>`.

### Files

- `<state>/daemon/gone_since`: a float, written by the watcher and removed by the daemon that takes the lock.
- `<state>/agents/<handle>/stopped_by` and `<state>/checks/<handle>/stopped_by`: `watcher`.
- `<state>/daemon/alive` is no longer written.

### Unit (`daemon.unit_text(machine_file, loaded, python=None, path=None, clone=None)`)

```
Restart=on-failure
RestartForceExitStatus=75
RestartSec=10
KillMode=process
TimeoutStopSec=<daemon.stop_wait + 30>
OOMPolicy=continue
```

### Daemon (`vataga/engine/daemon.py`)

```python
def add_unfinished(self) -> None: ...    # every served journal with a started step and no result (`run.unfinished`): `add(ref, "unfinished")`
def leave(self, code: int) -> NoReturn: ...   # bridge.stop_all(), the log flushed, os._exit(code)
```

- `sort_key` is `(class, …the order of today)`, with the classes:
  - 0: a begun task with a finished run or a step to finish;
  - 1: another begun task;
  - 2: a begun task with an open ask of the owner;
  - 3: a task not begun.
- `tick` at a start: `add_unfinished`, dispatch in hold mode, then `poll`, then dispatch.
- `Daemon.fail` after a lost run: the owner is asked `<step>: gave up` at `lost_in_a_row >= daemon.lost_limit`, else the task is
  woken at once (not at the next poll).

### Watcher (`vataga/engine/orphans.py`)

```python
def watch(machine_file, state=None, interval=10, clock=time.time, sleep=time.sleep, stop: threading.Event | None = None): ...
    # watch_once until `stop` is set; it goes on after it stopped the runs of a gone daemon
```

## Consequences

- An update costs seconds; no repository is held longer than one step.
- A bad release can strand runs it cannot read; the task then waits with a notice instead of starting a second agent.
- A `wip:` commit reaches the target's history with `merge_method = "merge"` and with `merge locally`.
- A run killed by a signal with no result is run again instead of failing. A role that crashes with 137 every time ends at
  `daemon.lost_limit`.
- The unit already on a machine does not change by itself: `vataga engine install` writes it.
