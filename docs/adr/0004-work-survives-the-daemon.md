# 4. Work survives the daemon

Status: accepted when the owner merges the pull request that adds this file.

## Context

Runs are already apart from the daemon:
- agents and checks start in their own session (`start_new_session=True`, `vataga/engine/processes.py:449,497`), with a state
  folder per handle;
- the unit stops only the daemon (`KillMode=process`, `vataga/engine/daemon.py` `unit_text`);
- a new daemon finds a run again by its handle and records its result (`run.role_recover`, `vataga/engine/run.py:2024-2045`).

Four rules work against that:

1. **An update waits for runs.** `steps_ended` holds while `runs_alive()` finds a running agent or command
   (`vataga/engine/daemon.py:707-710`, `:654-680`). While it waits, no repository starts a new step (`moved_to`,
   `daemon.py:1540`); begun work still finishes (`to_finish`, `engine.hold`).
   - From 10 to 17 December there were 89 updates, holding the repositories 3.3 hours in all.
   - The median wait was 31 s; three waits took 118, 21 and 11 minutes (2.5 hours together).
   - The owner stopped #885 and #883 on 14 December to let an update in.
   - A command's timeout is enforced only while an update is due: `kill_overdue` has one caller, `runs_alive` (`daemon.py:675`).
2. **A start waits for the tracker.** The first poll runs inside the tick, before any dispatch (`daemon.py:1773-1777`). On
   16 December it took 467 s with no step at all.
3. **A gone daemon's runs end as the owner's stop.**
   - At its start, a daemon judges the one before it by the age of its heartbeat, written once per tick end
     (`daemon.py:392`, `orphans.expired`), so a stuck tick looks like a death. The watcher already asks for a free lock
     (`orphans.watch_once`), but it ends after one stop and only `run_daemon` spawns it.
   - The engine then writes a `stopping` entry (`inbox.stop_orphaned`, `vataga/engine/inbox.py:844-856`) and a `stop`
     (`daemon.py:1418-1421`), both with `source: engine` and `reason: daemon gone`. Replay reads every `stop` as the owner's
     (`vataga/engine/replay.py:97-98`).
   - On 14 December #889 ended "stopped by the owner" and waited 5 hours for a restart by hand.
4. **A lost run is a failure and leaves its work in the worktree.**
   - An agent whose wrapper wrote no exit code is `failed` ("agent was killed or lost", `processes.py:609`). One killed by a
     signal has exit 137 or 143 and is `failed` too ("agent exited with code 137").
   - A lost check or setup is `failed` too (`command_recover`, `run.py:1079`; `setup_recover`, `run.py:2099`). A lost command
     node is already run again (`command_node.recover`, `vataga/engine/command_node.py:128-155`).
   - Its files stay uncommitted. `merge base` raises when git refuses to merge over them (`vataga/engine/adapters/git.py:243-256`),
     and three raises end in "gave up" (`daemon.py:1730-1755`).

The unit has no `OOMPolicy`, so an OOM kill of any process of the unit stops the daemon. A stopping daemon waits for its step
threads (`pool.shutdown(wait=True)`, `daemon.py:1986`), and systemd kills it after 90 s, its default.

## Decision

1. **An update waits only for the steps in flight**, at most `daemon.update_wait` seconds, then exits with 75. It never waits for
   a run.
   - The timeout of a command run is enforced by the watch pass of every daemon (`kill_overdue` moves out of `runs_alive`).
   - A chat turn in flight when the daemon exits is answered "the daemon restarted, ask again".
   - A step cut off between its write and its result is recovered from its `started` entry without writing twice. This holds
     for every step that writes outside the journal: `push`, `open PR`, `merge` and `merge locally` are the examples. The task
     adds an engine test for each other such step (`set status`, `close task`, `split task`, `branch`).
2. **The state of a run is readable by the next release.**
   - `agent.json` and `run.json` carry `format`; a folder with none is format 0. One reader,
     `processes.read_launch(home) -> dict`, serves every caller (`processes.py`, `command_check.py`, `adapter_agent.py`,
     `agents.py`, `orphans.candidates`, `writes/legacy.py`).
   - A release reads every format up to its own. For a newer one the task waits (`a newer release started this run`), nothing
     else is started in its worktree, and one inbox notice names the run.
   - A contract test keeps a run folder written by today's code (format 0) and reads it.
3. **After a start, the daemon records first and reads the queue after.**
   - The first pass runs before the first poll, in hold mode (`engine.hold`): it records the results of runs that finished
     while the daemon was down, and starts nothing new. A step still reads the facts of its own task; only the poll of the
     queues waits.
   - New runs start only after the poll, so stale facts start nothing.
   - The order of every pass is:
     1. tasks with work: a run finished, or a started step has its result to record;
     2. other begun tasks;
     3. tasks that wait for the owner;
     4. tasks not begun, by `queue.take`.
   - This builds on #1048 and #1053, which reach `master` first (#1054). How the daemon learns what it missed is the design
     "events instead of polling".
4. **A lost run is run again, and it is not a failure.**
   - An agent or a command run is lost when its wrapper wrote no exit code, or the exit code says it was killed by a signal (137,
     143) and it left no result.
   - The step's recover first stops what is left of the run (`processes.stop_run` by its token), then records the loss, then
     keeps the work (decision 6), then runs the step again.
   - The loss is an `aborted` entry with `lost` and a reason:
     - `daemon gone`: the watcher stopped the run;
     - `process gone`: any other loss.

     Every reader of `aborted` already handles it.
   - `daemon.failures` does not count a lost entry. `daemon.lost_limit` lost entries of one step in a row ask the owner
     `<step>: gave up`; any other result of the step ends the row.
   - Only the owner's action ends a task as stopped by the owner.
   - A `stopping`/`stop` pair with `source: engine` and `reason: daemon gone`, in a round that has not ended, is read as a loss
     of each step it names. A round that already ended this way (like #889) stays ended, and the owner restarts it as today.
     Journals are never rewritten.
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
   - The journal names the commit, and the next run of the step is told of it through its history.
   - Nothing is kept for a role that writes no code, for a command run, or for a worktree that is not on the task's branch (an
     epic target, a detached PR checkout).
   - A commit that fails is journalled with why, and the step runs again on the worktree as it is.
7. **A stop of the daemon ends in time.**
   - The daemon waits for the steps in flight at most `daemon.stop_wait` seconds, then leaves without waiting for its threads
     (`pool.shutdown(wait=False, cancel_futures=True)`, then `os._exit`); its runs go on.
   - `unit_text` takes the loaded settings and writes `TimeoutStopSec` = `daemon.stop_wait` + 30, and `OOMPolicy=continue`; it
     keeps `KillMode=process`.
   - The unit on the engine's machine is written again by `vataga engine install` after this lands, with the owner's yes.
8. All of this changes legacy code (`daemon.py`, `replay.py`, `processes.py`, `orphans.py`, `inbox.py`, `run.py`, the git
   adapter). There is no new context: the run and the daemon are the engine's own. The ownership of a process whose environment
   cannot be read ("ownership unknown" in #1064) is left out.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `daemon.update_wait` | int ≥ 0 | `120` | seconds an update waits for the steps in flight; then the daemon exits with 75 anyway |
| `daemon.stop_wait` | int ≥ 0 | `60` | seconds a stopping daemon waits for the steps in flight; the unit's `TimeoutStopSec` is this + 30, written at install |
| `daemon.lost_limit` | int ≥ 1 | `5` | lost entries of one step in a row before the owner is asked `<step>: gave up` |
| `daemon.orphan_grace` (existing) | int ≥ 0 | `600` | seconds since nobody held the lock (`gone_since`) after which the watcher stops the runs |
| `repository_defaults.kept_message`, `repositories.<r>.kept_message` | str, placeholders `{step}`, `{handle}` | `"wip: work of a lost run ({step}, {handle})"` | the message of the commit that keeps a lost run's work |

### Agents and command runs

- `poll(handle)` keeps its answers (`running`, `finished`, `unknown`).
- `result(handle)` of a lost run gives `{"verdict": "lost", "data": {"reason": "process gone" | "daemon gone", "exit": int | null}}`
  instead of `failed`. `daemon gone` comes when the state folder holds `stopped_by = "watcher"`.
- Callers that compare with `failed` (`probe.py`, `chat.py`) treat `lost` as a failure.
- The recovers that turn `lost` into an `aborted` entry: `role_recover`, `command_recover`, `setup_recover`.
  `command_node.recover` already runs a lost command node again. `stand_actions.up_recover` and `down_recover` keep today's
  rule.
- `agent.json` and `run.json` gain `"format": 1`, read by `processes.read_launch(home) -> dict`.

### Git port (`vataga/engine/ports.py` `Git`)

```python
def keep_work(self, folder: str, message: str) -> str | None: ...
    # commits every change of the worktree but ignored files and `.vataga/`, with the engine's identity;
    # the commit, None when nothing changed; raises KeepFailed(why) when the commit fails
```

### Journal

```json
{"aborted": "<node>", "lost": true, "reason": "process gone" | "daemon gone", "handle": "<h>", "source": "engine", "at": "<iso>"}
{"kept": "<node>", "handle": "<h>", "commit": "<sha>", "paths": 3, "source": "engine", "at": "<iso>"}
{"kept": "<node>", "handle": "<h>", "failed": "<why>", "source": "engine", "at": "<iso>"}
```

`failures()` (`daemon.py:159-170`) skips an `aborted` entry with `lost`. `lost_in_a_row(entries, step) -> int` counts them. Replay,
`outcomes`, `rounds`, `model_use` and `report` read the entry as any `aborted`.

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

### Dispatch (`Daemon`)

`sort_key` is `(class, …the order of today)`, with the classes:
- 0: a begun task with a finished run or a step to finish;
- 1: another begun task;
- 2: a begun task with an open ask of the owner;
- 3: a task not begun.

`tick` at a start: dispatch in hold mode, then `poll`, then dispatch.

## Consequences

- An update costs seconds; no repository is held longer than one step.
- A bad release can strand runs it cannot read; the task then waits with a notice instead of starting a second agent.
- A `wip:` commit reaches the target's history with `merge_method = "merge"` and with `merge locally`.
- A run killed by a signal with no result is run again instead of failing. A role that crashes with 137 every time ends at
  `daemon.lost_limit`.
- The unit already on a machine does not change by itself: `vataga engine install` writes it.
