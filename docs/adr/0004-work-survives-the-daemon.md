# 4. Work survives the daemon

Status: accepted when the owner merges the pull request that adds this file.
Its contract "Notices" is changed by `0017-a-notice-of-a-repository-stands-on-its-own.md`: each notice of the daemon
has its own token.
How work is kept (`Git.keep_work`, `kept_message`, the entry `kept`) is changed by `0019-done-means-committed.md`, which also
uses it for a role that said `done`: new files nobody staged go into a local ref, not into the branch.
Decision 4 (where a step that keeps failing ends) is changed by `0021-the-scheme-says-what-a-failure-does.md`.

## Context

Runs are already apart from the daemon:
- agents and checks start in their own session (`start_new_session=True`, `vataga/engine/processes.py:449,497`), with a state
  folder per handle;
- the unit stops only the daemon (`KillMode=process`, `vataga/engine/daemon.py` `unit_text`);
- a new daemon finds a run again by its handle and records its result (`run.role_recover`, `vataga/engine/run.py:2028-2078`);
- a chat turn records its handle in its message before it starts, and a new daemon reads its reply instead of sending it again
  (`chat.flush`, `vataga/engine/chat.py:241-272`);
- a write outside the journal is done once: the gated writes (`set status`, `close task`, `split task`, `branch` when it
  publishes, and the others of `writes/scopes.py:125-147`) answer a repeated op with the recorded result
  (`writes/gate.py:4-6`, `:141-146`; the op id survives a cut, `run.py:2738-2741`), and `push` (`run.py:788-790`),
  `merge locally` (`run.py:947`), `open PR` (`run.py:1346`) and `merge` (`run.py:1360`) read what they wrote before writing
  (`tests/engine/test_local_merge.py:446,461`);
- an overdue command is killed whenever its task is stepped (`setup_recover` `run.py:2111-2113`, `command_node.recover`
  `vataga/engine/command_node.py:140-142`, the stands `stand_actions.py:240-241`, `stands.py:305`).

Four rules work against that:

1. **An update waits for runs.** `steps_ended` holds while `runs_alive()` finds a running agent or command, or a chat turn
   runs (`vataga/engine/daemon.py:654-680`, `:707-710`); `chat.hold_sends` waits for every turn in flight, which holds the send
   gate for the whole turn (`chat.py:255`). While it waits, no repository starts a new step (`moved_to`, `daemon.py:1540`);
   begun work still finishes (`to_finish`, `engine.hold`).
   - From 10 to 17 December there were 89 updates, holding the repositories 3.3 hours in all.
   - The median wait was 31 s; three waits took 118, 21 and 11 minutes (2.5 hours together).
   - The owner stopped #885 and #883 on 14 December to let an update in.
2. **A start waits for the tracker.** The first poll runs inside the tick, before any dispatch (`daemon.py:1775-1777`). The
   poll (`discover`, `daemon.py:883-917`) adds the queued and begun tasks to `known`, and the wakes read after it add the rest
   (`:1231`, `:1255`), so nothing can be stepped before it. On 16 December it took 467 s with no step at all.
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
     `run.py:2099-2129`). A lost command node is run again, with no entry (`command_node.recover`, `command_node.py:145-150`).
   - Its files stay in the worktree. `merge base` raises when git refuses to merge over them
     (`vataga/engine/adapters/git.py:243-256`), and three raises end in "gave up" (`Daemon.fail`, `daemon.py:1743-1758`).

The unit has no `OOMPolicy`, so an OOM kill of any process of the unit stops the daemon. A stopping daemon waits for its step
threads (`pool.shutdown(wait=True)`, `daemon.py:1988`), and systemd kills it after 90 s, its default.

## Decision

1. **An update waits only for the steps in flight**, at most `daemon.update_wait` seconds counted from the moment the daemon
   saw its code move (`moved_to`), then exits with 75. It never waits for a run.
   - `steps_ended` no longer asks `runs_alive`; `runs_alive` and its `kill_overdue` go. Overdue commands are killed as today,
     by the recover of their step.
   - A chat turn is a run. `chat.flush` holds the send gate only while it records the turn's handle and starts its agent, not
     while the turn runs, so `hold_sends` waits for seconds at most. `steps_ended` no longer waits for a chat flush. A turn in
     flight goes on, and the next daemon reads its reply, as `flush` already does for a `sending` message with a handle.
   - Exiting with a step in flight cuts it off between its write and its result. Every write outside the journal is already
     done once (the gate and the recovers, see Context); this design adds nothing for it.
2. **The state of a run is readable by the next release.**
   - `agent.json` of an agent and `run.json` of a command run carry `format`; a folder with none is format 0. The `run.json`
     of an adapter run is the adapter's own spec (`agents/protocol.py`) and gets no `format`.
   - One reader, `processes.read_launch(home) -> dict | None`, serves every caller (`processes.py`, `command_check.py:95,106,114`,
     `adapter_agent.py:113`, `agents.py:108`, `orphans.candidates`, `writes/legacy.py:24`). It gives None for a format above
     its own.
   - A run of a newer format is a run this release cannot read, and every caller treats it as running: `poll` answers
     `running`, `stop` answers `unknown` and signals nothing, `age` answers 0 (never overdue), `orphans.candidates` skips it.
     So its task waits, and nothing else is started in its worktree.
   - The recover of a step whose run is of a newer format records nothing and adds its handle to one inbox notice of the
     repository, `a newer release started runs here`, which names every such run. The notice is closed when no task of the
     repository waits on such a run, as the notice of a refused update is (`close_refusal`, `daemon.py:695-700`).
   - A contract test keeps a run folder of each format, from format 0 (written by today's code) on, and reads them all.
3. **After a start, the daemon records first and reads the queue after.**
   - Before the first poll the daemon knows the tasks whose journal has a started step with no result (`run.unfinished`), from
     the journals and the facts stored before the restart (`Daemon.add`, `daemon.py:550-563`). Nothing is read from the
     tracker for them.
   - Then it dispatches them in hold mode (`dispatch(hold=True)`: a step records results and starts nothing), harvests, and
     dispatches again, until no task of class 0 below is left or `daemon.start_record_wait` seconds have passed. A recording
     step takes a slot as every step does. Only then does it poll.
   - A chat turn left `sending` with a handle is read in that pass too; a queued turn waits for the poll.
   - New runs start only after the poll, so stale facts start nothing. A step still reads the facts of its own task; only the
     poll of the queues waits.
   - The order of every pass is:
     1. tasks with work: a run finished, or a started step has its result to record;
     2. other begun tasks;
     3. tasks that wait for the owner;
     4. tasks not begun, by `queue.take`.
   - This builds on #1048 and #1053, which reach `master` first (#1054). How the daemon learns what it missed is the design
     "events instead of polling".
4. **A lost run is run again, and it is not a failure.**
   - An agent is lost when its wrapper wrote no exit code, or its exit code says a signal killed it (137, 143) and it left no
     result: no result file (removed at its start, `processes.py:431`) for a process agent, no `outcome.json` for an adapter
     agent (`adapter_agent.py:143-150`).
   - A command run (a check, a setup, a command node, a stand) is lost when it has no exit code and no `timeout` mark. A
     command that exits 137 by itself has failed, and one killed for its timeout keeps today's result.
   - The step's recover first stops what is left of the run (`processes.stop_run` by its token):
     - `gone`: it records the loss, keeps or discards the work (decision 6), and the daemon runs the step again at once;
     - `signalled`: it waits, and at the next pass stops the rest with `force`; still `signalled` after that, it is taken as
       `unknown`;
     - `unknown` (the owner of a process cannot be told): it raises `LeftoverUnknown`. The daemon journals `{error: <step>}`
       (`Daemon.failed`, `daemon.py:1730-1738`), which leaves the start open, so no second run is started beside the left
       process, and counts it as a failure: the third asks the owner `<step>: gave up`.
   - The loss is an `aborted` entry with `lost` and a reason:
     - `daemon gone`: the watcher stopped the run;
     - `process gone`: any other loss.

     Every reader of `aborted` already handles it. A lost command node is recorded so too, instead of running again with no
     entry.
   - `Daemon.fail` (`daemon.py:1743-1758`) reads the loss: `failures` does not count a lost entry, and `daemon.lost_limit` lost
     entries of one step in a row ask the owner `<step>: gave up`. Any other result of the step, or an answer of the owner,
     ends the row.
   - Only the owner's action ends a task as stopped by the owner. The engine writes no `stop` and no `stopping` for a gone
     daemon any more: `stop_orphans` (`daemon.py:1299`), `inbox.stop_orphaned` (`inbox.py:844`), `Daemon.orphaned`
     (`daemon.py:392`) and the `daemon gone` branch of `stop_round` (`daemon.py:1418-1421`) go. A stop an older engine wrote
     stays as it is: it is read as today, and the owner restarts the task from its page.
5. **A daemon is gone when nobody holds its lock**, not when its ticks stopped.
   - The watcher is a process of its own, one per machine (`watcher.lock`, `orphans.py:116-118`). It never ends by itself:
     after it stopped the runs of a gone daemon it watches again. A daemon spawns it at its start when none runs.
   - The watcher writes `<state>/daemon/gone_since` the first time it finds the lock free; a daemon that takes the lock removes
     it.
   - `daemon.orphan_grace` is counted from `gone_since`. After the grace the watcher stops the runs and marks each one
     `stopped_by = "watcher"` in its state folder, so the next daemon records it as lost, `daemon gone`.
   - The watcher keeps the code of the release that spawned it, so it reads only what every format has: the run's `run_token`
     and `pid` (`processes.launch_identity(home)`), never `read_launch`.
   - The heartbeat file is no longer written: nothing reads it.
6. **The work of a lost run of a role that writes code is kept.** Changes of tracked files and what the role staged are
   committed on the task's branch. Other new files are taken out of the worktree into the local ref
   `refs/vataga/left/<handle>`, which is never pushed (ADR 0019).
   - The commit message is the setting `kept_message`. `.vataga/` stays out (`keep_result_out_of_git` runs first), and the
     commit uses the engine's identity (as `merge_base` does).
   - The journal names the commit, the new files and their ref, and the next run of the step is told of them in its history.
   - Nothing is kept for a command run, or for a worktree that is not on the task's branch (an epic target, a detached PR
     checkout).
   - A commit that fails is journalled with why, and the step runs again on the worktree as it is.
   - What a lost run of a role that writes no code changed is discarded (tracked files restored, untracked ones removed,
     `.vataga/` and ignored files aside), so it cannot stop `merge base` later; the journal names how many paths.
7. **A stop of the daemon ends in time.**
   - The daemon waits for the steps in flight at most `daemon.stop_wait` seconds, then leaves without waiting for its threads;
     its runs go on.
   - The update and the stop leave through one `Daemon.leave(code)`: it stops the port adapters (`bridge.stop_all`), flushes
     the log, then `os._exit(code)`. A test replaces it.
   - `unit_text` takes the loaded settings and writes `TimeoutStopSec` = `daemon.stop_wait` + 30, and `OOMPolicy=continue`; it
     keeps `KillMode=process`.
   - The unit on the engine's machine is written again by `vataga engine install` after this lands, with the owner's yes.
8. All of this changes legacy code (`daemon.py`, `replay.py`, `processes.py`, `orphans.py`, `inbox.py`, `run.py`, `chat.py`,
   `command_node.py`, the stands, the git adapter). There is no new context: the run and the daemon are the engine's own.
   Taking a run over whose process environment cannot be read ("ownership unknown" in #1064) is left out; decision 4 only
   bounds it.
9. No screen changes. The notice of newer runs is a notice of the inbox, a state the inbox already has; the report's count of
   aborted steps now includes lost runs. No story is added.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `daemon.update_wait` | int ≥ 0 | `120` | seconds an update waits for the steps in flight, from `moved_to`; then the daemon exits with 75 anyway |
| `daemon.stop_wait` | int ≥ 0 | `60` | seconds a stopping daemon waits for the steps in flight; the unit's `TimeoutStopSec` is this + 30, written at install |
| `daemon.start_record_wait` | int ≥ 0 | `120` | seconds a starting daemon records the results of finished runs before its first poll |
| `daemon.lost_limit` | int ≥ 1 | `5` | lost entries of one step in a row before the owner is asked `<step>: gave up` |
| `daemon.orphan_grace` (existing) | int ≥ 0 | `600` | seconds since nobody held the lock (`gone_since`) after which the watcher stops the runs |
| `repository_defaults.kept_message`, `repositories.<r>.kept_message` | str, placeholders `{step}`, `{handle}` | `"wip: kept work of {step} ({handle})"` | the message of the commit that keeps what a run left in no commit |

### Runs (`vataga/engine/processes.py`, `vataga/engine/adapters/command_check.py`, `vataga/engine/adapters/adapter_agent.py`)

```python
FORMAT = 1

def read_launch(home: Path) -> dict | None: ...      # agent.json / run.json with "format" (0 when absent); None above FORMAT
def format_of(home: Path) -> int: ...                # the folder's format, whatever it is
def launch_identity(home: Path) -> tuple[str | None, int | None]: ...   # (run_token, pid), read from any format

class LeftoverUnknown(Exception): ...                # a lost run left a process whose owner cannot be told
```

- `poll(handle)` keeps its answers (`running`, `finished`, `unknown`); a folder above `FORMAT` is `running`. `stop` of such a
  folder is `unknown` and signals nothing; `age` is 0.
- An agent's `result(handle)` (`processes.py` and `adapter_agent.py`) of a lost run gives
  `{"verdict": "lost", "data": {"reason": "process gone" | "daemon gone", "exit": int | None}}` instead of `failed`.
  `daemon gone` comes when the state folder holds `stopped_by` = `watcher`. Callers that compare with `failed` (`probe.py:50`,
  `chat.py:222`) treat `lost` as a failure.
- The command runner's `result(handle)` gains `"lost": "process gone" | "daemon gone"` when it has no exit code and no
  `timeout`.
- The recovers that turn a loss into an `aborted` entry: `role_recover`, `command_recover`, `setup_recover`,
  `command_node.recover`, `stand_actions.up_recover` and `down_recover`. With `format_of(home) > FORMAT` they call
  `run.newer_run(ctx, handle)` and return `Pending("a newer release started the run <handle>")`.

```python
@dataclass(frozen=True)
class Aborted:                        # run.py
    reason: str
    lost: str | None = None           # "process gone" | "daemon gone": a lost run, not a refusal
    handle: str | None = None
```

### Notices (`vataga/engine/run.py`, `vataga/engine/daemon.py`, journal 0)

- `run.newer_run(ctx, handle)`: while the repository's open notice `a newer release started runs here` does not name `handle`,
  it appends the notice again with `reason` listing every such handle, with the token `newer runs` (the last ask of the
  token stands: `inbox.open_ask_of`, ADR 0017).
- `Daemon.close_newer(engine)`: when no task of the repository has a start whose run is above `FORMAT`, it appends
  `{"step": "daemon", "result": "taken over", "token": "newer runs", "source": "daemon"}`, as `close_refusal` does with the
  token `update`.

### Git port (`vataga/engine/ports.py` `Git`)

```python
def keep_work(self, folder: str, branch: str, message: str, ref: str) -> Kept | None: ...
    # None when HEAD is not `branch`. Commits, with the engine's identity, the changes of tracked files and what is staged, and
    # ends an open merge. Writes the other new files, ignored ones and `.vataga/` aside, as a commit into the local `ref` (adds to
    # one that exists) and leaves them in the folder: the engine removes the files of `left`, no others, after it
    # journalled the entry. A new folder that is a git repository of its own is not kept: it stays in the folder and is not in `left`.
    # Raises KeepFailed(why) with nothing committed: an unmerged file, a file git cannot read, an added line that starts with `<<<<<<<` or `>>>>>>>`, a hook
def discard(self, folder: str) -> int: ...
    # restores the tracked files and removes the untracked ones, `.vataga/` and ignored files aside; how many paths

@dataclass(frozen=True)
class Kept:                               # ports.py
    commit: str | None                    # None when only new files were left
    paths: int                            # how many files the commit changes
    left: tuple[str, ...]                 # the new files that are in `ref`
    ref: str | None
```

### Journal

```json
{"aborted": "<node>", "lost": "process gone" | "daemon gone", "reason": "<text>", "handle": "<h>", "source": "engine", "token": "<t>"}
{"kept": "<node>", "handle": "<h>", "commit": "<sha>", "paths": 3, "left": ["debug.log"], "ref": "refs/vataga/left/<h>", "source": "engine", "token": "<t>"}
{"kept": "<node>", "handle": "<h>", "failed": "<why>", "source": "engine", "token": "<t>"}
{"kept": "<node>", "handle": "<h>", "discarded": 2, "source": "engine", "token": "<t>"}
{"error": "<node>", "reason": "LeftoverUnknown(...)", "source": "daemon", "token": "<t>"}
```

A `kept` entry has `commit` and `paths` when something was committed, `left` and `ref` when new files were left.
`token` is there only for a branch's step, as in every entry `settle` writes (`run.py:2443`). `failures()`
(`daemon.py:159-170`) skips an `aborted` entry with `lost` and counts an `error` as today. `lost_in_a_row(entries, step) -> int`
counts the lost entries and stops, as `failures` does, at an entry of the owner. Replay, `outcomes`, `rounds`, `model_use`
and `report` read the entry as any `aborted`. `run.history` prints a `kept` entry as
`- <node>: changes its run left were committed by the engine as <commit>; new files it left are not in the branch: <names>;
git show <ref>:<path> reads one`, without the half that does not apply.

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
def add_unfinished(self) -> None: ...         # every served journal with a started step and no result: add(ref, "unfinished")
def dispatch(self, hold: bool = False) -> None: ...   # hold: steps record results and start nothing (as `allowed` false today)
def record_first(self) -> None: ...           # at a start: add_unfinished, then dispatch(hold=True) + harvest until no class-0
                                              # task is woken or daemon.start_record_wait passed
def sort_key(self, reference, entries: list[dict], place) -> tuple: ...   # (class, …the order of today)
def leave(self, code: int) -> NoReturn: ...   # bridge.stop_all(), the log flushed, os._exit(code)
```

- The classes of `sort_key`: 0, a begun task with a finished run or a step to finish (`run.unfinished` with a run that is not
  `running`); 1, another begun task; 2, a begun task with an open ask of the owner; 3, a task not begun.
- `serve` at a start: `record_first`, then the loop of `tick` (poll, dispatch). `flush_chats` at a start reads only the turns
  `sending` with a handle.
- `Daemon.fail` after a lost run: the owner is asked `<step>: gave up` at `lost_in_a_row >= daemon.lost_limit`, else the task is
  woken at once (not at the next poll).

### Watcher (`vataga/engine/orphans.py`)

```python
def watch(machine_file, state=None, interval=10, clock=time.time, sleep=time.sleep, stop: threading.Event | None = None): ...
    # watch_once forever (until `stop`, which only tests set); it goes on after it stopped the runs of a gone daemon
```

## Consequences

- An update costs seconds; no repository is held longer than one step.
- A bad release can strand runs it cannot read; the task then waits with a notice instead of starting a second agent.
- A `wip:` commit reaches the target's history with `merge_method = "merge"` and with `merge locally`.
- A run killed by a signal with no result is run again instead of failing. A role that crashes with 137 every time ends at
  `daemon.lost_limit`.
- After a long outage the first poll comes up to `daemon.start_record_wait` seconds later than today.
- The unit already on a machine does not change by itself: `vataga engine install` writes it.
