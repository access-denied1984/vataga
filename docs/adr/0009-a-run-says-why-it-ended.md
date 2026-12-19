# 9. A run says why it ended

Status: accepted when the owner merges the pull request that adds this file. It amends decision 4 of
`0004-work-survives-the-daemon.md` (a lost run is one cause among others) and builds on the result `failed` of #1114.

## Context

- **A provider's refusal reaches the owner as a failed role.** On the night of 18 to 19 December the owner's machine ran its
  roles on the free model `nous:upstage/solar-mini-4-5:free` (a Hermes profile on the Nous Portal), with the laptop model as
  the next one of the rule `local-fallback-all`. 37 role runs ended on `HTTP 429: You've reached this model's current
  fair-share rate limit`; in the morning the inbox held 31 questions of the workflow `finding` (`retry`, `stop`), each with
  `agent exited with code 1: Session: ...` as the only output shown. The laptop model's check was up and it was never
  tried. The reset time Hermes printed was a minute away (`Limit resets at 06:40 (in 1m)`).
- **What an agent result says today.** An adapter agent's result is the adapter's `outcome.json` (`verdict`, `data`,
  `session`, `usage`), or, with none, `failed` with `adapter exited <code>` and the last 200 characters of `err.txt`
  (`vataga/engine/adapter_agent.py:140-160`). The outcome has no field for why a run ended badly: each adapter puts its
  client's text into `data.errors` (`vataga/agents/claude.py:395-397`; `vataga/agents/codex.py:411-412`). The Hermes adapter
  takes the text of `message.complete` as the error of a turn that did not complete (`vataga/agents/hermes.py:337-339`).
- **What the clients say.** Hermes classifies every provider error (`agent/error_classifier.py` `FailoverReason`:
  `rate_limit`, `upstream_rate_limit`, `overloaded`, `server_error`, `timeout`, `auth`, `auth_permanent`, `billing`,
  `context_overflow`, `payload_too_large`, ...) and knows the cooldown deadline it prints as `Limit resets at HH:MM`. Its
  gateway's `message.complete` carries `status: "error"` and `error` (the provider's text, with its HTTP status) but
  `failure_reason` only for a billing wall (`tui_gateway/prompt_turn.py`); NousResearch/hermes-agent#135630 asks for it on
  every completion, and the owner asked there for `resets_at` too. Claude Code's stream has `rate_limit_event`
  (`claude.py:251`) and a `result` with `is_error`, `subtype` and the API error; Codex's `turn/completed` has an `error` object, of which
  the adapter reads the message (`codex.py:366-370`).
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
  a row ask the owner `<step>: gave up`.
- **One notice already exists for a held outside service.** When GitHub's remaining requests fall under
  `daemon.rate_reserve`, the daemon reads nothing and holds one notice in journal 0 until the reset, then closes it
  (`vataga/engine/daemon.py:771-791`, `pause_reads`).

## Decision

1. **An adapter says why a run ended badly.** The outcome of a run that did not end with a valid result has
   `failure: {kind, scope, retry_after, detail}`. `kind` is one of the engine's words:
   - `limit`: the provider refused for a quota or a rate (HTTP 429, a subscription window, a fair-share limit);
   - `unavailable`: the provider or the way to it did not answer (5xx, overloaded, a timeout, a refused connection);
   - `auth`: the key or the login was refused (401, 403 that is not a policy wall, an expired login);
   - `too large`: the request does not fit the model (context overflow, 413);
   - `no result`: the model ended its turn without a valid result (today's `failed` of a role);
   - `client`: anything else, the client's own error included.

   `scope` is `model` or `provider` when the adapter knows which one refused, else absent. `retry_after` is the time, in
   epoch seconds, the client gave for the reopening, else absent. `detail` is the client's text, at most 500 characters.
   Each adapter maps its own client's signals; the engine never reads a client's text. An outcome without `failure` and with
   the verdict `failed` is `client`; a run with no outcome stays as ADR 0004 says (`lost` when it was killed, else
   `client` with the exit code). The verdict stays `failed`: `failure` says why.
2. **What each kind does is a setting.** `run_failures.<kind>` holds:
   - `closes`: `provider`, `model` or `nothing`: what a run that ended so holds closed when the adapter gave no `scope`;
   - `pause`: seconds the hold lasts when the adapter gave no `retry_after`; `backoff`: the factor each further hold of the
     same provider or model in a row is longer by, up to `pause_max` seconds;
   - `again`: `true` when the step runs again at once and the run is not a failure of the role; `false` when it is the result
     `failed`, routed by the scheme and counted in the round as #1114 says;
   - `notice`: `held` (a notice only while a role has no open model, decision 5) or `always`.

   Shipped:

   | kind | closes | pause | backoff | pause_max | again | notice |
   |---|---|---|---|---|---|---|
   | `limit` | `provider` | 600 | 2 | 3600 | true | held |
   | `unavailable` | `provider` | 120 | 2 | 1800 | true | held |
   | `auth` | `provider` | 0 (until the owner releases it) | 1 | 0 | true | always |
   | `too large` | `model` | 0 (for this step only) | 1 | 0 | true | held |
   | `no result` | `nothing` | 0 | 1 | 0 | false | held |
   | `client` | `nothing` | 0 | 1 | 0 | false | held |

   `lost` is a kind too (decision 4); its row is `nothing`, `again = true`.
3. **A hold is a state of the engine.** `<state>/holds.json` keeps `{"<provider>" or "<provider>:<model>": {until, kind,
   reason, streak, handle, at}}`. `providers.status` closes a held model with the reason `held: <kind>: <reason>` and
   `reopens = until`, before its provider is read, as it does for a ban. `choose` then gives the next open model of the role,
   or `Wait` until the earliest reopening, as today. A hold with `pause = 0` and no `retry_after` has no `until`: an `auth`
   hold lasts until the owner releases it, a `too large` hold is not written to the file and closes the model for the next
   start of that step alone. A run that ends with a valid result on a held provider or model clears its `streak`.
   `vataga engine providers` shows each hold with its reopening; `vataga engine providers release <provider>[:<model>]`
   removes it; the settings page shows it on the provider (`held until 07:40: limit`).
4. **A run that ends for a cause outside the model is not a failure.** When `run_failures.<kind>.again` is true, the step's
   recover records `{"aborted": <node>, "cause": <kind>, "reason": ..., "handle": ...}` and the daemon runs the step again
   at once: it chooses the model again, so it starts on the next open model or waits. `failures()` does not count such an
   entry and #1114's round does not either. ADR 0004's lost entry becomes `{"aborted": <node>, "cause": "lost", "lost":
   "process gone" | "daemon gone", ...}`; `daemon.lost_limit` counts every entry with a `cause` whose `again` is true: that
   many of one step in a row ask the owner `<step>: gave up`, with the last reason shown. Any other result of the step, or
   an answer of the owner, ends the row.
5. **The owner hears of a hold only when it holds work back.** While a role of a begun step has no open model and at least
   one of its closed models is held, journal 0 of the repository holds one notice `models held: <role> waits until <time>`
   with the holds; it closes by itself when a model opens, as the GitHub rate-limit notice does. A kind with
   `notice = "always"` (shipped: `auth`) gives its notice `<provider>: held: <kind>` at once and keeps it until the owner
   releases the hold or answers `seen`. No question of a task is asked for a hold.
6. **The Hermes adapter maps the HTTP status it is given.** Until Hermes sends `failure_reason` on every `message.complete`
   (hermes-agent#135630), the adapter reads the status of the provider's error in `error`: 429 is `limit`, 401 and 403 are
   `auth`, 5xx and a timeout are `unavailable`, 413 and a context overflow are `too large`, anything else `client`. When the
   payload carries `failure_reason` (and `resets_at`), the adapter uses them first: `rate_limit` and `upstream_rate_limit`
   are `limit`, the latter with `scope = model`. Hermes is not patched. Claude's adapter maps its result's API error
   status and `rate_limit_event`; Codex's maps the error of `turn/completed`.
7. **The scope of a hold comes from the adapter.** A fair-share limit of one model (`upstream_rate_limit`) holds that model
   only; a subscription's window holds the provider. Without a scope the kind's `closes` decides; shipped `limit` closes the
   provider, so the same key is not tried again.
8. **The work of an interrupted run goes on.** When a step runs again after a kind with `again = true` and the model it
   starts on runs through the same adapter as the interrupted run, the new run resumes that run's session (`RunSpec.resume`)
   with the prompt `continue_prompt` (shipped: "Your last turn was cut off by <kind>: <detail>. Go on from where you were;
   the task and its rules are as before."), even on another model. Through another adapter, the run starts afresh. A resume
   the client refuses (`client`) starts afresh once.
9. **The scheme can read the kind.** The fact `data('<role>', 'failure')` is the kind of a run whose result is `failed`, so a
   workflow may route `no result` and `client` apart. The shipped workflows do not: both follow the edge `failed` of #1114.
10. **No new context.** The change is in legacy code (`adapter_agent.py`, `providers.py`, `run.py`, `daemon.py`, the three
    adapters, `agents/protocol.py`) that already holds the run, the choice of a model and the notices.
11. **No screen changes but a line.** The settings page's provider row gains the hold as a reason, a state the row already
    shows for a closed provider. No story is added.

## Contract

### Protocol (`vataga/agents/protocol.py`)

```python
FAILURE_KINDS = ("limit", "unavailable", "auth", "too large", "no result", "client")

@dataclass(frozen=True)
class Failure:
    kind: str                         # one of FAILURE_KINDS
    scope: Literal["model", "provider"] | None = None
    retry_after: float | None = None  # epoch seconds
    detail: str = ""                  # the client's text, at most 500 characters
```

`outcome.json` of a run whose verdict is `failed` may hold `"failure": {"kind", "scope", "retry_after", "detail"}`. The
engine reads an unknown `kind` as `client`. `PROTOCOL` stays 1: the field is additive.

### Agent port (`vataga/engine/agent.py`)

```python
class AgentResult(TypedDict):
    verdict: str
    data: dict
    session: str | None
    usage: dict | None
    failure: dict | None      # {"kind", "scope", "retry_after", "detail"} when verdict is failed (or lost); None otherwise
```

ADR 0004's lost result (`verdict: "lost"`) carries `failure: {"kind": "lost", "detail": "process gone" | "daemon gone"}`.

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `run_failures.<kind>.closes` | `provider` \| `model` \| `nothing` | decision 2 | what a run that ended so holds when its adapter gave no scope |
| `run_failures.<kind>.pause` | int ≥ 0 | decision 2 | seconds of the hold without `retry_after`; 0: until released (`provider`) or this step only (`model`) |
| `run_failures.<kind>.backoff` | number ≥ 1 | decision 2 | the factor of each further hold in a row |
| `run_failures.<kind>.pause_max` | int ≥ 0 | decision 2 | the longest hold the backoff reaches |
| `run_failures.<kind>.again` | bool | decision 2 | the step runs again and the run is no failure |
| `run_failures.<kind>.notice` | `held` \| `always` | decision 2 | when the owner is told |
| `run_failures.continue_prompt` | str, placeholders `{kind}`, `{detail}` | decision 8 | the prompt of a resumed run |
| `daemon.lost_limit` (ADR 0004) | int ≥ 1 | `5` | now: entries with an `again` cause of one step in a row before `<step>: gave up` |

`<kind>` is one of `FAILURE_KINDS` and `lost`; another name stops the load.

### Holds (`vataga/engine/holds.py`, new legacy module beside `providers.py`)

```python
HOLDS = "holds.json"

@dataclass(frozen=True)
class Hold:
    key: str                  # "<provider>" or "<provider>:<model>"
    kind: str
    reason: str
    until: datetime | None    # None: until the owner releases it
    streak: int
    handle: str | None        # the run that was refused
    at: datetime

def hold(state, loaded, model: str, failure: dict, handle: str, now_) -> Hold | None: ...
    # writes the hold `run_failures.<kind>` asks for (decision 2, 3, 7); None when it closes nothing or this step only
def held(state, model: str, now_) -> Hold | None: ...     # the hold on the model or its provider still in force
def cleared(state, model: str) -> None: ...                # a valid result: the streak of its hold is reset
def release(state, key: str) -> bool: ...                  # the owner's release; False when nothing was held
def all_holds(state, now_) -> list[Hold]: ...
```

`providers.status(..., held=None)`: `held(model)` closes a model as `held: <kind>: <reason>` with `reopens = until`.

### Runs (`vataga/engine/run.py`)

- `role_recover` reads `found["failure"]`: with `run_failures.<kind>.again` it calls `holds.hold`, journals the `aborted`
  entry with `cause` and returns `Aborted(reason, cause=kind, handle=...)`; else it returns `Done("failed", data)` with
  `data["failure"] = kind`, as today.
- `Aborted` gains `cause: str | None = None`; ADR 0004's `lost` is kept as the reason of the cause `lost`.
- The step that starts a role after an `aborted` entry with a cause whose `again` is true sets `RunSpec.resume` to that run's
  session when the chosen model runs through the same adapter, and its prompt to `run_failures.continue_prompt`.
- A `too large` cause passes its model to the next `choose` of that step as `lacks` (closed: `held: too large`).

### Daemon (`vataga/engine/daemon.py`)

- `failures(entries, step)` skips an `aborted` entry with a `cause`. `again_in_a_row(entries, step) -> int` replaces
  ADR 0004's `lost_in_a_row`.
- `Daemon.watch_holds()` once per tick: opens, moves or closes the notice `models held` of each repository (decision 5) and
  the `always` notices.

### Journal

```json
{"aborted": "<node>", "cause": "limit", "reason": "<detail>", "handle": "<h>", "held": "nous", "until": "2026-12-19T06:50:00+00:00", "source": "engine", "token": "<t>"}
{"aborted": "<node>", "cause": "lost", "lost": "process gone", "reason": "process gone", "handle": "<h>", "source": "engine", "token": "<t>"}
{"asked": "models held: orchestrator waits until 07:40", "options": {}, "head": null, "reason": "nous: limit (HTTP 429), laptop: down", "source": "daemon"}
{"step": "daemon", "result": "resumed", "source": "daemon"}
```

### Command line

```
vataga engine providers [--role ROLE] [--repository REPOSITORY]   # lists the holds too
vataga engine providers release <provider>[:<model>]                # removes a hold; exit 1 when none was held
```

## Consequences

- A rate limit moves the work to the next model of the role, or holds it with one notice; it asks no question of a task and
  spends no round.
- A role whose every model is held waits; with no model left that can open by itself (`auth`) the owner is told at once.
- A step held again and again still reaches the owner, at `daemon.lost_limit`.
- An adapter that never fills `failure` behaves as today but for `client` in the journal.
- Until #1137 lands, a `failed` role goes to the owner as today; this design's kinds with `again` do not depend on it.
