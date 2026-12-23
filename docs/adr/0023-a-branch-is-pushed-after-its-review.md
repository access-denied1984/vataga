# 23. A branch is pushed after its review

Status: accepted when the owner merges the pull request that adds this file. It changes decisions 1, 3, 5 and 11 of
`0018-the-target-is-taken-in-once.md`, a reason in decision 3 of `0019-done-means-committed.md` (the push no longer comes
before the review), where `push` stands in `0020-a-branch-somebody-else-pushed-to.md`, where `step tests` leads in decision 2 of
`0013-a-task-is-worked-step-by-step-when-it-carries-a-plan.md`, and what a stop leaves of a branch in decision 5 of
`0005-a-branch-is-named-once.md`.

## Context

- In `task` the branch is pushed before the review. The reviewer does not need it: it reads the worktree. `task local` has
  no push and reviews the same way.
- From 21 to 23 December 118 of 603 reviews after a push said `no_go`. Their code was public already, and a run of the CI was
  started for it. The early push saves the time of one review, 30 seconds in the median.
- A conflict with the target sends the whole task to review again, though only the resolution is new.

## Decision

1. **A branch is pushed once its review and rules passed and the target is taken in.** The order of `task` is: worker,
   reviewer, rules, `merge base`, push, checks, pull request, merge. Until then the commits are on the machine only.
2. **The head of a task is its local commit, before and after the push.** When the remote branch is not what the engine pushed
   last, `push` runs again and takes in what is there (ADR 0020). A commit of somebody else is reviewed once it is in the worktree.
3. **After a conflict only its resolution is reviewed.** The review of the task's own change stays.
   - The reviewer gets the difference between the merge git makes by itself, conflict markers included, and what the worker
     committed, and the list of conflicts git names. It answers whether a change of either side was lost.
   - Whatever else the worker changed in that run is in the difference too.
   - `no_go` goes back to the worker. What it then commits belongs to the same resolution, and the task is not reviewed again.
4. **Whether a resolution is reviewed is said by the scheme.** The shipped `task` and `task local` review it. A repository that
   does not want it changes the condition of one edge.
5. **The owner's yes on a merge counts for the change and its resolutions.** A clean merge keeps it, a resolution asks again.
6. **A stop keeps the work.** A round that ends undelivered keeps its local branch while the remote lacks a commit of it; only the
   worktree goes. A restart that keeps the branch starts from it.
7. **It holds for `task`; decisions 3 to 5 for `task local` too.** Epics and `pr comments` stay as they are.

## Contract

```toml
[workflows."task".nodes.worker]
next = "review gate"                             # was "push"; the node `push` before the review goes
[workflows."task".nodes."step tests"]            # a planned task: its last step leads where the worker does
next = "review gate"
[workflows."task".nodes."review gate"]           # both workflows
kind = "xor"
next = "reviewer"
[workflows."task".edges."review gate: stands"]
from = "review gate"
to = "rules"
when = "stands('reviewer')"
[workflows."task".nodes."merge base"]            # both workflows
next = "resolution gate"
[workflows."task".nodes."resolution gate"]
kind = "xor"
next = "push"                                    # `task local`: "checks"
[workflows."task".edges."resolution gate: review"]
from = "resolution gate"
to = "conflict review"
when = "resolution != '' && !stands('conflict review')"     # "false": straight to the checks
[workflows."task".nodes."conflict review"]
kind = "role"
role = "reviewer"
per = ["resolution"]
on_limit = "base conflict: round limit"
next = "push"                                    # `task local`: "checks"; `no_go` leads to `worker`
[workflows."task".nodes.push]                    # takes the place of `push base`
per = ["change", "resolution", "remote_head"]
next = "checks gate"
[workflows."task".nodes."owner yes on merge"]
per = ["change", "resolution"]
```

- `Facts.head` is the commit of the local branch where there is one, else the head of the remote branch. The new `Facts.remote_head`
  is the head of the remote branch, None with none; `per` holds `ok` of `push` valid while it is the head pushed. `rules` and the
  reviewer read without a fetch from the code host; `checks` are asked for a pushed head only.
- `scheme_check` refuses a workflow that has a node tagged `publishes` and a path to it from a role that writes code which passes no
  node tagged `pr_review`, where the workflow has one. An edge guarded by `stands(<that node>)` counts as passing it.
- A resolution is what every run makes of an open merge of the base, from the abort at `merge base` until `conflict review` says
  `go` or, where the scheme does not review it, until the task goes on past `resolution gate`: runs sent by `conflict`, by its `no_go`, by "one more round" and after `not committed`. The engine writes
  `data.resolution = {"of": <head before the merge>, "base_commit": <commit taken in>, "fork": <as in clean_of>, "commit": <head now>}`;
  `of` stays the first one after a `no_go`. What a role writes does not count.
- `PER["change"]` steps back over a resolution as over a clean merge. `PER["resolution"]` is `<of>..<commit>` of the resolutions in the
  head, `""` with none; a head the base holds already keeps the value recorded last, as `change` does. It is a journal fact in a
  condition. A merge a git hook altered is a resolution as well. A merge of somebody else's commits is none: it gets the full review.
- The tree git makes is the first line of `git merge-tree --write-tree <of> <base_commit>`. The reviewer is given
  `git diff <tree> <commit>` and the messages of `git merge-tree --messages`: a file one side deleted, a binary file and two renames
  show only there.
- A commit that `push` takes in from somebody else (ADR 0020) changes `change`: it goes to the full review, then to the checks.

## Consequences

- One push and one run of the CI fewer for each task, and no run for code a review refuses.
- Where the review of a resolution is switched off, nobody reads what the worker did in that run; only the checks do.
- After the owner's `no` the text of the open pull request shows the new run before its review; its commits are not there yet.
- The order of the tasks is #1336, this order of the push, the review of a resolution.
- Until its review a task's work is lost with the machine. Another machine can go on only from what was pushed.
- The worker's edits after a `no_go` of the resolution are read by the reviewer of the resolution, not by a full review.
- The CI still runs twice for one commit, for the branch and for its pull request. That is a setting of `pr.yml`, not of this ADR.
