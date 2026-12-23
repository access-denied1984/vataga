# 17. A notice of a repository stands on its own

Status: accepted when the owner merges the pull request that adds this file. It changes the contract "Notices" of
`0004-work-survives-the-daemon.md` (the last notice no longer stands for all of them), withdraws the reader
`inbox.open_daemon_notice` of `0008-findings-are-looked-into.md` (contract, "The notice") and adds the argument `kind` to
`inbox.open_ask_of` of `0009-a-run-says-why-it-ended.md` (contract, "Daemon and inbox").
One notice more, `filed`, is in ADR 0022. The notice `rate limit` becomes a problem of its service (ADR 0024).

## Context

- **Journal 0 holds the notices of a repository** (`vataga/engine/journal.py:22`, `NOTICES = "0"`). Five of them are
  the daemon's own, and each is asked with no `token`, so all five are asks of the main token:
  `daemon: cannot update` (`NOT_UPDATED`, `daemon.py:96`), `a newer release started runs here` (`run.NEWER_RUNS`,
  `run.py:1056`), `GitHub rate limit: reads paused until <time>` (`RATE_LIMITED`, `daemon.py:93`), `the queue stands
  still: ...` (`IDLE`, `daemon.py:94`) and `this hub refused the machine` (`REVOKED`, `fleet/runner.py:31`).
- **The inbox lists one ask per token.** `inbox._open` (`inbox.py:160-173`) keeps, per token, the last `asked` entry no
  step of that token has followed, and `_daemon_notices` (`inbox.py:378-383`) lists those rows. Two of the daemon's
  notices open at once are one row: the later one; the earlier one stays unclosed but is not listed.
- **The daemon finds its notice by the last ask.** `not_updated` (`daemon.py:684-693`), `close_refusal` (`:695-700`),
  `close_newer` (`:702-726`), `pause_reads` (`:851`), `moving` (`:1632`), `watch_idle` (`:1664`), `run.newer_run`
  (`run.py:1086`) and `Runner.notice` (`fleet/runner.py:741`) read `inbox.open_ask`, the last open ask of the journal,
  and compare its `asked`.
  - With a refusal open and newer runs put on top, `close_refusal` sees the newer runs and closes nothing; when the newer
    runs end, `close_newer` appends `taken over` and asks the refusal again (`daemon.py:724-726`), though the update went
    through.
  - With the newer runs open and a refusal put on top, `close_newer` sees the refusal and returns (`:706`): the notice of
    newer runs stays unclosed while no task waits on one; the step `updated` then closes both, as any step closes every
    main-token ask before it.
  - The same holds for the rate limit (`resumed` is not written while another notice is on top, so a row "reads paused
    until <a past time>" stays), the idle notice (`moving` does not close it while the queue moves) and `REVOKED` (asked
    again on top of another notice).
- **Two designs already ask for a reader of one notice, and neither is built.** ADR 0009 gives
  `inbox.open_ask_of(entries, token="")`, "the open ask of one token", for every writer of journal 0 (task #1194);
  ADR 0008 gives `inbox.open_daemon_notice(entries)`, "the last open `asked` entry with no token", for the same
  writers, so that the token-bearing notice of findings does not hide them (task #1154). Neither function exists on
  `origin/master`.
- **Other notices of journal 0 already stand on their own.** A held write and a stand carry their own key (`write`,
  `stand`) and token, `open_ask` passes over them (`inbox.py:151`), and the owner's `seen` copies `token` and `stand`
  into the step that closes a notice, "closes this notice, no other" (`see_notice`, `inbox.py:618`).
- The task is #1240.

## Decision

1. **Each notice of the daemon is asked with its own token.** In journal 0 a token names one notice: a stand's
   (`stand:<uuid>`), a held write's (its op id), a hold's (`hold:<key>`, ADR 0009), the notice of findings (ADR 0008),
   and, for the daemon's five, the kind, since each kind has at most one open notice per repository:

   | notice | token |
   |---|---|
   | `daemon: cannot update` | `update` |
   | `a newer release started runs here` | `newer runs` |
   | `GitHub rate limit: reads paused until <time>` | `rate limit` |
   | `the queue stands still: ...` | `idle` |
   | `this hub refused the machine` | `revoked` |

   Asking a notice again (a further newer run, a new pause time) appends it with the same token: the last ask of a
   token stands.
2. **A notice is closed by a step of its token**: `{"step": "daemon", "result": "updated" | "taken over" | "resumed" |
   "moving", "token": <its token>}`. It closes that notice and no other. The owner's `seen` already does so.
3. **The daemon finds its notice by its token, never by the last ask**, through ADR 0009's `open_ask_of`. `close_newer`
   no longer asks again the notice it was put on: nothing is put on top of another notice. `inbox.open_ask` stays for
   the journals of references; ADR 0008's `open_daemon_notice` is not built: with tokens, the notice of findings and the
   owner's `seen` of it cannot open or close the daemon's notices.
4. **A notice asked by an earlier release** (no token) is still found by its kind and closed by the same step as a
   notice of this release, without a token. Asking a notice again while such an ask of its kind is open first closes it
   with that step, so one notice is one row.
5. **A notice an earlier daemon asked is closed by this daemon's first look at its cause.** A daemon starts knowing no
   pause (`paused_until = None`, `daemon.py:432`) and no idle notice (`idle_open` empty, `:474`), so a notice of either
   that an earlier daemon asked would never get its `resumed` or `moving`:
   - `pause_reads`, when reads are not paused, closes an open notice of `rate limit` (or of the kind `GitHub rate limit`
     without a token) in the journal 0 of every served repository, whoever asked it;
   - `moving`, at a repository's first start after the daemon starts, closes an open notice of `idle` (or of the kind
     `the queue stands still` without a token) whoever asked it.

   `update` and `newer runs` are found again from the journals by their cause (`close_refusal` at the next current
   poll, `close_newer` each tick). `revoked` has no cause that ends while the daemon runs: it ends by the owner's `seen`.
   With this, an update to this release leaves none of the daemon's notices open for good, but `revoked`.
6. No screen changes. The inbox already lists every open notice of journal 0, one row each, and an answer names its qid
   when the repository has more than one (`inbox.py:482`).

## Contract

### Inbox (`vataga/engine/inbox.py`)

```python
def open_ask_of(entries: list[dict], token: str = "", kind: str | None = None) -> dict | None: ...
    # the open ask of `token`, from `_open` (ADR 0009); with `kind`, when `token` has none: an open ask without a token
    # whose `asked` starts with `kind` (asked by an earlier release); None when there is none
```

### The tokens, next to the kind each names

```python
# vataga/engine/daemon.py
NOT_UPDATED_TOKEN = "update"
RATE_LIMITED_TOKEN = "rate limit"
IDLE_TOKEN = "idle"
# vataga/engine/run.py
NEWER_RUNS_TOKEN = "newer runs"
# vataga/engine/fleet/runner.py
REVOKED_TOKEN = "revoked"
```

`not_updated`, `close_refusal`, `close_newer`, `pause_reads`, `moving`, `watch_idle`, `run.newer_run` and
`Runner.notice` read their notice with `open_ask_of(entries, <token>, <kind>)`, write the token into the ask, and write
the token of the ask they close into its step (none for an ask without one). An ask again first closes an open ask of
its kind without a token, with the step that closes it by its cause. `pause_reads` with reads not paused closes an open
notice of `rate limit` (decision 5) before it returns; `moving` keeps the repositories it has looked at since the
daemon started.

```json
{"asked": "daemon: cannot update", "token": "update", "options": {}, "head": "<sha>", "reason": "<why>", "source": "daemon"}
{"asked": "a newer release started runs here", "token": "newer runs", "options": {}, "head": null, "handles": ["<handle>"], "reason": "<text>", "source": "daemon"}
{"step": "daemon", "result": "updated", "token": "update", "head": "<sha>", "source": "daemon"}
{"step": "daemon", "result": "taken over", "token": "newer runs", "source": "daemon"}
```

## Tasks

- #1240 builds this ADR and turns green the examples tagged `@task-1240` of `product/queue/update.feature`.
- #1194 (ADR 0009) also adds `open_ask_of`, for the hold notices; whichever task merges first adds it, the other uses it.
- #1154 (ADR 0008) no longer builds `open_daemon_notice` and leaves the daemon's readers to #1240; it comes after
  #1240, since its example "The owner's seen of the notice of findings keeps the daemon's own notice open" needs
  `watch_idle` to find its notice by its token.

## Consequences

- Two notices of the daemon are two rows of the inbox, and the end of one cause closes only its row.
- A reader of journal 0 must not use `inbox.open_ask`: a step of one token would hide every notice before it. The
  decision moves every reader of the daemon's notices to `open_ask_of`; the engine tests that read journal 0 with
  `open_ask` (`tests/engine/test_run_formats.py:118-171`) are rewritten by the task.
- Four examples of the rule pass already (the two rows of the end of the newer runs, a notice without a token closed
  by its cause, and a notice without a token asked again) and stay so: today's `close_newer` asks again the refusal it was put on. They keep that true once
  nothing is put on top.
- An earlier release run on the same state (the case behind the notice of newer runs) closes only asks without a token:
  the rows this release asked stay until this release runs again or the owner answers `seen`.
