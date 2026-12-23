# 20. A branch somebody else pushed to is taken in

Status: accepted when the owner merges the pull request that adds this file. It replaces decision 6 of
`0018-the-target-is-taken-in-once.md` and the argument `fast_forward` of its contract, and corrects a consequence of
`0019-done-means-committed.md`: a push the server refuses for what a file holds is a question at once.
Decision 4 (a result with no edge) is changed by `0021-the-scheme-says-what-a-failure-does.md`.
Where `push` stands is changed by `0023-a-branch-is-pushed-after-its-review.md`.

## Context

`push` compares the remote branch with a head it read earlier. When they differ, or git refuses the push, it says `moved`
and the worker runs again. The worker cannot help: it does not push, and nobody tells it what happened.

From 16 to 23 December this result came 62 times in three tasks:

- **#966, 39 times.** For 6 of them the branch was gone from the remote. Then a commit was pushed from outside the engine on
  top of the engine's last one, and the head the engine expected stayed the old one for good.
- **#1139, 22 times.** The remote had a merge the worktree lacked, and the worktree a commit the remote lacked.
- **#1062, once.** Nobody else had pushed: the worker had reset its branch and lost the commits pushed before.

## Decision

1. **`push` takes in what the remote branch has, before it pushes.** It reads the remote branch now and does not compare it
   with an earlier head.
   - The remote has only what the worktree has: the push goes as today.
   - The remote is ahead: the worktree moves forward to it.
   - Both sides have new commits: the engine merges the remote branch into the worktree and pushes the merge.
   - The branch is gone from the remote: it is pushed again.
2. **A conflict goes to the role that writes the code.** The merge stays open in the worktree, and the role is told to keep
   both changes. This is the interrupt `conflict` of today, with its limit of five and its question to the owner.
3. **What was taken in is reviewed and checked** as any new commit. The owner's yes to a push does not cover it: where a push
   needs a yes, the owner is asked again.
4. **Commits taken out of the branch on one side only are a question.** The mark is the head the engine pushed last. A merge
   would bring back what was taken out, so the engine changes nothing and asks.
   - The worktree holds that head and the remote does not: somebody wrote the remote branch anew.
   - The remote holds it and the worktree does not: the worker took its pushed commits out.
   - Neither holds it: both follow the new history, and the task goes on. The owner puts one side on the other, and
     `retry` goes on from there.
5. **The engine never pushes over a commit it does not hold.** No push is forced, as today.
6. **It holds for `task`.** An epic moves forward to its remote branch at `merge base` already, and commits on both sides are a
   question there. `pr comments` keeps `push: moved` to the fixer: its branch belongs to a person, and every push there has
   the owner's yes, so it needs a decision of its own.

## Contract

```toml
[workflows."task".nodes.push]
args = { take_in = true }                    # instead of `fast_forward`
[workflows."task".edges."push: moved"]
to = "push"                                  # was "worker"
```

```python
class Git(Protocol):
    def take_in(self, folder: str, branch: str, last: str | None) -> tuple[str, str | None]: ...
        # fetches the remote branch; `last` is the head the engine pushed last, None before its first push
        # ("missing" | "current" | "forward" | "merged" | "conflict" | "rewritten" | "dropped", the remote head it read)
```

- `last` is `data.commit` of the latest entry `ok` of a step tagged `publishes`, after the last restart on a fresh branch.
- `push` with `take_in`, by the answer: `missing` and `current` push; `forward` is `ok` with `taken: true` and pushes nothing;
  `merged` pushes, or is `changed` where the owner's yes was to another commit; `conflict` aborts the step as a conflict at
  `merge base` does; `rewritten` and `dropped` are results with no edge, which makes each a question that names both heads.
- The push then expects the head `take_in` read. `moved` is left for a branch that moves between the two. It leads back to
  `push`, and each turn needs a new push of somebody else, so `scheme_check` asks no limit for it, as for `behind`.
- A push the remote refuses while its branch did not move is `refused`, as ADR 0018 decides, and a question.
- The prompt of an open merge names what is merged: the base, or the commits somebody else pushed to the branch.
- `expected_remote` stays for a `push` without `take_in`.

### Tasks

#1336, after #1378.

## Consequences

- Somebody can push to the branch of a task while it is worked, and nobody has to stop the engine.
- Two changes can be clean in text and wrong together. The review and the checks see them together.
- A person who rewrites the branch of a task is answered with a question, and so is a worker that rewrites it.
- When the branch of an open pull request is deleted, the code host closes the pull request. Pushing the branch again does not
  open it: the task meets a closed pull request as today.
