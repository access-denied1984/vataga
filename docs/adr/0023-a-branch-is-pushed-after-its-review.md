# 23. A branch is pushed after its review

Status: accepted when the owner merges the pull request that adds this file. It changes decisions 1, 3, 5 and 11 of
`0018-the-target-is-taken-in-once.md`, a reason in decision 3 of `0019-done-means-committed.md` (the push no longer comes
before the review) and where `push` stands in `0020-a-branch-somebody-else-pushed-to.md`.

## Context

- In `task` the branch is pushed before the review. The reviewer does not need it: it reads the worktree. `task local` has
  no push and reviews the same way.
- From 21 to 23 December 118 of 603 reviews after a push said `no_go`. Their code was public already, and a run of the CI was
  started for it. The early push saves the time of one review, 30 seconds in the median.
- A conflict with the target sends the whole task to review again, though only the resolution is new.

## Decision

1. **A branch is pushed once its review and rules passed and the target is taken in.** The order of `task` is: worker,
   reviewer, rules, `merge base`, push, checks, pull request, merge. Until then the commits are on the machine only.
2. **Until the push the head of a task is its local commit.** After it, a commit somebody else pushed on top is seen as today.
3. **After a conflict only its resolution is reviewed.** The review of the task's own change stays.
   - The reviewer gets the difference between the merge git makes by itself, conflict markers included, and what the worker
     committed. It answers whether a change of either side was lost.
   - Whatever else the worker changed in that run is in the difference too.
   - `no_go` goes back to the worker. What it then commits belongs to the same resolution.
4. **Whether a resolution is reviewed is said by the scheme.** The shipped `task` and `task local` review it. A repository that
   does not want it changes the condition of one edge.
5. **The owner's yes on a merge counts for the change and its resolutions.** A clean merge keeps it, a resolution asks again.
6. **It holds for `task`; decisions 3 to 5 for `task local` too.** Epics and `pr comments` stay as they are.

## Contract

```toml
[workflows."task".nodes.worker]
next = "reviewer"                                # was "push"; the node `push` before the review goes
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
next = "checks gate"
[workflows."task".nodes."owner yes on merge"]
per = ["change", "resolution"]
```

- `Facts.head` is the head of the remote branch when that holds the local commit, or when there is no local branch. Else it is
  the local commit. `rules` and the reviewer read it without a fetch from the code host; `checks` are asked for a pushed head only.
- The engine writes the entry of a resolution when a run sent by `conflict`, or by a `no_go` of `conflict review`, ends:
  `data.resolution = {"of": <head before>, "base_commit": <commit taken in>, "fork": <as in clean_of>, "commit": <head now>}`.
  What a role writes does not count.
- `PER["change"]` steps back over a resolution as over a clean merge. `PER["resolution"]` is `<of>..<commit>` of the
  resolutions in the head, `""` with none. A merge a git hook altered is a resolution as well.
- The difference is `git diff $(git merge-tree --write-tree <of> <base_commit>) <commit>`.
- A commit that `push` takes in from somebody else (ADR 0020) changes `change`: it goes to the full review, then to the checks.

## Consequences

- One push and one run of the CI fewer for each task, and no run for code a review refuses.
- Until its review a task's work is lost with the machine. Another machine can go on only from what was pushed.
- The worker's edits after a `no_go` of the resolution are read by the reviewer of the resolution, not by a full review.
- The CI still runs twice for one commit, for the branch and for its pull request. That is a setting of `pr.yml`, not of this ADR.
