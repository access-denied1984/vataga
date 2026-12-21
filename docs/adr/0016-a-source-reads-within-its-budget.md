# 16. A source reads within its budget, and a step reads the cache

Status: accepted when the owner merges the pull request that adds this file. It is the other half of
`0015-work-is-pulled-under-a-lease.md`: what the core knows of the outside world, and how it learns it. It applies to
the repositories the core serves.

## Context

- **Reads are made wherever they are needed, and again.**
  - The poll reads the queue, then each card `queue.order` names one by one, before any list could answer it
    (`take.named`, `take.py:80-102`, called at `daemon.py:1011` outside the `from_lists` window that opens at
    `:912-915`): 82 of the 83 requests of a warm poll of `vataga` on 21 December.
  - `read_known` reads the facts of every task it does not rest (`daemon.py:1079-1095`), and the woken step reads
    them all again (`run.py:2941`). Each facts read runs a `git fetch` (`git.py:215-220`) and asks the branch of a task
    that has not begun, a 404 (`ports.py:387`).
  - The CtrlN tracker carries no blocker counts, so every open card's blockers are read on every poll
    (`queue_tree.py:59-63`, `vataga_ctrln/engine.py:239`); with `epic_branch`, a task's facts read every member and
    every member's blockers (`epics.py:153-188`). One cold poll of `rzd-pak` made 897 requests, 864 of them to CtrlN,
    one card up to 17 times.
  - The one window that answers single reads from lists (`Listed`, `github.py:149-167`) covers only `read_known`, only
    GitHub and the Forgejo host, and is an attribute shared by the loop and the step threads.
- **A limit is met by sleeping, or not at all.** The CtrlN adapter sleeps on a 429 in the caller's thread, up to about
  305 s per request (`vataga_ctrln/engine.py:87-98`). GitHub raises at once, and `pause_reads` stops only the poll and
  the hooks (`daemon.py:815-835`); steps, `recheck_writes` and `blocked()` read on. Forgejo's counter is one the daemon
  never looks at (`forgejo.py:64-65`). The broad `except Exception` of the poll and the facts
  (`daemon.py:1017,1026,1037,1271`, `ports.py:365`, `works_on.py:196,445`, `writes/verify.py:155`) swallow the refusal,
  and the next read asks again.
- **A webhook makes reads in the loop.** A delivery that may bring a new task runs `read_nodes` or a whole `discover`
  in the loop's thread (`daemon.py:1129-1156`), about 1380 deliveries a day.
- **What a step needs** is `ports.Facts` (`ports.py:139-199`), filled by `works_on` from the tracker, the code host and
  git; every read behind it is one of the port methods of `ports.py:227-321`.

The owner's rule (21 December): no read without the cache; reading one thing twice in one pass is a defect.

## Decision

1. **A webhook only writes an event.** `POST /api/hooks/<provider>` of a pulled repository checks the signature, writes
   a `hook` event with what `webhooks.concerns` names (`webhooks.py:190-197`) and answers 204. It reads nothing. The
   event marks stale the cache entries it concerns (the task, its PR, the lists a new task or PR would be in), and makes
   ready the tasks `webhooks.matches` finds (`webhooks.py:206-224`).
2. **A source is one port of one repository: its tracker, its code host, or its git remote.** It reads only in its own
   pass, an asyncio task of its own; a slow source holds only the tasks that wait on it.
3. **Each adapter account has a budget, and every request is spent from it.**
   - `sources.<adapter>.budget = {requests, window}`: at most `requests` requests in any `window` seconds, for all the
     repositories one account of the adapter serves (one token is one limit).
   - Every request of the source's port is spent from it: the pass's reads, a step's reads after its start, the
     writes and their read-backs, the gate's reads (`writes/gate.py:94-100`) and `recheck_writes`.
   - A request the budget has no room for waits, in its own task, for the window to free one; reads of a pass wait
     behind the writes and the reads of a step.
   - GitHub's budget is also bounded by what GitHub reports: with `x-ratelimit-remaining` under `daemon.rate_reserve`
     the source spends nothing until `x-ratelimit-reset` but the writes of a step.
4. **A pass reads lists whole, then only what no list answered and is stale.**
   - The lists are those the repository's workflows start from (`works_on.SOURCES`): the queue, the open PRs, the
     mentions, the labelled tasks. Each list read fills the cache with every single entry it answers (the generalised
     `Listed`): the GitHub and Forgejo trackers and hosts, and any adapter that implements `answers`.
   - Then each stale entry a task or a pass waits for is read once (decision 6). No entry is read twice in a pass.
   - A conditional GET (ETag) is used wherever the transport keeps one (GitHub, Forgejo); a 304 still spends a
     request.
   - A task that has not begun has no branch to read: `works_on.task_facts` passes `branch=None` to `read_facts` when
     `branches.begun_since_restart(entries, flow.on_end())` is false (`branches.py:112`), so neither `pr_for_branch`
     nor `branch_head` is asked; `Facts.branch` still holds the name the step `branch` will take. A 404 of
     `branch_head` is the answer `None` and is cached as one.
   - The git remote's pass is one `git fetch` of the repository; `base_ahead`, `contains` and the other git reads of a
     step read the local refs it left (`fetch=False`).
   - A pass runs every `sources.<adapter>.poll_interval` seconds (shipped 60), or every
     `sources.<adapter>.webhook_poll_interval` (shipped 900) for a repository whose webhook is on; an event that marks
     a list stale brings the next pass forward.
5. **The cache is an entry per read.**
   - Key: the port, the method and its arguments (`tracker.task(12)`, `host.pr_for_branch("feat/x")`,
     `tracker.queue()`). Value: the method's result. Kept with its ETag, `read_at` and `stale`.
   - An entry is stale when an event marked it, when a write of the engine touched it (the write's scopes,
     `writes/scopes.py:125-147`, name the task, the PR or the branch), or when it is older than
     `sources.<adapter>.max_age` (shipped 900) and no list read since answered it.
   - A pass that reads a value that differs from the cached one writes a `changed` event for every task whose facts
     read that entry (the entry keeps the references that read it).
   - The cache is in the core's store (ADR 0015 decision 2); losing it costs one read of each entry.
6. **A step reads its facts from the cache, and waits for what is stale.**
   - The engine given to `run.step` has its tracker, its host and its git wrapped by the source (`Cached`). The facts
     read at the step's start (`run.read`, `run.py:2787-2795`) is answered from the cache only.
   - An entry that is missing or stale raises `NeedsFacts(keys)`. The step makes no entry in the journal and returns
     `Wait("waits for facts: <source>")`; the keys are added to what the source reads at once (a pass of only those
     keys, within the budget). When they are read the task is ready again (`changed` or, when nothing changed,
     `read`).
   - Once the step has started (its `started` entry or a write), every read of that step goes to the source at once,
     past the cache, is spent from the budget, and refreshes the cache. So an action's read before and after its write
     (`github.py:379-391`, the merge's reads, `run.py:1297-1331`) sees the outside world as it is.
   - The repository's pass of discovery (`find`, `daemon.py:322-339`, over `works_on.SOURCES`) is stepped the same
     way: from the cache, and `NeedsFacts` for what is stale.
7. **A refusal for the rate makes the source busy; nobody sleeps.**
   - An adapter answers a 429 or its API's limit answer at once with its own error carrying `rate_limited_until`:
     `Retry-After`, else the reset the API gave, else now + 60 s. It never sleeps on it. The legacy daemon sees that
     error as today.
   - The source (and every source of the same adapter account) is busy until then: it makes no request, and every
     call through it raises `RateLimited` with no request. A step that meets it returns
     `Wait("source <name> busy until <HH:MM>", retry=until)`; it has not failed and `failures` does not count it.
   - The source's wrapper (`Cached`, decision 6) turns that error into `RateLimited`, which is a `BaseException`: every
     `except Exception` of a step or a pass around a port call (`works_on.py:197,446`, `ports.py:378,394`,
     `take.py:74`, `run.py:307,351,535`, `writes/verify.py:155`, and any added later) lets it through by its kind, with no
     edit of the handler. `NeedsFacts` is a `BaseException` for the same reason.
   - A source busy longer than `sources.notice_after` seconds (shipped 600) opens one inbox notice in the repository's
     journal 0, `source <name> busy until <HH:MM>`, updated when `until` moves and closed when the source has read
     again. A shorter busy is one log line.
8. **The code is the context `vataga/intake`** (ADR 0002): the cache, the sources, the budgets and the events of the
   outside world. The adapters of the trackers and hosts stay legacy code; `vataga/intake/adapters` wraps them. The
   CtrlN adapter's change (no sleep, `RateLimited`, `answers` for its board, relations and membership) is a task of
   `access-denied1984/vataga-ctrln`.
9. **No screen changes.** Why a task waits is its `hold` (ADR 0015 decision 10); the long busy is a notice of the inbox,
   a state it already has. How much of each budget is spent is the metrics design that follows.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `sources.<adapter>.budget.requests` | int ≥ 1 | github `4000`, forgejo `3000`, others none | requests in one window, for every repository of one account |
| `sources.<adapter>.budget.window` | int ≥ 1 | github `3600`, forgejo `3600` | seconds of the window |
| `sources.<adapter>.poll_interval` | int ≥ 10 | `60` | seconds between passes of a source of a repository with no webhook |
| `sources.<adapter>.webhook_poll_interval` | int ≥ 60 | `900` | seconds between passes when the repository's webhook is on |
| `sources.<adapter>.max_age` | int ≥ 10 | `900` | seconds after which an entry no list answered is stale |
| `sources.notice_after` | int ≥ 0 | `600` | seconds a source is busy before the inbox notice |

`<adapter>` is the tracker or host name of `repositories.<r>.tracker` / `code_host` (`github`, `forgejo`, `ctrln`, a
`process:<name>`), or `git`. A plugin ships its own `sources.<adapter>` defaults (CtrlN: its API's limit).

### Store (`vataga/intake/adapters/store.py`, the core's `core.db`)

```sql
CREATE TABLE facts   (key TEXT PRIMARY KEY, source TEXT NOT NULL, value TEXT, etag TEXT, read_at REAL NOT NULL,
                      stale INTEGER NOT NULL DEFAULT 0);        -- key: JSON [port, method, args]; value: JSON
CREATE TABLE readers (key TEXT NOT NULL, reference TEXT NOT NULL, PRIMARY KEY (key, reference));
CREATE TABLE wanted  (key TEXT NOT NULL, reference TEXT NOT NULL, since REAL NOT NULL, PRIMARY KEY (key, reference));
CREATE TABLE spent   (account TEXT NOT NULL, at REAL NOT NULL);  -- one row per request, pruned past the window
CREATE TABLE busy    (account TEXT PRIMARY KEY, until REAL NOT NULL, since REAL NOT NULL);
```

### Domain (`vataga/intake/domain`)

```python
@dataclass(frozen=True)
class Key:
    port: str                    # "tracker" | "host" | "git"
    method: str
    args: tuple

class RateLimited(BaseException):    # raised by `Cached` for a source that is busy; passes every `except Exception`
    def __init__(self, source: str, until: float): ...

class NeedsFacts(BaseException):     # a cached read of a missing or stale entry; passes every `except Exception`
    def __init__(self, source: str, keys: list[Key]): ...

@dataclass(frozen=True)
class Budget:
    requests: int
    window: int
    def room(self, spent: list[float], now: float) -> float: ...   # 0 when a request may go now, else seconds to wait

def stale(entry, now: float, max_age: int, listed_since: float | None) -> bool: ...
def until_of(status: int, headers: dict, now: float) -> float: ...   # Retry-After, reset, else now + 60
```

### Use cases (`vataga/intake/application`)

```python
def record_hook(store, repository: str, concerns, now: float) -> list[str]: ...   # marks stale; the references made ready
def plan_pass(store, source: str, lists: list[Key], now: float) -> list[Key]: ... # the lists, then the wanted stale keys
def apply_read(store, source: str, key: Key, value, etag: str | None, now: float) -> list[str]: ...  # changed references
def mark_written(store, source: str, scopes: list[str]) -> None: ...
def spend(store, account: str, budget: Budget, now: float) -> float: ...          # seconds to wait (0: spent now)
def make_busy(store, account: str, until: float, now: float) -> None: ...
```

### Ports (`vataga/engine/ports.py`, adapters)

```python
class Answers(Protocol):         # optional on a tracker or a host: the single reads a list read answers
    def answers(self, method: str, result) -> dict[tuple[str, tuple], object]: ...
```

- `GitHubTracker`, `GitHubCodeHost`, `ForgejoCodeHost` implement `answers` from what `Listed` holds today; `from_lists`
  and `Listed` go with the daemon's poll.
- An adapter's error for a refusal for the rate carries `rate_limited_until: float`: the GitHub and Forgejo transports'
  `GitHubError` for what `issues_transport.py:52-57` classifies `rate_limited`; the CtrlN adapter's `WorkTrackerError`
  (`reason="rate_limited"`), raised at the first 429 with no sleep (`TRIES`, `MAX_WAIT` and `sleep` go).
- The bridge (`bridge.py:26`) gains the error kind `rate_limited` with `until`; `TrackerProxy` and `HostProxy` raise
  `HostError`/`TrackerError` with `rate_limited_until` for it, and forward `answers` when the adapter lists it at
  `hello`.

### The wrapped engine (`vataga/intake/adapters/cached.py`)

```python
class Cached:                    # wraps a Tracker, a CodeHost or a Git for one step or one pass
    def __init__(self, port, source, *, started: Callable[[], bool]): ...
    # a read method: started() false -> the cache or NeedsFacts; started() true -> the source now (spent), cache refreshed
    # a write method: spent, then mark_written by its scopes
    # any call: an error with `rate_limited_until` -> make_busy, then RateLimited; a busy source -> RateLimited, no request
```

`run.step` catches `NeedsFacts` around `read` (`run.py:2941`) and returns `Outcome(Wait("waits for facts: <source>"),
tokens=0)` with no journal entry; it catches `RateLimited` anywhere in the step and returns `Outcome(Wait("source
<name> busy until <HH:MM>"), retry=until)`, journalled as a `waiting` entry (`journal_waiting`, `run.py:2643-2661`).

### Notice (journal 0)

```json
{"ask": "source busy", "source": "<name>", "until": 1797890000.0, "reason": "source <name> busy until 14:05", "source_of": "intake"}
{"step": "source busy", "result": "read again", "source": "intake"}
```

## Consequences

- One request per thing per pass; a step costs no request until it acts.
- A task waits up to one pass for a stale fact (seconds with a webhook, at most `poll_interval` without).
- No source sleeps; a busy CtrlN holds `rzd-pak` only.
- `pause_reads`, `from_lists`, `Listed`, `read_known`, `changed`, `discover` and the queue tree of `facts.json` go with
  the daemon's loop.
- A plugin that does not implement `answers` still works: its single reads are read one by one, each once per pass.
