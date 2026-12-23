# 19. Done means committed

Status: accepted when the owner merges the pull request that adds this file. It changes how the work of a run is kept
(`Git.keep_work`, `kept_message`, the entry `kept`) in `0004-work-survives-the-daemon.md`, and what counts as a try of a
step in `0013-a-task-is-worked-step-by-step-when-it-carries-a-plan.md`.
The order in decision 3 (the push before the review) is changed by `0023-a-branch-is-pushed-after-its-review.md`.

## Context

- **A role can say `done` with its work in no commit.** Every step after it reads commits, and the engine does not look at
  the files that are left (`run.role_recover`).
- **The work can be lost.** Shown on real git: the worker fixes what a review found and does not commit it. The next review
  reads the old head and says `go`, the task is merged, and `cleanup` deletes the worktree with the fix.
- **The owner is asked instead.** When the target moves, git refuses to merge it over the files, and after three tries the
  owner gets `merge base: gave up`. In #1280 the worker had said `done`, in #1043 and #1173 `failed`, in #764 `ask_owner`.
- **It is rare, and the worker knows.** Of 751 `done` in two repositories from 16 to 22 December, at least 4 left work in
  no commit (#1122, #1259, #1280, #1294). All four summaries said so.
- **"No new commit" is no sign of it.** 336 of those 751 made none, because the work was in the branch already. An empty
  branch stays as the owner decided on 22 December (#1335).

## Decision

1. **A `done` counts only when everything is in a commit.** When a role that writes code hands its work over (a verdict of
   `roles.<r>.passes`), the engine lists the files that are in no commit: changed, deleted, staged and new ones.
   - Ignored files and `.vataga/` do not count. A new file a tool made does: only the role can tell it from work.
   - What the run left running is stopped first, so that nothing writes after the look.
   - A run with no new commit is `done` as today.
2. **The role is run again once.** The result is `not committed` instead of `done`. The next run is told the files and what
   the run before said. It is a new session: the files are in the folder. It spends no round, because 420 of 718 `done`
   outside conflicts came when the worker had used its rounds already, and a counted run would ask the owner.
   In a planned task it is no try of the step either (ADR 0013).
3. **After that the engine takes the `done` and puts the files away itself.**
   - Changes of tracked files and what the role staged with `git add` are committed on the branch.
   - Other new files never get into the branch: the repository may be public, and the push comes before the review. They go
     into a local ref, `refs/vataga/left/<handle>`, and out of the worktree. The engine never pushes that ref.
   - The review and the next run of the role are told the commit, the names of the new files and the ref. When the change
     needs such a file, the review says `no_go` and the role commits it.
   - It is done at once, with no second run, after a run for a conflict (it has no way back) and in a scheme with no edge
     for the result (a round begun before this rule, a workflow of a repository's own).
4. **When the engine cannot commit** (a git hook refuses, a conflict marker is left, the worktree is on another branch), the
   run is `failed` with the reason. It counts as any failed run, and the files stay where they are.
5. **A merge is a conflict until it is in a commit.** Today it stops being one when the role stages the files, also with the
   markers in them. The interrupt `conflict` runs the role again, within its limits of today.
6. **The target waits for the role.** Once the role has run, `redo` merges the target only after a run that handed its work
   over: not after `failed`, a question or `not committed`. A lost run is kept by ADR 0004. Where ADR 0018 removes `redo`,
   this condition goes with it.
7. **It holds for every role with `writes_code`**: the worker in `task` and `task local`, the fixer in `pr comments`. There
   is no setting to turn it off.

## Contract

```toml
[workflows."task".edges."worker: not committed"]     # the same in `task local`; in `pr comments` "fixer: not committed"
from = "worker"
to = "worker"
when = "result == 'not committed'"
order = 1
return = true
counts = false                                       # bounded by the engine: never twice before a `done` is taken

[workflows."task".interrupts.redo]                   # the same in `task local`; in `pr comments` with 'fixer'
when = "(result('worker') == '' || passed('worker')) && ..."     # the rest as today
```

- `Git.keep_work(folder, branch, message, ref) -> Kept | None` and `KeepFailed`, as ADR 0004 now declares them. This task
  builds them with `kept_message`; #1126 uses them for a lost run.
- `Git.conflict(branch)`: a merge is open in the worktree (`MERGE_HEAD`), resolved or not.
- `run.role_recover`, after it read a verdict that hands over and before a step of ADR 0013 is judged:
  1. `agent.stop` (`processes.stop_run`): SIGTERM, at the next pass SIGKILL. What it cannot stop or tell apart does not
     hold the task.
  2. `Git.status_outside(folder, ".vataga")`. With files or an open merge: the result `not committed` when the scheme has
     the edge, the run has no `via` and none came since the last `done` taken; else `keep_work`, the entry `kept`, and only
     then the files of `left` are removed, no others, so that a daemon that dies in between loses nothing.
- The result: `{"step": "worker", "result": "not committed", "data": {"paths": [...], "said": <the role's data>, "commit", "remote", "folder"}}`.
- The prompt part `{not_committed}`, beside `{no_progress}`: the files (40 at most, then how many more) and the `summary`.
- `run.history` prints the `kept` entries since the run before the role's last one, so a role is told of its own files too.
- `scheme_check.engine_results` gives `not committed` to a role that writes code.
- Texts: `worker.md` and `fixer.md` (before `done`, `git status --short` lists nothing; a command left running is stopped),
  `reviewer.md` (a new file the change needs and the branch lacks is a `must`), `docs/engine-settings.md`,
  `docs/engine-trackers.md`.
- Examples: `product/task-workflow/done-committed.feature`. The tests of `tests/engine/` whose worker says `done` over a
  file it left follow the rule.

## Consequences

- A forgotten commit costs one short run. Nobody is asked and no round is spent.
- The engine publishes only what a role changed in a tracked file, staged or committed. A secret there goes out before the
  review, as today.
- When the server refuses a push for what a file holds (a secret, its size), removing the file does not help: it stays in the
  commits. The push ends `refused`, and the owner is asked (ADR 0018, ADR 0020).
- A role that forgets twice leaves a `wip:` commit in the branch, which reaches the target as those of ADR 0004 do.
- A file a tool leaves in every run costs one more run per `done`, until the role removes, commits or ignores it.
- The refs stay on the machine until somebody deletes them.
- A planned task (ADR 0013) takes a target that moved only after its last step.
- A task restarted over files of a stopped round (#1191) still fails at `merge base` until ADR 0018 puts the worker first.
