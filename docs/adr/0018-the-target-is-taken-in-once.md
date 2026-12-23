# 18. The target is taken in once, and a review survives a clean merge of it

Status: accepted when the owner merges the pull request that adds this file. It changes decision 1 of
`0007-a-task-does-not-change-the-rules.md` (every new head goes through the review; what `rules` leads to), decisions 2
and 5 of `0012-a-test-that-fails-on-the-base-is-not-the-tasks.md` (`redo` is gone; `checks: base moved` leads to
`merge base`) and one line of the shipped scheme in `0005-a-branch-is-named-once.md` (what `close replaced PR` leads to).

## Context

The numbers are of the journals of `access-denied1984/vataga` on the owner's machine, 16 to 22 December.

- **A task follows its target all the time.** The interrupt `redo` of `task` (`vataga/shipped/defaults.toml`,
  `interrupts.redo`) merges the target whenever `base_ahead > 0`, at every step after the first `merge base`. It fired
  457 times.
- **Each such merge throws the work after it away.** The merge is a new commit, so `push` is stale (`per = ["commit"]`),
  the path is cut back to it (`interpret._stale`, `replay._cut`) and the review and the checks run again. 252 of the 457
  threw away a review with `go`, 122 threw away green checks (69 hours of check runs).
- **The second review reads the same change.** The reviewer is told to read `git diff <base>...HEAD`
  (`run.READS`). After a clean merge of the target that diff is still the task's own change.
- **The merge finds a moved target by itself.** `merge` answers `behind` when the target's head is not in the head it
  merges (`require_up_to_date`; `run.merge_one`, `run.host_push_merge`), under a lock of the target
  (`run.merge_lock`). The edge `merge: behind` leads to `merge base`, and `merge base` leads to `worker`. All 3 times it
  happened the worker was run for nothing.
- **A push costs a CI run.** Since 22 December the checks of `vataga` are the code host's (`checks_from = "codehost"`),
  and every push to a task's branch starts them. One run takes 7.5 minutes (median), 11 at the 90th percentile.
- **How often the target moves in that time.** After 133 of the 581 reviews with `go` (23%) the target moved within 10
  minutes; on 22 December, the busiest day, after 79 of 187 (42%). 82 of the 122 moves were tasks of the engine, 40 were
  other pull requests.
- **A stacked task's base is its blocker's branch** (ADR 0005, decision 2). A reviewer reads the task against that
  branch. If the blocker is closed without a merge, the task goes to the target and still holds the blocker's commits,
  which nobody reviewed as part of this task.

## Decision

1. **The target is taken in once, when the review and the rules passed, right before the checks.**
   - In `task` the order is: worker, push, reviewer, rules, `merge base`, `push base`, checks gate, checks. The node
     `merge base` moves there from its place before the worker. `push base` is a second node of the action `push`.
   - In `task local` it is: worker, reviewer, rules, `merge base`, checks.
   - The branch is still made from the target as it is when the round begins (the step `branch`).
   - The interrupts `redo`, `conflict: redo limit`, `conflict: redo worker limit` and `conflict: redo worker` go from
     both workflows. A target that moves while a task is worked, reviewed, checked or waits for the owner changes
     nothing.
   - The base is `facts.base`, as today. For a stacked task it is the blocker's branch.
2. **It is taken in again only when a step found that the head lacks it.** There are two such steps, and both lead to
   `merge base`:
   - `merge` or `merge locally` says `behind`;
   - `checks` of a stacked task says `base moved` (ADR 0012, decision 5).

   Then only `push base`, `rules` and what follows run again: the checks, and QA where the task has it. The worker is not
   run. A stacked task whose blocker is
   merged is moved onto the target at once (`retarget`, as today); its head lacks the blocker's merge commit, so the
   merge says `behind`.
3. **A review counts for the task's own work.** The *own head* of a head is what is left when the clean merges the
   engine made on top are taken off. The reviewer's `per` is `own_head` instead of `head`. So a clean merge of the target
   keeps the review, and any other new head needs one:
   - a commit of the worker;
   - a conflict the worker resolved;
   - a push by anybody else, also a merge of the target made by hand or with the code host's button.

   The owner's `accept` at `reviewer: round limit` is kept in the same way. `rules`, `checks` and `qa` stay
   `per = ["head"]`: they run on the head that will be merged.
4. **A merge is clean when git says so, not when a step says so.** After it merged the base, the action `merge base`
   asks git three things. Only when all three hold does it write `clean_of` into its journal entry:
   - the new commit has exactly two parents: the published head (`facts.head`) and a commit of the base;
   - its files are exactly what `git merge-tree` makes of these two parents without a conflict, so nothing was edited;
   - nothing the review did not see comes with it: the base has the same name as the base taken in before, or what the
     head held of the former base is in the new one. So the work of a blocker that was closed without a merge is
     reviewed with the task that holds it. A blocker merged by squash gives one more review.

   A question git cannot answer means "not clean". The own head is then read from the engine's own entries in the
   journal. No entry of a role counts, whatever its data say. When the engine died between the merge and its entry,
   nothing says the merge was clean, and the head is reviewed once more.
5. **A conflict goes to the worker and then to the review.** `merge base` leaves the merge unfinished and the interrupt
   `conflict` sends it to the worker, as today. The worker's commit is no clean merge, so `push` and the review run
   again. The limits stay (`conflict: limit`, `conflict: worker limit`).
6. **The owner's yes on merge holds as long as the review does.** Its `per` is `own_head`, and the yes is bound to the
   own head. A yes given before the target moved is not asked for again after a clean merge and green checks. What
   lands is the same: merging the approved head into the moved target makes the same files as merging the target into the
   head first. The code host is still told the exact head to merge, and that head has its own green checks. After any
   other new head the owner is asked again. In `epic` and `epic local` the owner is still asked per head.
7. **Merges get no queue.** Merges into one target already run one at a time on a machine (`run.merge_lock`), and
   `behind` catches the rest. What would save the repeated CI run is to hold the whole stretch from `merge base` to
   `merge` for one task. It is left out:
   - It saves little. By the numbers above about one task in four runs its CI twice, and a third of the moves are not
     the engine's tasks, so no queue of the engine would stop them.
   - It saves no time. With two tasks in parallel the second one would wait as long as its repeated run takes.
   - It costs a new state: a task with red checks, a question to the owner or a dead daemon would hold everyone else.

   The journals show when this changes: when `merge: behind` comes more than once per two delivered tasks over a week, it
   is decided again.
8. **The checks of a head just pushed are waited for.** Today a review runs between the push and the checks. Now the
   checks are asked seconds after `push base`, and a code host may show none yet. `none` is a question to the owner. So
   for `checks.appear_wait` seconds after the engine pushed a head, `none` is a wait. After that it is a question, as
   today.
9. **What stays as it is.**
   - `epic` and `epic local`: they keep `redo`. They have no review to lose. Neither is enabled on the owner's machine,
     and its journals hold no `redo` of an epic.
   - `pr comments`: it keeps `redo`. Its review and its checks are on the local commit before the push, so a merge there
     costs no CI run. The journals hold no `redo` of it either. A head it pushes to a task's branch is not in the task's
     journal, so the task reviews it.
   - `epic close`, `pr review`, `mention`, `finding` and `remainder` have no `redo`.
   - `merge: changed` still leads to `merge base`. A head somebody else pushed is then stale for the review.
   - A round that has begun keeps the scheme it began with (`pin`). Only new rounds, and rounds the owner repins, work
     in the new way.

## Contract

### Scheme (`vataga/shipped/defaults.toml`)

```toml
[workflows."task".nodes."close replaced PR"]
next = "worker"                      # was "merge base"; in `task local` the same change is on `branch`
[workflows."task".nodes.setup]
next = "worker"                      # was "merge base"; never taken, but the scheme check walks it (both workflows)
[workflows."task".nodes.push]
per = ["own_commit"]                 # was ["commit"]
[workflows."task".nodes.reviewer]
per = ["own_head"]                   # was ["head"] (both workflows)
[workflows."task".nodes.rules]
next = "merge base"                  # was "checks gate"; `task local`: was "checks"
[workflows."task".nodes."merge base"]
next = "push base"                   # was "worker"; `task local`: next = "checks"
[workflows."task".nodes."push base"]
kind = "action"
do = "push"
passes = ["ok"]
tags = ["publishes", "head_made"]
next = "checks gate"
[workflows."task".edges."push base: moved"]      # and "push base: changed", with result == 'changed'
from = "push base"
to = "worker"
when = "result == 'moved'"
order = 1
[workflows."task".edges."checks: base moved"]
to = "merge base"                    # was "checks gate"; `task local`: was "checks"
```

- Removed from both: `edges."merge base: resolved"`, `interrupts.redo`, `interrupts."conflict: redo limit"`,
  `interrupts."conflict: redo worker limit"`, `interrupts."conflict: redo worker"`.
- Unchanged: `merge: behind`, `merge: changed`, `merge locally: behind`, `merge locally: changed`, `conflict` and its
  two limits, `retarget`, `reviewer: round limit: accept` (to `rules`).

The owner's yes (decision 6), in both workflows:

```toml
[workflows."task".nodes."owner yes on merge"]
per = ["own_head"]                   # was ["head"]
[workflows."task".nodes."yes gate"]
kind = "xor"
next = "owner yes on merge"
[workflows."task".edges."yes gate: stands"]
from = "yes gate"
to = "merge gate"
when = "stands('owner yes on merge')"
order = 1
```

Everything that led to `owner yes on merge` leads to `yes gate`: the node `qa gate` and the edges `stands down: done`,
`qa: round limit: accept`, `qa: no scenario: accept`, `qa: invalid verdict: accept`.

### Journal

```json
{"step": "merge base", "result": "ok", "data": {"commit": "<HEAD>", "remote": "<head>", "folder": "...", "base": "develop", "clean_of": "<published head>"}}
```

`base` is always there. `clean_of` is there only for a clean merge (decision 4). The base taken in before is the last
`data.base` of the round: of `merge base`, else of the step `branch` (ADR 0005).

### Engine

```python
# ports.py
class Git(Protocol):
    def clean_merge(self, commit: str, first: str, second: str) -> bool: ...
        # `commit` has exactly the parents `first` and `second`, in this order, and its tree is the one
        # `git merge-tree --write-tree first second` gives with exit code 0; a local read (writes/scopes.READS)

# per.py: pure
def own(commit: str | None, journal: list[dict]) -> str | None: ...
    # follows data.commit -> data.clean_of over the entries with `source: engine` and no `role`, until a commit has none
PER["own_head"]      # own(facts.head, journal)
PER["own_commit"]    # own(facts.commit, journal), at_end = True as `commit`

# journal_facts.py
stands(node) -> bool     # the latest entry of `node`, also one the path was cut back past, passed and is not stale

# run.py
def head_payload(ctx) -> str: ...     # own_head: what the owner's yes on `merge` and `merge locally` is bound to
```

- `fact_registry` registers `own_head`, `own_commit` and `stands`; `pin.REGISTRY` is raised by each task that adds one.
- `per.recorded`: an entry written before `own_head` and `own_commit` existed is read by its `head` and its `per.commit`, so
  a round the owner repins keeps its review.
- `git_merge_base` finds the commit of the base it holds with `Git.fork_point(<base ref>, HEAD)`.
- `scheme_check.MOVED`: a cycle through `merge: behind`, `merge: changed` or their `merge locally` twins needs no node
  with a limit, as one through `checks: base moved` needs none. Each turn needs a real move of the target or the head.
- `pr_body.review_of(flow, entries, head)` finds the review by the own head, so the pull request of a merged-up head
  still shows its review.

### Settings

| Key | Layer | Type | Shipped |
|---|---|---|---|
| `checks.appear_wait` | repository | int >= 0, seconds; 0 turns it off | 120 |

It holds for `checks_from` `codehost` and `both`. The push is the last `ok` of a node tagged `publishes` whose
`data.commit` is the head. The step is journalled as waiting once, not at every poll (`run.WAITING_STARTS`).

### Tests

- `tests/product/real_git.py` is a world over a real git. The examples of this design run on it.
- The fake git of `tests/product/world.py` keeps what git keeps: after a push the worktree's commit is the remote head,
  and a push with nothing new pushes nothing. Without that a second push makes a new head out of nothing.
- The tests of `tests/engine/` that walk the shipped `task` and `task local` in the old order follow the new one.
- `tests/engine/` holds a test of `clean_merge` on a real repository: a clean merge, a merge with an edit, a resolved
  conflict, a fast-forward, the parents the other way round.

### Texts

`docs/engine-trackers.md` (the steps of the workflows, `task local`, `require_up_to_date`, the paragraph on `redo`) and
`docs/engine-settings.md` (`checks.appear_wait`).

## Consequences

- A task whose target did not move is pushed and checked once. One whose target moved during its work is reviewed once,
  and pushed and checked twice. Each move of the target during the checks costs one more check run, no review and no
  worker run.
- **Two tasks can be clean in text and wrong together.** One renames a function, the other adds a call of the old name:
  git merges them, and no review looks at the result. Only the checks on the merged head can catch it. A mistake no test
  covers lands. The repeated review of today reads the same diff, so it was no real guard, but it was one more look.
- A conflict shows later, after the review, and costs a second review. Before, some conflicts were met by the worker
  while it still worked.
- A round that keeps an old branch starts its worker on the old base.
- A task whose target moves in every one of its check runs is checked again each time and nobody is asked. Each time
  another delivery went through, so the whole moves on.
- The journal holds a second `rules`, `merge base` and `push base` after a merge of the target. The last two do nothing.
- With `merge_without_owner` a stacked task that is done before its blocker is still merged into the blocker's branch,
  as today (once since 16 December). That is a new head for the blocker, not made by its own engine step, and the blocker
  is reviewed again.
- With `require_up_to_date = false` a target that moved during the checks is not taken in at all, as that setting says.
