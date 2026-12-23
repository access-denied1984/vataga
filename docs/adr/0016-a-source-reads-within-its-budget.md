# 16. A source reads within its budget, and a step reads the cache

Status: accepted when the owner merges the pull request that adds this file. It is the other half of
`0015-work-is-pulled-under-a-lease.md`: what the core knows of the outside world, and how it learns it. It applies to
the repositories the core serves. In decisions 4 to 6 `0018-the-target-is-taken-in-once.md` adds the answer "no checks"
and how old the target may be when it is taken in and at a merge.
Decision 4 was made more exact on 23 December 2026 (#1449): a restart that keeps the branch reads it before the round begins.
The notice of decision 7 and `sources.notice_after` are replaced by `0024-a-service-that-does-not-answer-is-one-problem.md`.

## Context

- **Reads are made wherever they are needed, and again.**
  - The poll reads the queue, then each card `queue.order` names one by one, before any list could answer it
    (`take.named`, `take.py:80-102`, called at `daemon.py:1011` outside the `from_lists` window that opens at
    `:912-915`): 82 of the 83 requests of a warm poll of `vataga` on 21 December.
  - `read_known` reads the facts of every task it does not rest (`daemon.py:1079-1095`), and the woken step reads
    them all again (`run.py:2941`). Each facts read runs a `git fetch` (`vataga/engine/adapters/git.py:215-220`) and
    asks the branch of a task that has not begun, a 404 (`ports.py:413-414`).
  - A tracker plugin carries no blocker counts, so every open card's blockers are read on every poll
    (`queue_tree.py:59-63`; a card read leaves its blocker counts `None` in the plugin's adapter); with `epic_branch`, a task's facts read every member and
    every member's blockers (`epics.py:153-188`). One cold poll of `rzd-pak` made 897 requests, 864 of them to the tracker plugin,
    one card up to 17 times. Its board and its relations are read by methods that are no port method
    (the plugin's adapter).
  - The one window that answers single reads from lists (`Listed`, `github.py:149-167`) covers only `read_known`, only
    GitHub and the Forgejo host, and is an attribute shared by the loop and the step threads.
- **A limit is met by sleeping, or not at all.** The adapter of a tracker plugin sleeps on a 429 in the caller's thread, up to about
  305 s per request (the plugin's adapter). GitHub raises at once, and `pause_reads` stops only the poll and
  the hooks (`daemon.py:815-835`); steps, `recheck_writes` and `blocked()` read on. Forgejo's counter is one the daemon
  never looks at (`forgejo.py:64-65`). The broad `except Exception` of the poll and the facts
  (`daemon.py:1017,1026,1037,1271`, `ports.py:378,394`, `works_on.py:197,446`, `writes/verify.py:155`) swallow the
  refusal, and the next read asks again. One port call may make several requests: `set_status` reads, deletes and
  posts (`github.py:379-391`); a list read pages.
- **A webhook makes reads in the loop.** A delivery that may bring a new task runs `read_nodes` or a whole `discover`
  in the loop's thread (`daemon.py:1129-1156`), about 1380 deliveries a day.
- **What a step needs** is `ports.Facts` (`ports.py:139-199`), filled by `works_on` from the tracker, the code host and
  git, read at the step's start (`run.read`, `run.py:2787-2795`, called at `:2941`). An action then reads again around
  its own write: `merge_one` reads the PR and the target's head before it merges (`run.py:1306-1315`), the tracker's
  `set_status` reads before and after (`github.py:379-391`).

The owner's rule (21 December): no read without the cache; reading one thing twice in one pass is a defect.

## Decision

1. **A webhook only writes an event.** `POST /api/hooks/<provider>` of a pulled repository checks the signature, writes
   a `hook` event with what `webhooks.concerns` names (`webhooks.py:190-197`) and answers 204. It reads nothing. The
   event marks stale the cache entries it concerns (the task, its PR, the lists a new task or PR would be in), and makes
   ready the tasks `webhooks.matches` finds (`webhooks.py:206-224`); it is given, for each reference of the repository
   in the store's `refs` (ADR 0015: every reference with a journal or found by a pass) that has not ended, a `Known`
   made from the cache (`facts_of`: its facts and its PR; none yet, the reference is matched by its number only). An adapter's `changed` event of the bridge
   (`bridge.py:452-456`) is the same: the references it names are stale and ready; one that names the repository
   makes its lists stale.
2. **A source is one port of one repository: its tracker, its code host, or its git remote.** It reads only in its own
   pass, run on the core's pool (ADR 0015 decision 6); a slow source holds only the tasks that wait on it.
3. **Each account has a budget, and every request is spent from it at the transport.**
   - An **account** is the adapter, its host and its credentials' name: `github:api.github.com:<token_file>` (or
     `…:gh` when the `gh` login is used, `github.py:80-81`), `forgejo:<host_url>:<token_file>`, `<plugin>:<its account
     name>`. No secret is in it. All the repositories one account serves share one budget.
   - `sources.<adapter>.budget = {requests, window}`: at most `requests` requests in any `window` seconds per account
     of that adapter. An adapter with no budget set has no limit but the refusals of decision 7.
   - Every HTTP request is spent where it is sent: the GitHub and Forgejo transports call their `meter` before each
     request (`issues_transport.py:136`), a page of a list included. A plugin's transport does so when it takes a
     meter (`Metered`); a plugin that does not is spent per port call.
   - Nothing waits for room. A request the budget has no room for is not sent: the account is **full** until the window
     frees one, and the call raises `RateLimited(until)` at once, as for a refusal (decision 7), so a step returns a wait
     due at `until` and gives its slot back, and a pass ends and comes again then.
   - Writes go first by a reserve, not by a queue: a read is sent only while the window has more room than
     `sources.<adapter>.budget.writes_reserve` requests; a write may use the whole room.
   - GitHub's budget is also bounded by what GitHub reports: the meter keeps the last `x-ratelimit-remaining` and
     `x-ratelimit-reset` of each account (`reserve` table); under `daemon.rate_reserve` an account sends no read until
     the reset. The header counts every request of the token, so the daemon's unmetered requests on the same token
     while it still serves other repositories are counted there.
4. **A pass reads lists whole, then only what no list answered and is stale.**
   - The lists are those the repository's workflows start from (`works_on.SOURCES`): the queue, the open PRs, the
     mentions, the labelled tasks; and the lists the adapter names itself (`Answers.lists()`), such as the plugin's board,
     relations and membership. Each list read fills the cache with every single entry it answers (`Answers.answers`,
     the generalised `Listed`).
   - Then each stale entry a task or a pass waits for is read once (decision 6). No entry is read twice in a pass.
   - A conditional GET (ETag) is used wherever the transport keeps one (GitHub, Forgejo); a 304 still spends a
     request.
   - A task that has not begun has no branch to read: `works_on.task_facts` passes `branch=None` to `read_facts` when
     `branches.begun_since_restart(entries, flow.on_end())` is false (`branches.py:112`), so neither `pr_for_branch`
     nor `branch_head` is asked (`ports.py:413-414`); `Facts.branch` still holds the name the step `branch` will take.
     A 404 of `branch_head` is the answer `None` and is cached as one.
     A restart that keeps the branch is the exception: the journal names a branch that is there, so it is read before the
     round begins, and `taking` sees whether its PR is open (`0005-a-branch-is-named-once.md`, decision 6). A restart on a
     fresh branch and a task never begun read nothing.
   - The git remote's pass is one `git fetch` of the repository: its branches, and every refspec a step wants (a PR's
     `pull/<N>/head`), each fetched into a local ref of its own, `refs/vataga/fetched/<refspec>`. A step fetches nothing
     before its first write, except a target older than `TARGET_AGE` (below):
     - every git port method that takes `fetch` (`branches`, `sync_branch`, `worktree` and `prepare` through it,
       `checkout_detached`, `base_ahead`, `merge_base`, `contains`; `vataga/engine/adapters/git.py:98,132,152,190,203,
       219,249,401`) is called with `fetch=False`, whatever the caller passed (`run.py:613,620`, `merge_one`,
       `works_on.py:360`);
     - `checkout_commit` (`git.py:170-182`), which fetches its ref every time (`:176`), gains `fetch: bool = True`; with
       `False` it checks the commit against `refs/vataga/fetched/<fetch_ref>` instead of `FETCH_HEAD`;
     - the `merge_base` that takes the target into a task's branch wants a fetch at most 15 seconds old (`TARGET_AGE`,
       ADR 0018); with an older one the step fetches itself, the one fetch before its first write;
     - a step's own `git.fetch(*refs)` (`run.py:1019,1269,1341,1516`, `works_on.py:308`) is answered by the git
       source: done when a pass that began after the step wanted those refs has fetched them, else `NeedsFacts([Key("git",
       "fetch", refs)])`, and the refs join the next pass;
     - a call whose commit or branch the local refs do not hold raises `NeedsFacts([Key("git", "fetch", (<ref>,))])` the
       same way.
     - `exists(name)` (`ls-remote`, `works_on.py:107`, `branches.fresh_name`) is answered from the pass's
       `refs/remotes/<remote>/<name>`, else `NeedsFacts([Key("git", "fetch", ())])` when no pass has run yet.
     After the step's first write every call is made with the caller's `fetch`, and `exists` asks the remote. The pushes
     go through the git source; local git reads are never cached.
   - A pass runs every `sources.<adapter>.poll_interval` seconds (shipped 60), or every
     `sources.<adapter>.webhook_poll_interval` (shipped 900) for a repository whose webhook is on; an event that marks
     a list stale brings the next pass forward.
5. **The cache is an entry per read.**
   - Key: the port, the method and its arguments (`tracker.task(12)`, `host.pr_for_branch("feat/x")`,
     `tracker.queue()`). Value: the method's result. Kept with its ETag, `read_at` and `stale`.
   - An entry is stale when an event marked it, when a write of the engine touched it (the write's scopes,
     `writes/scopes.py:125-147`, name the task, the PR or the branch), or when it is older than
     `sources.<adapter>.max_age` (shipped 900) and no list read since answered it. A value that says it is not final
     (checks `pending` or `none`, a PR whose mergeable state is unknown) is stale after `sources.<adapter>.poll_interval`, and so is
     the head of a branch a task delivers into (its target), which moves while work goes on; a `push` webhook marks it
     stale at once.
   - A pass that reads a value that differs from the cached one writes a `changed` event for every task whose facts
     read that entry (the entry keeps the references that read it); one equal to it but wanted by a task writes `read`.
   - The cache is in the core's store (ADR 0015 decision 4); losing it costs one read of each entry.
6. **A step reads from the cache until its first write; after it, the source.**
   - The engine given to `run.step` has its tracker, its host and its git wrapped (`Cached`). Every read of the step
     before its first write (the facts read `run.read` at `run.py:2941`, `journal_target`, `flow_of`, and an action's
     reads before it writes, such as `merge_one`'s at `run.py:1307,1312` or `host_checks`' `checks(head)` at
     `run.py:1135`) is answered from the cache only; a missing or stale entry raises `NeedsFacts(keys)`.
   - `run.step` catches `NeedsFacts` wherever it is raised and returns `Outcome(Wait("waits for facts: <source>"),
     tokens=0)`; it writes nothing more. When it is raised after the step journalled a `started` entry (an action's
     start, `run.py:2729-2740`), that start stays open and the next step recovers it as today: an action whose recover
     finds nothing done runs again, since every port action looks before it acts (`run.py:7-9`). The keys are read by the
     source at once (a pass of only those keys, within the budget), and the task is ready again (`changed` or `read`).
   - A write method is sent to the source whole, the reads the adapter makes inside it included (`set_status`'s read
     before its write, `merge`'s check of the head, `github.py:379-391`, `:633-649`). The merge carries the PR's head it
     expects (`sha`), so a merge decided on a cached PR head that moved is refused by the host (`StaleHead`). The target's
     head `merge_one` reads for `require_up_to_date` (`run.py:1312`) is an entry at most 15 seconds old (`TARGET_AGE`,
     ADR 0018); an older one is read at the source by the step itself. A target that moves after that is not seen by this
     check (the host's own branch protection still applies).
   - After the step's first write, every read of the step is the check after its own write: it goes to the source, is
     spent from the budget and refreshes the cache, and never raises `NeedsFacts`. The first write is the first one the
     gate granted and sent (`writes.context.sent()`, set by `_Gate.write` after `Granted`, `writes/gate.py:141-157`); a
     write the ledger answered `Done`, `Held` or `Refused` sent nothing and does not count.
   - The repository's discovery pass (`find`, `daemon.py:322-339`) reads as a step before its first write: from the
     cache, and the stale keys go to the source before the pass runs again.
7. **A refusal for the rate makes the account busy; nobody sleeps.**
   - An adapter answers a 429 or its API's limit answer at once with its own error carrying `rate_limited_until`:
     `Retry-After`, else the reset the API gave, else now + 60 s. It never sleeps on it. The legacy daemon sees that
     error as today.
   - The account is busy until then: its meter refuses every request, and every call through `Cached` raises
     `RateLimited` with no request.
   - `RateLimited` and `NeedsFacts` are `BaseException`s raised by `Cached`, so every `except Exception` of a step or a
     pass around a port call (`works_on.py:197,446`, `ports.py:378,394`, `take.py:74`, `run.py:307,351,535`,
     `writes/verify.py:155`, and any added later) lets them through, with no edit of the handler.
   - The write gate wraps the adapter and `Cached` wraps the gate (`Cached(Gated(adapter))`). Every request made inside
     a gated write, the adapter's reads before its write (`close`'s `_issue`, `merge`'s `_pr`, `set_status`'s read,
     `github.py:225,382,634`) and the gate's own reads (`gate.py:79-81,164`) included, is metered as a write:
     `_Gate.write` marks the call `writing` (`writes.context`), and the meter takes its kind from it, not from the HTTP
     method.
   - The meter counts the requests that change something it let through for the current gated call
     (`writes.context.call_changes()`): a method other than `GET` that the transport does not send as a read (a GraphQL
     query is a `POST` with `reads=True`, `issues_transport.py:69-71,222-224`). A `RateLimited` raised by the meter before the call's first such request
     has written nothing, whatever it read: `_Gate.write`
     (`writes/gate.py:147-155`) settles the operation `failed` (`NOTHING_WRITTEN`) and lets it through, so the retry of
     the step admits the same write again. Raised later in the call (`split` posts the issue, then its link,
     `github.py:300-312`; `set_status` deletes, then posts, `:386-390`), part of the write may be done: the operation
     stays open, as a write whose outcome is unknown does today, and `recheck_writes` proves it before anything is
     written again. A 429 to a write is the adapter's error with `write="none"` or `"unknown"`, which the gate settles as
     today; `Cached`, outside the gate, then turns it into `RateLimited`.
   - `run.step` catches `RateLimited` wherever it is raised and returns `Outcome(Wait("source <name> busy until
     <HH:MM>"), retry_at=until)`. When it was raised after the journal was read (a `Ctx` exists) it journals the wait
     as today (`journal_waiting`, `run.py:2643-2661`); in `run.read`, before any `Ctx`, it writes nothing. The step has
     not failed and `failures` does not count it.
   - An account busy longer than `sources.notice_after` seconds (shipped 600) opens one inbox notice in journal 0 of
     each repository it serves, `source <name> busy until <HH:MM>`, updated when `until` moves and closed when the
     account has read again. A shorter busy is one log line.
8. **The code is the context `vataga/intake`** (ADR 0002): the cache, the sources, the budgets and the events of the
   outside world. The adapters of the trackers and hosts stay legacy code; `vataga/intake/adapters` wraps them. The
   plugin adapter's change (no sleep, `rate_limited_until`, `lists` and `answers` for its board, relations and
   membership, a meter) is a task of the plugin's own repository; its budget is a setting of the machine that runs
   it (`sources.<plugin>.budget`), from its API's documented limit.
9. **No screen changes.** Why a task waits is its `hold` (ADR 0015 decision 12); the long busy is a notice of the inbox,
   a state it already has. How much of each budget is spent is the metrics design that follows.

## Contract

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

`sources` is a table of tables keyed by adapter name, as `providers` is: a key not shipped is valid.

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `sources.<adapter>.budget.requests` | int ≥ 1 | github `4000`, forgejo `3000`; none for others | requests in one window, per account |
| `sources.<adapter>.budget.window` | int ≥ 1 | github `3600`, forgejo `3600` | seconds of the window |
| `sources.<adapter>.budget.writes_reserve` | int ≥ 0 | github `200`, forgejo `150` | requests of a window only writes may use |
| `sources.<adapter>.poll_interval` | int ≥ 10 | `60` (every adapter, `sources.default`) | seconds between passes of a source of a repository with no webhook |
| `sources.<adapter>.webhook_poll_interval` | int ≥ 60 | `900` (`sources.default`) | seconds between passes when the repository's webhook is on |
| `sources.<adapter>.max_age` | int ≥ 10 | `900` (`sources.default`) | seconds after which an entry no list answered is stale |
| `sources.notice_after` | int ≥ 0 | `600` | seconds an account is busy before the inbox notice |

`<adapter>` is the tracker or host name of `repositories.<r>.tracker` / `code_host` before its `:` (`github`,
`forgejo`, a plugin's name, `process`), or `git`. `sources.default.<key>` is read for an adapter that does not set the key.

### Store (`vataga/intake/adapters/store.py`, the core's `core.db`)

```sql
CREATE TABLE facts   (key TEXT PRIMARY KEY, source TEXT NOT NULL, value TEXT, etag TEXT, read_at REAL NOT NULL,
                      stale INTEGER NOT NULL DEFAULT 0, listed_at REAL);   -- key: JSON [port, method, args]; value: JSON
CREATE TABLE readers (key TEXT NOT NULL, reference TEXT NOT NULL, PRIMARY KEY (key, reference));
CREATE TABLE wanted  (key TEXT NOT NULL, reference TEXT NOT NULL, since REAL NOT NULL, PRIMARY KEY (key, reference));
CREATE TABLE spent   (account TEXT NOT NULL, at REAL NOT NULL);  -- one row per request, pruned past the window
CREATE TABLE busy    (account TEXT PRIMARY KEY, until REAL NOT NULL, since REAL NOT NULL, why TEXT NOT NULL);  -- "refused" | "full"
CREATE TABLE reserve (account TEXT PRIMARY KEY, remaining INTEGER NOT NULL, reset REAL NOT NULL, at REAL NOT NULL);
```

### Domain (`vataga/intake/domain`)

```python
@dataclass(frozen=True)
class Key:
    port: str                    # "tracker" | "host" | "git"
    method: str
    args: tuple

class RateLimited(BaseException):    # raised by `Cached` and the meter for a busy account; passes every `except Exception`
    def __init__(self, source: str, until: float): ...

class NeedsFacts(BaseException):     # a cached read of a missing or stale entry in the mode `facts`
    def __init__(self, source: str, keys: list[Key]): ...

@dataclass(frozen=True)
class Budget:
    requests: int
    window: int
    writes_reserve: int = 0
    def room(self, spent: list[float], kind: str, now: float) -> float: ...   # 0 when it may go now, else when it may

KINDS = ("write", "read")

def account_of(adapter: str, host: str, credentials: str) -> str: ...
def stale(read_at: float, listed_at: float | None, marked: bool, now: float, max_age: int) -> bool: ...
def until_of(status: int, headers: dict, now: float) -> float: ...   # Retry-After, reset, else now + 60
```

### Use cases (`vataga/intake/application`)

```python
def record_hook(store, repository: str, concerns, now: float) -> list[str]: ...   # marks stale; the references made ready
def plan_pass(store, source: str, lists: list[Key], now: float) -> list[Key]: ... # the lists, then the wanted stale keys
def apply_read(store, source: str, key: Key, value, etag: str | None, now: float,
               answered: dict[Key, object]) -> list[tuple[str, str]]: ...         # (reference, "changed" | "read")
def mark_written(store, source: str, scopes: list[str]) -> None: ...
def spend(store, account: str, budget: Budget | None, kind: str, now: float) -> None: ...
    # spent now, or RateLimited(until) with nothing sent: the account busy, refused or full (a read past the writes' reserve)
def note_reserve(store, account: str, remaining: int, reset: float, now: float) -> None: ...
def make_busy(store, account: str, until: float, now: float) -> None: ...
def facts_of(store, reference: str) -> dict | None: ...                           # what the API shows of a pulled task
```

### Ports (`vataga/engine/ports.py`, adapters)

```python
class Answers(Protocol):         # optional on a tracker or a host
    def lists(self) -> list[tuple[str, tuple]]: ...                 # list methods a pass calls besides the workflows'
    def answers(self, method: str, args: tuple, result) -> dict[tuple[str, tuple], object]: ...
                                                                     # the single reads a list read answers

class Metered(Protocol):         # optional on an adapter whose transport counts its own requests
    def set_meter(self, meter: Callable[[str, bool], None]) -> None: ...  # called with the HTTP method and `reads` before
                                                                     # each request; it takes the kind from
                                                                     # `writes.context.writing()`, counts `not reads and
                                                                     # method != "GET"` for the gated call, returns or
                                                                     # raises RateLimited; never waits
```

- `GitHubTracker`, `GitHubCodeHost`, `ForgejoTracker` and `ForgejoCodeHost` implement `answers` (what `Listed` holds
  today, and `queue`/`open_labelled` of `ForgejoTracker`, `forgejo.py:142,181`) and `set_meter`; `from_lists` and
  `Listed` go with the daemon's poll.
- `Transport.send` (`vataga/adapters/github/issues_transport.py:136`) calls `self.meter(method, reads)` before each request
  when a meter is set; its `GitHubError` for what `:52-57` classifies `rate_limited` carries `rate_limited_until`.
- The bridge (`bridge.py:26`) gains the error kind `rate_limited` with `until`; `TrackerProxy` and `HostProxy` raise
  their errors with `rate_limited_until` for it, and forward `lists` and `answers` when the adapter lists them at
  `hello`.

### The wrapped engine (`vataga/intake/adapters/cached.py`)

```python
class Cached:                    # wraps a Tracker, a CodeHost or a Git for one step or one pass
    def __init__(self, port, source, account: str, *, wrote: Callable[[], bool]): ...   # wrote(): the step made a write
    # a read before the step's first write: the cache, else NeedsFacts; after it: the source now (spent), the cache refreshed
    # a write: the source now (spent as "write"), then mark_written by its scopes
    # a local git read: passed through, never cached
    # any call: an error with `rate_limited_until` -> make_busy, then RateLimited; a busy account -> RateLimited, no request
```

`run.step` gives `Cached` `writes.context.sent` (whether the gate sent a write of this step) and catches `NeedsFacts` and
`RateLimited` around the whole step (decisions 6 and 7). The engine's ports are `Cached(Gated(adapter))`.

### Write gate (`vataga/engine/writes/gate.py`, `vataga/engine/writes/context.py`)

- `context.sent() -> bool`: a write of the current step was granted and sent; `context.mark_sent()` is called by
  `_Gate.write` before the call.
- `context.writing() -> bool`: true inside a gated call and the gate's own reads; `context.call_changes() -> int`: the
  requests the meter let through in the current gated call that were no read (`not reads and method != "GET"`).
- `_Gate.write` settles `failed` with `NOTHING_WRITTEN` on a `RateLimited` raised by the call while
  `call_changes() == 0`, leaves the operation open when it is above 0, and re-raises it in both cases.

### Git (`vataga/engine/ports.py` `Git`, `vataga/engine/adapters/git.py`)

- `checkout_commit(fetch_ref, commit, folder, fetch: bool = True)`; with `fetch=False` the commit is checked against
  `refs/vataga/fetched/<fetch_ref>`.
- The git source's pass: `git fetch <remote>` of the branches, then `git fetch <remote> +<ref>:refs/vataga/fetched/<ref>`
  for each wanted ref; the store's `facts` keeps `Key("git", "fetch", (<ref>,))` with the pass's time.
- `Cached` for git: before the step's first write, every method with `fetch` is called with `fetch=False`, `fetch(*refs)`
  is answered from those keys, and an unknown commit, branch or ref raises `NeedsFacts([Key("git", "fetch", refs)])`.

### Notice (journal 0)

```json
{"ask": "source busy", "account": "<account>", "until": 1797890000.0, "reason": "source <name> busy until 14:05", "options": ["seen"], "source": "intake"}
{"step": "source busy", "result": "read again", "account": "<account>", "source": "intake"}
```

## Consequences

- One request per thing per pass; a step costs no request until it writes.
- A task waits up to one pass for a stale fact (seconds with a webhook, at most `poll_interval` without).
- No source sleeps; a busy tracker plugin holds `rzd-pak` only.
- `pause_reads`, `from_lists`, `Listed`, `read_known`, `changed`, `discover` and the queue tree of `facts.json` go with
  the daemon's loop.
- A plugin that implements neither `answers` nor `set_meter` still works: its single reads are read one by one, each
  once per pass, and its budget counts port calls.
