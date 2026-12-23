# 18. The target is taken in once, and a review survives it

Status: accepted when the owner merges the pull request that adds this file. It changes one line of the scheme in
`0005-a-branch-is-named-once.md`, decision 1 of `0007-a-task-does-not-change-the-rules.md`, decisions 2 and 5 of
`0012-a-test-that-fails-on-the-base-is-not-the-tasks.md`, the contract "Outcome" of `0015-work-is-pulled-under-a-lease.md`
and decisions 4, 5 and 6 of `0016-a-source-reads-within-its-budget.md`.
Decisions 8 and 9 (a result with no edge) are changed by `0021-the-scheme-says-what-a-failure-does.md`.
Decisions 1, 3, 5 and 11 (when the branch is pushed, what is reviewed after a conflict) are changed by `0023-a-branch-is-pushed-after-its-review.md`.

## Context

Today a task follows its target all the time: whenever the target moved, the interrupt `redo` merges it into the task's
branch, and the review and the checks run again. In the journals of `vataga`, 16 to 22 December:

- `redo` fired 459 times. It threw away 254 reviews that said `go` and 122 green check runs.
- Those check runs took 61 hours, counted from the first start of `checks` after the review to the green result.
- The second review reads the same change: `git diff <base>...HEAD` is not altered by a clean merge of the target.

## Decision

1. **The target is taken in once, after the review and the rules and right before the checks.** A target that moves
   while the task is worked, reviewed or checked changes nothing.
   - `task`: worker, push, reviewer, rules, `merge base`, `push base`, checks.
   - `task local`: worker, reviewer, rules, `merge base`, checks.
   - A stacked task takes in its blocker's branch in the same way, and the target once the blocker is merged.
2. **It is taken in again only when the merge finds that the target has moved** (`behind`), or when the checks of a
   stacked task say `base moved`. Then the rules, the checks and QA run again, the worker and the review do not.
3. **A review counts for the task's change, not for the head.** The change is the commit where the task left its base and
   the last commit of its own work. A clean merge of the base made by the engine alters neither. All else needs a review:
   - a new commit, whoever made it, and a merge made by hand;
   - work of a blocker that the new base does not hold, because the blocker was closed or its branch was written anew.
     Today the work of a closed blocker can land with no review as part of the task;
   - a blocker merged by squash: one more review, since git cannot tell that its work is in the target.
4. **A merge is clean when git says so.** After the merge the engine asks git for the same merge again. It is clean when
   the two parents are the pushed head and a commit of the base, and the files are the ones git makes without a conflict.
   The engine writes this into its own entry; what a role writes does not count.
5. **A conflict goes to the worker and then to the review.** The limit of five conflicts stays. The limit
   `conflict: worker limit` goes: it asked the owner at once when the worker had run three times, for whatever reason, and
   about half of the delivered tasks reach that.
6. **A commit somebody else pushed on top is taken in and reviewed.** `push` moves the worktree forward to it. When both
   sides have new commits, `0020-a-branch-somebody-else-pushed-to.md` decides.
7. **Merges get no queue.** They run one at a time on a machine, as today, but the checks can still run twice: when
   another task or pull request lands while they run.
   - On 22 December, the busiest day, the target moved 40 times, half of them by tasks of the engine. Played through with
     its 20 delivered tasks and check runs of 8 to 15 minutes, there are 7 to 11 extra check runs.
   - To hold the target for one task from `merge base` to `merge` leaves 4 of them, delivers no sooner, and lets one task
     with red checks or a dead daemon hold the rest.
   - It is decided again when the engine's own merges cause more than one extra run per two delivered tasks over a week.
8. **Only what really moved counts as moved.** When a push of the merge is refused, the engine reads the target again. If
   it did not move, the result is `refused`, a question. Today it is `behind`, and the task goes round without an end.
9. **The code host gets 120 seconds to show a pushed head.** Until then "no checks" and an old head of the pull request
   are a wait, after that a question. The worker is not run for either.
10. **The core takes in and merges into a target read at most 15 seconds ago.** By the cache of ADR 0016 it could be 15
    minutes old at `merge base`, and the checks would run twice. "No checks" is read again after `poll_interval`, as
    `pending` is.
11. **The owner's yes on a merge counts for the change too**, so a target that moves while the owner thinks costs no second
    yes. Today it counts for the head, and `redo` takes the target in before the owner answers. A new commit, whoever made
    it, takes the yes away, and so does another base that lacks the commit the change starts from.

`epic`, `epic local` and `pr comments` keep `redo` and a yes per head. A begun round keeps its scheme until it is repinned.

## Contract

### Scheme (`vataga/shipped/defaults.toml`)

```toml
[workflows."task".nodes."close replaced PR"]     # `task local`: `branch`; in both also `setup`
next = "worker"                      # was "merge base"
[workflows."task".nodes.push]
per = ["change", "own_commit"]       # was ["commit"]
args = { fast_forward = true }       # decision 6; `take_in` once ADR 0020 is built
[workflows."task".nodes.reviewer]    # both workflows
per = ["change"]                     # was ["head"]
[workflows."task".nodes.rules]       # both workflows
next = "merge base"                  # was "checks gate"; `task local`: "checks"
[workflows."task".nodes."merge base"]
next = "push base"                   # was "worker"; `task local`: "checks"
[workflows."task".nodes."push base"]
kind = "action"
do = "push"
passes = ["ok"]
tags = ["publishes", "head_made"]
next = "checks gate"
[workflows."task".edges."push base: moved"]
from = "push base"
to = "push"
when = "result == 'moved' || result == 'changed'"
order = 1
[workflows."task".edges."checks: base moved"]    # both workflows
to = "merge base"                    # was "checks gate"; `task local`: "checks"
[workflows."task".nodes."owner yes on merge"]    # both workflows
per = ["change"]                     # was ["head"]
[workflows."task".nodes."yes gate"]  # both workflows; all that led to `owner yes on merge` leads here
kind = "xor"
next = "owner yes on merge"
[workflows."task".edges."yes gate: stands"]
from = "yes gate"
to = "merge gate"
when = "stands('owner yes on merge')"
```

Removed from both: `edges."merge base: resolved"` and the interrupts `redo`, `conflict: worker limit`,
`conflict: redo limit`, `conflict: redo worker limit`, `conflict: redo worker`.

### Journal

An entry of `merge base` that made a clean merge gains three commits in `data`: `clean_of` (the pushed head),
`base_commit` (the commit of the base taken in) and `fork` (where the head had left the base before). An entry of `push`
that took in a foreign commit has `taken: true`.

### Engine

```python
# ports.py
class Git(Protocol):
    def clean_merge(self, commit: str, first: str, second: str) -> bool: ...
        # `commit` has exactly these parents in this order, and the tree of `git merge-tree --write-tree first second`
class Facts:
    fork: str | None = None          # `git merge-base <base> <head>`, read when a `per` of the workflow names `change`

# per.py: pure, over the engine's own entries
PER["change"]       # "<fork>..<head>". While the head is a clean merge whose base_commit is the fork, both step back to
                    # that entry's fork and clean_of. A head the base already holds keeps the change recorded last.
PER["own_commit"]   # facts.commit without the clean merges on top; at_end = True, as `commit`
stands(node)        # a journal fact: the latest entry of `node`, also one the path was cut back past, passed and is not stale

# run.py
Pending.retry_at: float | None = None    # becomes Outcome.retry_at
def head_payload(ctx) -> str         # what a yes to a merge is bound to: `change` where the workflow reads it, else the head
APPEAR_WAIT = 120                    # decision 9: seconds after the engine's last push of this head
TARGET_AGE = 15                      # decision 10
```

- A call inside `with writes.context.at_most(TARGET_AGE)` that finds an older entry of `Cached` reads the source itself, as
  after the step's first write, and refreshes the entry. It never raises `NeedsFacts` for age: the way back to the step can
  take longer than 15 seconds. The read that ends the wait of `APPEAR_WAIT` is made so too. `merge_one` reads the
  target's head so; `git_merge_base` calls `merge_base` so, and its entry is the last fetch, `Key("git", "fetch", ())`.
- `sync_branch` is stopped by a changed tracked file, not by untracked ones (`.vataga/`), unless one is in the way.
- `push` says `not shown` when the pull request still shows an old head after `APPEAR_WAIT`. No edge leads from it.
- A push the remote rejects and a local ref git cannot write count as `moved` only when the ref differs from the one
  expected. Else the push is `refused`, and the local write fails with git's error.
- `pin.REGISTRY` is raised: `fork`, `change`, `own_commit` and `stands` are new facts.
- `scheme_check`: a cycle through `behind` or `changed` of a merge needs no limit, as one through `base moved`. With
  `fetch = false` over a remote base it can turn without end, as today: the merge sees a move that `merge base` does not.
- The pull request's text finds the review by `change`.

### Tasks

#1376 and #1377 first, then #1378; #1379 follows #1294. #1378 also waits for ADR 0019:
a target merged after the review must not meet files the worker left uncommitted. It updates `docs/engine-trackers.md`.

## Consequences

- Two tasks can be clean in text and wrong together: one renames a function, the other calls it by the old name. Only the
  checks on the merged head catch it. The second review of today did not look for it either.
- A conflict shows later, after the review, and costs a second review.
- A task whose target moves in each of its check runs is checked each time, and nobody is asked.
- Checks that fail on the target taken in, when the worker has used its rounds, are a question at once, as today.
- When the engine dies between the merge and its entry, nothing says that the merge was clean: one more review.
