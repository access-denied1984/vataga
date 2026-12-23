# 9. A run says why it ended

Status: accepted when the owner merges the pull request that adds this file. It amends decision 4 of
`0004-work-survives-the-daemon.md` (a lost run is one cause among others) and builds on the result `failed` of #1114.
Its `inbox.open_ask_of` takes an argument `kind` from `0017-a-notice-of-a-repository-stands-on-its-own.md`.
Decisions 4 and 5 (where a step refused again and again ends) are changed by `0021-the-scheme-says-what-a-failure-does.md`.
Decision 5 and `run_failures.<kind>.notice` (the notice of a hold) are replaced by `0024-a-service-that-does-not-answer-is-one-problem.md`.

## Context

- **A provider's refusal reaches the owner as a failed role.** On the night of 18 to 19 December the owner's machine ran its
  roles on the free model `nous:upstage/solar-mini-4-5:free` (a Hermes profile on the Nous Portal), with the laptop model as
  the next one of the rule `local-fallback-all`. 37 role runs ended on `HTTP 429: You've reached this model's current
  fair-share rate limit`; in the morning the inbox held 31 questions of the workflow `finding` (`retry`, `stop`), each with
  `agent exited with code 1: Session: ...` as the only output shown. The laptop model's check was up and it was never
  tried. The reset time Hermes printed was a minute away (`Limit resets at 06:40 (in 1m)`). The machine's runtime still ran
  the command path of Hermes then; on `master` Hermes runs through its adapter over the gateway (#1039).
- **What an agent result says today.** An adapter agent's result is the adapter's `outcome.json` (`verdict`, `data`,
  `session`, `usage`), or, with none, `failed` with `adapter exited <code>` and the last 200 characters of `err.txt` and no
  session (`vataga/engine/adapter_agent.py:140-160`). The outcome has no field for why a run ended badly: each adapter puts
  its client's text into `data.errors` (`vataga/agents/claude.py:395-397`; `vataga/agents/codex.py:411-412`). The Hermes
  adapter takes `text` of a `message.complete` whose `outcome` is not `completed` as the error of the turn
  (`vataga/agents/hermes.py:332-339`). The engine also makes `failed` itself: a withheld result and an `AgentError`
  (`vataga/engine/run.py:2098-2105`).
- **What the clients say.** Hermes classifies every provider error (`agent/error_classifier.py` `FailoverReason`, 33
  reasons: `rate_limit`, `upstream_rate_limit`, `billing`, `overloaded`, `server_error`, `timeout`, `auth`,
  `auth_permanent`, `model_entitlement`, `context_overflow`, `payload_too_large`, ...). Its gateway's `message.complete` of
  a turn that ended in an error carries `status: "error"`, `error` (the provider's text) and `error_surface: {layer, code,
  retryable}` with `code` the `FailoverReason` and, when known, `resets_at` in epoch seconds
  (`tui_gateway/prompt_turn.py:1031-1039`, `:1104-1105`; `agent/error_surface.py:178-182`, `:237-251`); `text` is then a
  plain account written for a person (`prompt_turn.py:392-393`). The repository holds no recording of such a turn
  (`tests/agents/data/hermes_*.jsonl` record completed turns only). Before the payload is sent Hermes rewrites some codes
  (`agent/error_surface.py:178-233`): a Nous free plan's 429 is `free_plan_limit`; a window plan's limit is `usage_window`,
  with `resets_at`; a Nous free tier's refusal is `free_tier_<kind>` (`rate_limited`, `at_capacity`, `outage`, `refused`),
  and a free-tier rate limit carries no `resets_at` (`agent/turn_recovery.py:1340-1341`); an empty account is `billing` or
  `billing_unverified`, with no `resets_at`; an unclassified failure is `stream_drop` or `unknown`. Claude Code's stream has `rate_limit_event`
  (`claude.py:251`) and a `result` with `is_error`, `subtype` and the API error; Codex's `turn/completed` has an `error`
  object, of which the adapter reads the message (`codex.py:366-370`).
- **What the engine already has for a closed model.** A role's model is the first open one of its list after the model rules
  (`vataga/engine/providers.py:516-536`, `choose`); a closed one has a reason and may have a time it reopens (`Verdict`,
  `:254-259`); when none is open the step waits until the earliest reopening (`Wait`, `:270`). A model is closed today by a
  ban, by `lacks` (a capability the run needs, `:500-502`), by its tier, or by its provider's own verdict: a subscription's
  windows, a local endpoint's check, an api key's budget, a managed server's failed start for `retry_after` seconds
  (`:380-383`). Nothing closes a model because a run on it was refused.
- **What the engine does with a failed role.** #1114 (merged) lets every role node have an edge back to itself for the
  result `failed`, bounded by its round limit; #1137 (in work) gives every shipped workflow those edges. A run refused for a
  rate limit is `failed` like a run that left no result: with #1137 it runs again at once on the same model, is refused
  again, and spends the role's rounds until the owner gets `<role>: round limit`.
- **What the engine does with a lost run.** ADR 0004 decision 4 (#1124, not built yet): a run whose process is gone is
  recorded `aborted` with `lost`, run again at once, not counted as a failure, and `daemon.lost_limit` lost runs of one step in
  a row ask the owner `<step>: gave up`. Replay, `outcomes`, `rounds`, `model_use` and `report` read such an entry as any
  `aborted` (ADR 0004, Contract, Journal).
- **Notices.** Journal 0 of a repository holds the daemon's notices. The inbox lists every open ask of it, one per token
  (`vataga/engine/inbox.py:508-513`, `_daemon_notices` over `_open`, `:288-302`). The daemon finds its own notices with
  `open_ask` (`daemon.py:649`, `:660` update, `:780` GitHub rate limit, `:1592`, `:1624` idle), which gives the last `asked`
  entry and none after any `step` entry whatever its token (`inbox.py:277-286`); all of them have no token. A step whose role
  has no open model also notes `<role> waits for a pool: ...` once in its own journal (`run.py:1862-1880`, `model_wait`,
  through `note_once`, `:847-854`), and the inbox shows it as one item per task (`inbox.py:323-333`, `:580`); its `Pending`
  is journalled as `{waiting: <step>, waiting_for: "pool", pools, reason}` when the reason changes (`run.py:2494-2504`).

## Decision

1. **An adapter says why a run ended badly.** The outcome of a run that did not end with a valid result has
   `failure: {kind, scope, retry_after, stage, detail}`. `kind` is one of the engine's words:
   - `limit`: the provider refused for a quota, a rate or a spent plan with a known reset;
   - `unavailable`: the provider or the way to it did not answer or let the request through (5xx, overloaded, a timeout, a
     refused connection, a proxy or region wall);
   - `auth`: the key or the login was refused, or the account may not use the model or has no money left;
   - `too large`: the request does not fit the model (context overflow, 413);
   - `no result`: the model ended its turn without a valid result (today's `failed` of a role);
   - `client`: anything else, the client's own error included.

   `scope` is `model` or `provider` when the adapter knows which one refused, else absent. `retry_after` is the time, in
   epoch seconds, the client gave for the reopening, else absent. `stage` is `resume` when the client refused to resume the
   session it was given, before any turn; else absent. `detail` is the client's text, at most 500 characters. Each adapter
   maps its own client's signals (the table in the Contract); the engine never reads a client's text. An outcome with the
   verdict `failed` and no `failure` is `client`; a run with no outcome stays as ADR 0004 says (`lost` when it was killed,
   else `client` with the exit code). Every `failed` the engine makes itself carries `failure` too (`client`). The verdict
   stays `failed`: `failure` says why.
2. **What each kind does is a setting.** `run_failures.<kind>` holds:
   - `closes`: `provider`, `model` or `nothing`: what a run that ended so holds when the adapter gave no `scope`;
   - `lasts`: `time` (until `retry_after`, else `pause` seconds, `backoff` times longer for each further hold of the same
     key in a row, at most `pause_max`), `released` (until the owner releases it) or `step` (only the further starts of this
     step, until its next result);
   - `again`: `true` when the step runs again at once and the run is not a failure of the role; `false` when it is the result
     `failed`, routed by the scheme and counted in the round as #1114 says;
   - `resume`: `true` when the run that starts again resumes the refused run's session (decision 8);
   - `notice`: `held` (a notice only while a role has no open model, decision 5) or `always`.

   Shipped:

   | kind | closes | lasts | pause | backoff | pause_max | again | resume | notice |
   |---|---|---|---|---|---|---|---|---|
   | `limit` | `provider` | `time` | 600 | 2 | 3600 | true | true | held |
   | `unavailable` | `provider` | `time` | 120 | 2 | 1800 | true | true | held |
   | `auth` | `provider` | `released` | 0 | 1 | 0 | true | false | always |
   | `too large` | `model` | `step` | 0 | 1 | 0 | true | false | — |
   | `no result` | `nothing` | `time` | 0 | 1 | 0 | false | false | — |
   | `client` | `nothing` | `time` | 0 | 1 | 0 | false | false | — |
   | `lost` | `nothing` | `time` | 0 | 1 | 0 | true | true | — |

   The adapter's `scope` replaces `provider` or `model` only: `closes = "nothing"` holds nothing whatever the scope, and
   `lasts` is the kind's whatever the scope. A refusal of a run that started before the hold now in force on its key was
   written (two runs refused at once) keeps that hold: its `streak` does not grow, and only a later `retry_after` moves its
   `until`.
3. **A hold is a state of the engine.** `<state>/holds.json` keeps the holds with `lasts` `time` or `released`, keyed by
   `<provider>` or `<provider>:<model>` (schema in the Contract). `providers.status` closes a held model with the reason
   `held: <kind>: <reason>` and `reopens = until` (none for `released`), before its provider is read, as it does for a ban.
   `choose` then gives the next open model of the role, or `Wait` until the earliest reopening, as today. A hold with
   `lasts = "step"` is not in the file: the step keeps it in its journal (`aborted` with `held`) and passes every model so
   held since its last result to `choose` as `lacks`; when that leaves no model the step ends with the result `failed` with
   kind `too large`, routed and counted as #1114 says. A run on a model that ends with a valid result resets the `streak` of
   the holds on that model and its provider. `vataga engine providers` lists each hold with its reopening;
   `vataga engine providers release <provider>[:<model>]` removes it; the settings page shows it as the provider's reason
   (`held until 07:40: limit`).
4. **A run that ends for a cause outside the model is not a failure.** When `run_failures.<kind>.again` is true, the step's
   recover records an `aborted` entry with `cause` (shape in the Contract) and the daemon runs the step again at once: it
   chooses the model again, so it starts on the next open model or waits without a run. `failures()` does not count such an
   entry and #1114's round does not either. ADR 0004's lost entry gains `"cause": "lost"` and keeps `lost`.
   `daemon.lost_limit` counts every `aborted` entry with a `cause` of one step in a row: that many ask the owner
   `<step>: gave up`, with the last reason shown. Any other result of the step, or an answer of the owner, ends the row. A
   step that waits for a held model makes no `aborted` entry, so waiting does not count; only runs that start and are refused
   again do.
   Replay, `outcomes`, `rounds`, `model_use` and `report` read the entry as any `aborted`, as ADR 0004 says for `lost`.
5. **The owner hears of a hold only when it holds work back.** A hold of the kinds with `notice = "held"` gives one notice in
   journal 0 of each repository that has a begun step whose role has no open model while that hold closes one of its models:
   `held: <key>: <kind> until <time>`. Each notice has its own token, `hold:<key>`, so several stand at once beside the
   daemon's other notices: every writer of journal 0 finds its own notice by its token (`open_ask_of`); it closes by
   itself when the hold ends or no role waits on it. A step waits on a hold when its last entry is a `waiting` entry with
   `waiting_for: "pool"` whose `pools` name the hold's provider. A notice is opened once per hold (its `at`): after the owner
   answers `seen` on its token it is not opened again until a new hold of the key is written. A kind with `notice = "always"` (shipped: `auth`) gives its notice at
   once, in every repository whose roles list a model it closes, and keeps it until the owner releases the hold or answers
   `seen`. A hold asks no question of a task and gives no notice of a task: a step whose every closed model is closed by a
   hold notes no `waits for a pool` in its journal, as the hold's notice in journal 0 says it for all of them. A step refused
   again `daemon.lost_limit` times in a row still asks (decision 4). `notice` is read only for kinds whose hold is in
   `holds.json` (`lasts` `time` or `released`, `closes` not `nothing`); for the others it must be absent, else the load
   stops.
6. **The Hermes adapter maps the classification Hermes gives.** It reads `error_surface.code` and `error_surface.resets_at`
   of the `message.complete` of a failed turn and maps them by the table in the Contract; without `error_surface` it reads
   the HTTP status at the start of `error`; Hermes is not patched. The task records a failed turn of a stock Hermes against a
   fake provider that answers 429, 503 and 413, beside the existing recordings, and writes down which code a stock Hermes
   gives for a 429 of the Nous Portal's free models (the night's case). Claude's adapter maps its result's API error
   status and `rate_limit_event`; Codex's maps the error of `turn/completed`.
7. **The scope of a hold comes from the adapter.** A limit of one model (`upstream_rate_limit`) holds that model only; a
   subscription's window holds the provider. Without a scope the kind's `closes` decides; shipped `limit` closes the
   provider, so the same key is not tried again.
8. **The work of an interrupted run goes on.** When a step runs again after a kind with `resume = true` (shipped: `limit`,
   `unavailable`, `lost`) and the model it starts on runs through the same adapter as the interrupted run, the new run
   resumes that run's session (`RunSpec.resume`) with the prompt `run_failures.continue_prompt`, even on another model.
   The session is the outcome's `session`, else the one the adapter recorded in its state folder (`session` file, written
   when the client names the session, so a lost run has one too). Through another adapter, or with no session known, the
   run starts afresh. An outcome with `failure.stage = "resume"`, whatever its kind, holds nothing, is journalled as `aborted`
   with `stage` and makes the step start afresh: the next start does not resume after such an entry, and it does not count
   toward `daemon.lost_limit`.
9. **The scheme can read the kind.** The fact `data('<role>', 'failure')` is the kind of a run whose result is `failed`, so a
   workflow may route `no result` and `client` apart. The shipped workflows do not: both follow the edge `failed` of #1114.
10. **No new context.** The change is in legacy code (`adapter_agent.py`, `providers.py`, `run.py`, `daemon.py`, `inbox.py`,
    the three adapters, `agents/protocol.py`) that already holds the run, the choice of a model and the notices; the holds go
    in a legacy module beside `providers.py`.
11. **No screen changes but a reason.** The settings page's provider row gains the hold as its reason, a state the row
    already shows for a closed provider. No story is added.

## Contract

### Protocol (`vataga/agents/protocol.py`)

```python
FAILURE_KINDS = ("limit", "unavailable", "auth", "too large", "no result", "client")

@dataclass(frozen=True)
class Failure:
    kind: str                                   # one of FAILURE_KINDS
    scope: Literal["model", "provider"] | None = None
    retry_after: float | None = None            # epoch seconds
    stage: Literal["resume"] | None = None      # the client refused the session to resume, before any turn
    detail: str = ""                            # the client's text, at most 500 characters

SESSION_FILE = "session"                        # <home>/session: the client's session id, written as soon as it is known
```

`outcome.json` of a run whose verdict is `failed` may hold `"failure": {"kind", "scope", "retry_after", "stage",
"detail"}` (absent keys are None). The engine reads an unknown `kind` as `client`. `PROTOCOL` stays 1: both are additive.

### Mapping of the adapters

| Signal | kind | scope |
|---|---|---|
| Hermes `rate_limit` | `limit` | — |
| Hermes `upstream_rate_limit` | `limit` | `model` |
| Hermes `free_plan_limit`, `usage_window`, `free_tier_rate_limited` | `limit` | `provider` |
| Hermes `billing`, `billing_unverified`, `auth`, `auth_permanent`, `free_tier_refused` | `auth` | `provider` |
| Hermes `model_entitlement`, `model_not_found` | `auth` | `model` |
| Hermes `overloaded`, `server_error`, `timeout`, `stream_drop`, `free_tier_at_capacity`, `free_tier_outage`, `unknown` with a 5xx | `unavailable` | — |
| Hermes `upstream_blocked`, `region_blocked`, `provider_policy_blocked` | `unavailable` | `model` |
| Hermes `context_overflow`, `payload_too_large`, `long_context_tier` | `too large` | `model` |
| any other Hermes code | `client` | — |
| HTTP status in `error` without `error_surface`: 429 / 401 / 403 / 5xx / 413 | `limit` / `auth` / `unavailable` / `unavailable` / `too large` | — / — / `model` / — / — |
| Claude result API error 429 or a `rate_limit_event` with `status: rejected` | `limit` | `provider` |
| Claude result API error 401, 403 / 5xx, 529 / 413, `prompt is too long` | `auth` / `unavailable` / `too large` | — |
| Codex `turn/completed` error `usageLimitExceeded` / `unauthorized` / `httpConnectionFailed`, 5xx / `contextWindowExceeded` | `limit` / `auth` / `unavailable` / `too large` | `provider` / — / — / `model` |
| a turn that completed with no valid result after `result_retries` | `no result` | — |

`retry_after` is Hermes' `resets_at` (absent for `free_tier_rate_limited`, so the kind's `pause` applies), Claude's `resetsAt` of the rejecting `rate_limit_event`, Codex's `resetsAt` of the
spent window, else absent. The Codex names are those of `codex app-server`'s schema; the task checks them against the
installed client and records what it finds.

### Agent port (`vataga/engine/agent.py`)

```python
class AgentResult(TypedDict):
    verdict: str
    data: dict
    session: str | None       # the outcome's, else <home>/session
    usage: dict | None
    failure: dict | None      # {"kind", "scope", "retry_after", "stage", "detail"} when verdict is failed or lost; None otherwise
```

ADR 0004's lost result (`verdict: "lost"`) carries `failure: {"kind": "lost", "detail": "process gone" | "daemon gone"}`.
Every `Done("failed", data)` of a role the engine makes holds `data["failure"]` (the kind; `client` for a withheld result,
an `AgentError` or an invalid result).

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `run_failures.<kind>.closes` | `provider` \| `model` \| `nothing` | decision 2 | what a run that ended so holds when its adapter gave no scope |
| `run_failures.<kind>.lasts` | `time` \| `released` \| `step` | decision 2 | how long the hold lasts |
| `run_failures.<kind>.pause` | int ≥ 0 | decision 2 | seconds of a `time` hold without `retry_after` |
| `run_failures.<kind>.backoff` | number ≥ 1 | decision 2 | the factor of each further `time` hold of a key in a row |
| `run_failures.<kind>.pause_max` | int ≥ 0 | decision 2 | the longest `time` hold the backoff reaches |
| `run_failures.<kind>.again` | bool | decision 2 | the step runs again and the run is no failure |
| `run_failures.<kind>.resume` | bool | decision 2 | the run that starts again resumes the refused run's session |
| `run_failures.<kind>.notice` | `held` \| `always` | decision 2 | when the owner is told; only for a kind whose hold is in `holds.json` (decision 5) |
| `run_failures.continue_prompt` | str, placeholders `{kind}`, `{detail}` | "Your last turn was cut off ({kind}: {detail}). Go on from where you were; the task and its rules are as before." | the prompt of a resumed run |
| `daemon.lost_limit` (ADR 0004) | int ≥ 1 | `5` | now: `aborted` entries with a `cause` of one step in a row before `<step>: gave up` |

`<kind>` is one of `FAILURE_KINDS` and `lost`; another name stops the load. `closes = "nothing"` with `again = true` holds
nothing and only runs the step again (`lost`).

### Holds (`vataga/engine/holds.py`, a legacy module beside `providers.py`)

`<state>/holds.json`, written atomically under a lock as `providers.jsonl` is:

```json
{"nous": {"kind": "limit", "reason": "HTTP 429 ...", "until": "2026-12-19T07:40:00+00:00", "streak": 3,
          "handle": "c25b...", "at": "2026-12-19T07:00:00+00:00"},
 "nous:upstage/solar-mini-4-5:free": {"kind": "auth", "reason": "...", "until": null, "streak": 1, "handle": "...", "at": "..."}}
```

```python
HOLDS = "holds.json"

@dataclass(frozen=True)
class Hold:
    key: str                  # "<provider>" or "<provider>:<model>"
    kind: str
    reason: str
    until: datetime | None    # None: until the owner releases it
    streak: int
    handle: str | None
    at: datetime

def hold(state, loaded, model: str, failure: dict, handle: str, now_) -> Hold | None: ...
    # writes the hold `run_failures.<kind>` asks for (decisions 2, 3, 7); None when it holds nothing or `lasts = "step"`
def held(state, model: str, now_) -> Hold | None: ...     # the hold on the model or its provider still in force
def cleared(state, model: str) -> None: ...                # a valid result: the streaks of its holds are reset
def release(state, key: str) -> bool: ...                  # the owner's release; False when nothing was held
def all_holds(state, now_) -> list[Hold]: ...
```

`providers.status(..., held=None)`: `held(model)` closes a model as `held: <kind>: <reason>` with `reopens = until`.

### Runs (`vataga/engine/run.py`)

- `role_recover` reads `found["failure"]`: with `stage = "resume"` it journals `aborted` with `cause` and `stage` and holds
  nothing; else with `run_failures.<kind>.again` it calls `holds.hold`, journals the `aborted` entry with `cause` and
  returns `Aborted(reason, cause=kind, handle=...)`; else it returns `Done("failed", data)` with `data["failure"] = kind`.
  A result with a verdict of the role calls `holds.cleared(state, model)` before it is returned.
- `Aborted` gains `cause: str | None = None`; ADR 0004's `lost` stays as the reason of the cause `lost`.
- The start of a role reads the step's `aborted` entries since its last result (resume only when the last of them has a kind
  with `resume = true` and no `stage`): the models with `held` and `lasts = "step"`
  go to `choose` as `lacks`; when they are every model the role's list holds after its model rules, the start returns
  `Done("failed", {"failure": <that kind>, ...})` without calling `choose`; the last one with a `resume` kind gives `RunSpec.resume` (its session) and the prompt when the
  chosen model runs through the same adapter, unless the last `aborted` entry since the step's last result has `stage`.
- `model_wait` notes no `waits for a pool` notice in the task's journal when every closed model of `pick.reasons` is closed
  by a hold (`held:`); it still returns its `Pending` with `waiting_for: pool`.

### Daemon and inbox (`vataga/engine/daemon.py`, `vataga/engine/inbox.py`)

- `failures(entries, step)` skips an `aborted` entry with a `cause`. `again_in_a_row(entries, step) -> int` replaces
  ADR 0004's `lost_in_a_row`; it skips an entry with `stage`.
- `Daemon.watch_holds()` once per tick opens and closes the hold notices of each repository (decision 5): it reads
  `holds.all_holds` and, per repository, the references whose last entry is a `waiting` entry with `waiting_for: "pool"`;
  it opens a notice for a hold once per its `at`, and not again after an owner's entry on the token `hold:<key>`.
- `inbox.open_ask_of(entries, token="") -> dict | None`: the open ask of one token, from `_open`. Every writer of journal 0
  uses it instead of `open_ask`: the update notices (`daemon.py:649`, `:660`), the GitHub rate limit (`:780`), the idle
  notice (`:1592`, `:1624`) and the hold notices (token `hold:<key>`). `open_ask` stays for the journals of references.

### Journal

```json
{"aborted": "<node>", "cause": "limit", "reason": "<detail>", "handle": "<h>", "held": "nous", "until": "2026-12-19T07:40:00+00:00", "source": "engine", "token": "<t>"}
{"aborted": "<node>", "cause": "too large", "reason": "<detail>", "handle": "<h>", "held": "nous:upstage/solar-mini-4-5:free", "until": null, "source": "engine", "token": "<t>"}
{"aborted": "<node>", "cause": "lost", "lost": "process gone", "reason": "process gone", "handle": "<h>", "source": "engine", "token": "<t>"}
{"aborted": "<node>", "cause": "client", "stage": "resume", "reason": "<detail>", "handle": "<h>", "source": "engine", "token": "<t>"}
```

`held` and `until` are absent when nothing was held; `token` is there only for a branch's step, as in ADR 0004.

Journal 0 (a hold's notice and its end):

```json
{"asked": "held: nous: limit until 07:40", "options": {}, "head": null, "reason": "orchestrator of 3 tasks waits; laptop: down", "token": "hold:nous", "source": "daemon"}
{"step": "daemon", "result": "released", "token": "hold:nous", "source": "daemon"}
```

### Command line

```
vataga engine providers [--role ROLE] [--repository REPOSITORY]   # lists the holds too
vataga engine providers release <provider>[:<model>]                # removes a hold; exit 1 when none was held
```

## Consequences

- A rate limit moves the work to the next model of the role, or holds it with one notice; it asks no question of a task and
  spends no round unless runs keep being refused `daemon.lost_limit` times in a row.
- A role whose every model is held waits; with no model left that can open by itself (`auth`) the owner is told at once.
- An adapter that never fills `failure` behaves as today but for `client` in the journal.
- Until #1137 lands, a `failed` role goes to the owner as today; the kinds with `again` do not depend on it.
- The report counts the new `aborted` entries among the aborted steps.
