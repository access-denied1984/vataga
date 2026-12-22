# 17. A notice of a repository stands on its own

Status: accepted when the owner merges the pull request that adds this file. It changes the contract "Notices" of
`0004-work-survives-the-daemon.md` (the last notice no longer stands for all of them).

## Context

- **Journal 0 holds the notices of a repository** (`vataga/engine/journal.py:22`, `NOTICES = "0"`). Four of them are the
  daemon's own: `daemon: cannot update` (`NOT_UPDATED`, `daemon.py:96`), `a newer release started runs here`
  (`run.NEWER_RUNS`, `run.py:1056`), `GitHub rate limit` (`RATE_LIMITED`, `daemon.py:93`) and `the queue stands still`
  (`IDLE`, `daemon.py:94`). Each is asked with no `token`, so all four are asks of the main token.
- **The inbox shows one ask per token.** `inbox._open` (`inbox.py:160-173`) keeps, per token, the last `asked` entry no step
  of that token has followed, and `_daemon_notices` (`inbox.py:377-382`) lists those rows. Two daemon notices open at once
  are one row: the later one.
- **The daemon finds its notice by the last ask.** `not_updated` (`daemon.py:685-694`), `close_refusal` (`:696-701`),
  `close_newer` (`:703-727`), `pause_reads` (`:851`), `moving` (`:1632`), `watch_idle` (`:1664`) and `run.newer_run`
  (`run.py:1086`) read `inbox.open_ask`, which gives the last ask of the journal, and compare its `asked`.
  - With a refusal open and newer runs put on top, `close_refusal` sees the newer runs and closes nothing; when the newer
    runs end, `close_newer` appends `taken over` and asks the refusal again (`:726-727`), though the update went through.
  - With the newer runs open and a refusal put on top, `close_newer` sees the refusal and returns (`:706-707`): the notice
    of newer runs stays while no task waits on one; the step `updated` then closes both, as any step closes every main-token
    ask before it.
- **Other notices of journal 0 already stand on their own.** A held write and a stand carry their own key (`write`,
  `stand`), `open_ask` passes over them (`inbox.py:151-152`), and the owner's `seen` copies `token` and `stand` into the
  step that closes a notice, "closes this notice, no other" (`see_notice`, `inbox.py:627-629`).
- The task is #1240.

## Decision

1. **Each notice of the daemon is asked with its own token**, the name of its kind:

   | notice | token |
   |---|---|
   | `daemon: cannot update` | `update` |
   | `a newer release started runs here` | `newer runs` |
   | `GitHub rate limit: reads paused until <time>` | `rate limit` |
   | `the queue stands still: ...` | `idle` |

   In journal 0 a token names the kind of a notice; in a task's journal it stays a position of a run in a scheme. Asking a
   notice again (a further newer run, a new pause time) appends it with the same token: the last ask of a token stands.
2. **A notice is closed by a step of its token**: `{"step": "daemon", "result": "updated" | "taken over" | "resumed" |
   "moving", "token": <its token>}`. It closes that notice and no other. The owner's `seen` already does so.
3. **The daemon finds its notice by its token, never by the last ask.** `close_newer` no longer asks again the notice it was
   put on: nothing is put on top of another notice.
4. **A notice asked by an earlier release** (no token) is still found by its kind and closed by a step without a token, so
   an update to this release leaves no notice open for good.
5. No screen changes. The inbox already lists every open notice of journal 0, one row each, and an answer names its qid
   when the repository has more than one (`inbox.py:482`).

## Contract

### Inbox (`vataga/engine/inbox.py`)

```python
def daemon_notice(entries: list[dict], token: str, kind: str) -> dict | None: ...
    # the open ask of `token` (`open_asks`); else an open ask without a token whose `asked` starts with `kind`
    # (asked by an earlier release); None when there is none
```

### Daemon and run (`vataga/engine/daemon.py`, `vataga/engine/run.py`)

```python
NOTICE_TOKENS = {NOT_UPDATED: "update", run.NEWER_RUNS: "newer runs", RATE_LIMITED: "rate limit", IDLE: "idle"}
```

`not_updated`, `close_refusal`, `close_newer`, `pause_reads`, `moving`, `watch_idle` and `run.newer_run` read their notice
with `daemon_notice` and write the token of decision 1 into the ask and the token of the ask they close into its step
(none for an ask without one).

```json
{"asked": "daemon: cannot update", "token": "update", "options": {}, "head": "<sha>", "reason": "<why>", "source": "daemon"}
{"asked": "a newer release started runs here", "token": "newer runs", "options": {}, "head": null, "handles": ["<handle>"], "reason": "<text>", "source": "daemon"}
{"step": "daemon", "result": "updated", "token": "update", "head": "<sha>", "source": "daemon"}
{"step": "daemon", "result": "taken over", "token": "newer runs", "source": "daemon"}
```

## Consequences

- Two notices of the daemon are two rows of the inbox, and the end of one cause closes only its row.
- Two examples of the rule pass already (the end of the newer runs, a notice without a token) and stay so: today's
  `close_newer` asks again the refusal it was put on. They keep that true when the putting on top goes.
- A reader of journal 0 must not use `inbox.open_ask`: a step of one token would hide every notice before it. The decision
  moves every daemon reader to `daemon_notice`; `open_ask` keeps serving the journals of tasks.
