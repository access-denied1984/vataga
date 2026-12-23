# 10. A role starts only after its rules context; a wait is a state

Status: accepted when the owner merges the pull request that adds this file.
The notice of decision 3 is replaced by `0024-a-service-that-does-not-answer-is-one-problem.md`: the tracker is one problem for all tasks.

## Context

ADR 0007 decisions 4 and 6 already require the prompt and rules action to wait for a tracker read, not to treat a read failure as a change. On `master`, `run_rules` already reads again and returns `Pending` on a tracker error. `trackers.parents` already treats `None` as no parent and stops at the first repeat. The rules prompt itself belongs to #1146: its current branch falls back to the task's own tag on an unreadable parent. Changing just that fallback to `InputUnavailable` in an earlier revision exposed a loop: `run_step` had already written an outer start; `role_run` caught the error before writing a detailed start; `role_recover` found no handle and the same step ran again. `only_waited` already suppresses consecutive duplicate outer starts of the rules action. `journal_waiting`, however, compares against the last wait for the node even across progress. #1120 separately owns the command line for role questions.

## Decision

1. A worker, fixer or reviewer that needs rules tags waits when the tracker cannot supply them. Do not run with a partial tag set. The answering role's rules part is paths and escalation only: it does not read the parent chain. Leave the existing task lookup for prompts without a task, disabled rules, and unrelated roles unchanged.
2. Preparing a role and launching it are different. The outer role step must not write a `started` entry before preparation. The detailed start with handle is still durable before the external start; its handle is a recovery key, not evidence that the agent received the call. An old handleless role start is closed as an aborted preparation; it is not a run or a role failure and cannot repeatedly enter recovery. Non-role start and recovery semantics are unchanged.
3. A tracker wait can outlast one poll. After ten minutes the owner sees one notice about the wait, not a question. `seen` dismisses it without stopping the task or resolving its wait. No notice reopens for the same period of waiting after acknowledgment; a resolved wait closes its notice. The task retries under the existing poll and backoff rules.

## Contract

### Reading rules

The existing tracker traversal is shared, not reimplemented in the pure rules module. The engine supplies the task numbers to `rules.own_tags`: for a task, its number and ancestors; for the rules action of an epic, the union produced by the current `numbers_of_rules` path over its members and their ancestors. The rules action performs its own fresh read, independently of any prompt read. It reports `changed` only after a successful read and a diff that violates the rules. `trackers.parents` keeps the optional `parent_of`, `None` and repeated-node behavior of ADR 0007.

A read needed for rules tags yields either the full set of tags or a wait; neither path uses partial tags on failure. The product contract is the journal's `waiting_for: tracker_read` and nonempty reason, with no false `changed` result and no role start before preparation. Carry that kind through the engine's `Pending.wait` metadata, not by parsing a reason string. The answering prompt says that changing the rules is never an answer and a question that needs it is the owner's; no tag resolution is necessary for that prompt.

### Starts and waiting (`vataga/engine/run.py`, reference journal)

- After preparation, a role uses the existing detailed `{"started": "<node>", "handle": "<handle>", "runs": "agent", ...}`. It is the only role start written. Keep the identity and masking checks and the existing recovery for a handle with unknown agent state. Close a legacy handleless start once with `{"aborted": "<node>", "reason": "role preparation did not launch", "source": "engine"}` and the same branch token if present. Continue normal scheduling on the next eligible step; this closure spends no run or failure round.
- A role or rules action held by a failed read writes `{"waiting": "<node>", "waiting_for": "tracker_read", "reason": "<read failure>", "source": "engine"}` plus the existing branch token when present. The journal supplies `at`. Both the writer and the notice watcher use the active wait for `(node, branch token)`: scan the current round backwards to the first wait or progress entry of that pair. A wait for a different input replaces the tracker wait; a wait for the tracker with a new reason starts a new period. Progress means a detailed role start with a handle, a step result or abort, or a whole-reference stop or end. A handleless outer start of a rules action does not by itself prove progress. If the scan finds no active matching wait, append a new wait row; if it finds the same tracker wait and reason, keep its original row. Keep the current guard for generic starts of non-role actions while they are waiting.

### Notice (`vataga/engine/daemon.py`, `vataga/engine/inbox.py`)

`repository_defaults.rules.wait_notice_after` (overridable by repository): integer seconds, minimum 60, shipped 600. Declare in `settings.SPEC`, `settings.schema.json` and `shipped/defaults.toml`. Other rules settings stay unchanged.

On every daemon tick after harvesting and dispatch, `Daemon.watch_rules_waits(now)` checks active tracker waits of locally served references. Use the wait row's `at` and the tick clock (notice due at `now >= at + wait_notice_after`). Use its zero-based index in the append-only reference journal to distinguish periods, including a renewed wait of the same node and reason. The token is `rules-wait:<journal-name>:<wait-index>` in repository journal 0, and the title identifies the full reference. Opening and automatic closing use the journal-0 step lock, re-reading its entries under the lock. Open once per token, including across daemon restarts; the presence of the original ask prevents reopening after `seen`. Do not touch another notice's token. Closing for a no-longer-active wait requires no tracker read beyond normal scheduling. Use the existing inbox listing and `see_notice` route for `seen`:

```json
{"asked":"demo#13 waits for the tracker","reason":"<read failure>","options":["seen"],"head":null,"token":"rules-wait:13:8","source":"daemon"}
{"step":"demo#13 waits for the tracker","result":"resolved","token":"rules-wait:13:8","source":"daemon"}
```

The inbox row is a notice (`kind: notice`, `ref: demo#0` for this example), not a role question. No new command, screen, or notice controls.

## Acceptance and rollout

- #1146 owns the amended example for an initially unreadable parent, an unreadable ancestor and a failure after the reviewer answered `go` but before the rules action reads again. The
  failure comes after the review: the reviewer reads the same parent chain (decision 1), so a parent that is unreadable
  before the review holds the reviewer, not the rules action. The checks for `None` and cycles exercise existing behavior; they are not `@target`. #1145's other settings and examples stay unchanged.
- The follow-up task builds the timed notice. It shows no notice before the threshold, one at the threshold, and none after `seen` for the same wait. Its implementation also checks cleanup when a wait resolves, a new wait, and deduplication across daemon restarts. It depends on #1146 for typed tracker waits.
- #1120 and ADR 0003 decision 8 are outside this change. The interim instructions still end under the conditions of ADR 0007 decision 9.
