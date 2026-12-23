# 19. Done means committed

Status: accepted when the owner merges the pull request that adds this file. It gives `Git.keep_work` of
`0004-work-survives-the-daemon.md` a second use, and comes before decision 2 of
`0013-a-task-is-worked-step-by-step-when-it-carries-a-plan.md` when a step's run says `done`.
`0011-a-run-that-did-no-work-is-no-question.md` stays as it is: it judges a run that asks, this one a run that says `done`.

## Context

- **A role can say `done` with its work in no commit.** Every step after it reads commits. The engine does not look at
  the files that are left (`run.role_recover`).
- **The work can be lost.** Shown on real git, in today's order of steps and in that of ADR 0018. The worker fixes what a
  review found and does not commit it. The next review reads the old head and says `go`, the task is merged, and
  `cleanup` deletes the worktree with the fix (`GitAdapter.remove`, `worktree remove --force`).
- **The owner is asked instead.** On 22 December the worker of #1280 said `done` with "nothing is committed" in its
  summary. The target had moved, git refused three times to merge it over the files, and the owner got
  `merge base: gave up`.
- **It is rare, and the worker knows.** Of 759 `done` on the owner's machine from 16 to 22 December, at least 4 left work
  in no commit (#1122, #1259, #1280, #1294). All four summaries said so. The next run of the worker committed it in 1 to 5
  minutes in #1122, #1259 and #1294.
- **"No new commit" is no sign of it.** At least 337 of those 759 made none, because the work was in the branch already.
- **An empty branch is another matter.** In #1059, #1097 and #1207 the work was on the target already, and the worker was
  right. The owner decided on 22 December to leave that as it is (#1335): it reaches him as `open PR: gave up`.

## Decision

1. **A `done` counts only when everything is in a commit.** When a role that writes code hands its work over (a verdict of
   `roles.<r>.passes`), the engine lists the files of its worktree that are in no commit: changed, deleted, staged and
   new ones.
   - Ignored files and `.vataga/` do not count.
   - A new file that a tool made counts. The engine cannot tell it from work, the role can.
   - Nothing else is asked for. A run with no new commit, or a branch with no change, is `done` as today.
2. **The role is run again once.** The result is `not committed` instead of `done`. The next run is told the files and
   what the run before said. It commits what belongs to the task and removes the rest.
   - It is a new session. The files are in the folder, so the role needs no memory of the run before. Going on in the
     same session is #1098.
   - It spends no round. More than half of the `done` (426 of 731 outside conflicts) come when the worker has used its
     rounds already, since a review's `no_go` is bound by the rounds of the reviewer. A counted run would ask the owner.
3. **After that the engine commits the files itself** and takes the `done`. It does so when:
   - the role leaves files again before a `done` of it was taken;
   - the run was one for a conflict: such a run has no way back, and this also finishes a merge the role resolved and did
     not commit;
   - the scheme has no edge for the result: a round begun before this rule, a workflow of a repository's own.

   So no work is lost and nobody is asked. The review reads the commit and is told that the engine made it.
4. **When the engine cannot commit either** (a git hook refuses, the worktree is on another branch), the run is `failed`
   with the reason. It counts as any failed run, and the files stay where they are.
5. **A conflict that is left unresolved stays with the interrupt `conflict`**, as today. The engine never commits conflict
   markers.
6. **It holds for every role with `writes_code`**: the worker in `task` and `task local`, the fixer in `pr comments`. The
   epic workflows run no such role. There is no setting to turn it off.
7. **It does not depend on the order of steps.** Today the interrupt `redo` could merge the target before the role is run
   again, so it waits for that run. Where ADR 0018 removes `redo`, this condition goes with it.

## Contract

### Scheme (`vataga/shipped/defaults.toml`)

```toml
[workflows."task".edges."worker: not committed"]     # the same in `task local`; in `pr comments` "fixer: not committed"
from = "worker"
to = "worker"
when = "result == 'not committed'"
order = 1
return = true
counts = false                                       # bounded by the engine: never twice before a `done` is taken

[workflows."task".interrupts.redo]                   # the same in `task local`; in `pr comments` with 'fixer'
when = "result('worker') != 'not committed' && ..."  # the rest as today
```

### Engine (`vataga/engine/run.py`)

```python
NOT_COMMITTED = "not committed"

def left_out(ctx, folder) -> list[str]: ...
    # Git.status_outside(folder, ".vataga"); [] while Git.conflict(branch)
def goes_back(ctx, step, info) -> bool: ...
    # the scheme has an edge from `step` on `not committed`, the run has no `via`, and the round holds no `not committed`
    # of `step` since the last run of it whose work was taken (`done`, or `step` of ADR 0013)
```

- `role_recover` asks them right after it read the verdict, before the head of the result is read and before a step of
  ADR 0013 is judged. The items `noticed` and `remainder` of the role are entered as today.
- The result: `{"step": "worker", "result": "not committed", "data": {"paths": [...], "said": <the role's data>, "commit", "remote", "folder"}}`.
- The commit: `Git.keep_work(folder, branch, message)` of ADR 0004 (#1126 builds it). `None` or `KeepFailed` is
  decision 4. The entry is `{"kept": "worker", "handle", "commit", "paths": 3, "why": "not committed", "source": "engine"}`.
- `run.history` prints that entry as `- worker: the files its run left in no commit were committed by the engine as <commit>`.
- The prompt part `{not_committed}`, beside `{no_progress}`: the files (40 at most, then how many more), "commit what
  belongs to the task and remove what does not", and the `summary` of the run before.
- `scheme_check.engine_results` gives `not committed` to a role that writes code.

### Settings

| Key | Layer | Type | Shipped |
|---|---|---|---|
| `left_message` | repository | str, placeholders `{step}`, `{handle}` | `"wip: files {step} left in no commit ({handle})"` |

### Texts

- `worker.md`, `fixer.md`: before you answer `done`, `git status --short` lists nothing; wait for the commands you started
  or stop them, because your answer ends the run.
- `reviewer.md`: files the engine committed for the role may hold what is not of the task; such a file is a `must`.
- `docs/engine-settings.md` (`left_message`) and `docs/engine-trackers.md` (the result and its edges).

### Examples

`product/task-workflow/done-committed.feature`. Two examples without `@target` are green today and guard decisions 1 and 5.
Two examples of `role-failed.feature` change, since a worker's `done` leaves no such file any more: the untracked file now
appears after the review, and the worker undoes the edit of the check command in every run. The tests of `tests/engine/`
whose worker says `done` over a file it left follow the rule (`test_local_merge`, `test_run`, `test_stands_*`).

## Consequences

- A forgotten commit costs one short run. Nobody is asked and no round is spent.
- A role that forgets twice leaves a `wip:` commit in the branch, which reaches the target as those of ADR 0004 do.
- A file a tool leaves in every run costs one more run per `done`, until the role removes, commits or ignores it.
- The engine may commit and push a file that should not be public, when a role was told of it and left it. `.gitignore`
  is what keeps such files out, as for a lost run.
- Order: after #1126, before the tasks of ADR 0018.
