# 5. A branch is named once; a task stacks on the blocker that holds the others

Status: accepted when the owner merges the pull request that adds this file.

## Context

- **The branch name follows the current title.**
  - The name is `branch.format(number, slug(title))`, computed on every use (`vataga/engine/adapters/git.py:64-65`): by the
    facts, by the run, by the stacking of other tasks, by `prepare` and by `cleanup`.
  - `slug` drops every letter outside `a-z0-9` and falls back to the literal `epic`
    (`vataga/adapters/github/git_tools.py:10-11`). In a repository with Russian titles, 12 of 22 branches were
    `feat/sp-<n>/epic`, and the others carried fragments such as `css`.
  - A card renamed during the work loses its branch, its PR and its worktree. The journal already holds the name in every
    `started` entry, but nothing reads it back.
- **Stacking counts blockers, not missing code.**
  - In an epic with `stack_in_epic`, two undelivered blockers always wait (`vataga/engine/ports.py` `stacking`,
    `len(undelivered) == 1`), even when one blocker's PR holds the other.
  - Outside an epic, every blocker with an open PR is offered, and the task silently starts on the lowest number
    (`offered[min(offered)]`), without the code of the others.
  - A split part can depend only on the other parts (`needs`, indices). The splitter sees the open cards but can name them
    only in text.
- **A restart continues the old branch and ignores the blockers in dispatch.**
  - `GitAdapter.worktree` starts from the remote branch when there is one (`vataga/engine/adapters/git.py:150-166`), so a
    restarted task goes on from the stopped round's commits.
  - The daemon holds back a blocked task only when its journal is empty (`vataga/engine/daemon.py:1541-1545`), so a
    restarted task takes a slot before the scheme's `blocked` interrupt makes it wait.
- **The engine sets only `taken` and `done`.** `take task` sets `taken` on every round (`vataga/shipped/defaults.toml`, node
  `take task`), so a task taken again with its PR open goes back from "in review" to "in progress".

## Decision

1. **A task's branch name is made once per round, when the task is taken, and journalled** (`named`). Every reader takes the
   name from the journal: the facts, the run, the stacking of another task, `prepare` and the cleanup.
   - A journal with no `named` entry gives the branch of its first entry that names one, so a task already under way keeps
     its branch.
   - A title gives a slug only when every letter in it is Latin. Otherwise the name is `branch_fallback` (`feat/sp-{number}`),
     never `epic`. The epic branch has the same rule (`epic_branch_fallback`, `epic/{number}`).
2. **A task stacks on the one blocker whose open PR holds the heads of the PRs of all its other open blockers**, judged by
   git ancestry of the current heads (`Git.contains`). When no blocker holds the others, the task waits for merges. This is
   the same in and outside an epic; the lowest number is never picked.
3. **A split part may name open tasks it depends on** (`after`), but only those the splitter was shown (`open_cards`). The
   engine writes a `blocked by` edge for each. The check of the parts refuses any other number, and the splitter is run again
   with the problem.
4. **A restarted task waits for its open blockers like a task never begun** and takes no slot meanwhile. The daemon asks
   whether a round has begun, not whether the journal is empty. The restart itself does not wait for its turn in the queue:
   it is the owner's act.
5. **A restart starts on a fresh branch** named by `branch_restart` (`{branch}-r{round}`), made from the target. The old
   branch stays on the remote, and its open PR is closed with a comment naming the restart. With `--keep-branch`, the round
   uses the old name and the PR stays open.
6. **The engine sets the status for review where the repository maps it** (`statuses.review`):
   - when the PR is opened;
   - when a task with an open PR is taken again, instead of `taken`.

   With no `statuses.review`, the status is left as it is. This is data in the shipped schemes: an `xor` start and a
   `set status` node, guarded by a registry fact.
7. All of this changes legacy code. No new context.

## Contract

### Settings (`SPEC`, `settings.schema.json`, `defaults.toml`, beside `branch` and `epic_branch_name`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repositories.<r>.branch_fallback` | str, placeholder `{number}` | `"feat/sp-{number}"` | the branch name when the title gives no slug |
| `repositories.<r>.epic_branch_fallback` | str, placeholder `{number}` | `"epic/{number}"` | the epic branch name when the epic's title gives no slug |
| `repositories.<r>.branch_restart` | str, placeholders `{branch}`, `{round}`, `{number}` | `"{branch}-r{round}"` | the name of a restarted round's branch; `""` keeps the old name |
| `repositories.<r>.statuses.review` (existing key of `statuses`) | str | not shipped | the tracker's status for review; absent: the engine never sets it |

### Journal

```json
{"named": "<branch>", "round": 2, "source": "engine", "at": "<iso>"}
{"restart": true, "source": "owner", "keep_branch": true, "at": "<iso>"}
```

- `named` is written once per round, before the round's first `started` entry.
- `keep_branch` is left out when it is false.
- Reader: `branches.branch_of(entries, default) -> str`: the last `named`, else the first entry with `branch`, else `default`.

### Ports (`vataga/engine/ports.py`)

```python
def stacking(tracker, host, git, number, default, stack=True, wait=True, epic=None, stack_in_epic=False,
             branch_of: Callable[[int], str] | None = None, fetch=False) -> tuple[str, tuple[str, ...]]: ...
# branch_of(n): the branch the journal of task n names; None keeps git.branch(tracker.task(n))

class CodeHost(Protocol):
    def close_pr(self, pr: int, note: str) -> bool: ...   # comment `note`, close, read back; False when it was closed already
```

- `close_pr` is a new write kind `("host", "close_pr")` in `vataga/engine/writes/scopes.py`, verified in `writes/verify.py`,
  and built by the GitHub and Forgejo adapters and the bridge.
- `Git.remove(branch, folder)` (it exists in the adapter) joins the `Git` protocol. The cleanup removes the journalled branch.
- `Facts.branch: str` is the journalled name.

### Split part (`data.tasks[i]` of the splitter)

```json
{"title": str, "body": str, "result": str, "size"?: str, "needs"?: [int], "after"?: [int]}
```

`after` holds the numbers of open tasks from `open_cards`, with no repeats and not the part itself. `cards_check` refuses
anything else with the problem `part <i>: #<n> is not an open task you were shown`. A remainder part has neither `needs` nor
`after`.

### Registry fact (`vataga/engine/fact_registry.py`)

`has_status(event: str) -> bool`: whether `statuses.<event>` is set for the repository.

### Shipped scheme (`task`, `task local`)

```toml
start = "taking"
[workflows."task".nodes."taking"]
kind = "xor"
next = "take task"
[workflows."task".edges."taking: open PR"]
from = "taking"
to = "back to review"
when = "pr != null && has_status('review')"
order = 1
[workflows."task".nodes."back to review"]
kind = "action"
do = "set status"
args = { status = "review" }
passes = ["ok"]
tags = ["takes"]
next = "branch"
# after "open PR": open PR -> review gate -> (review status ->) qa gate
[workflows."task".nodes."review gate"]
kind = "xor"
next = "qa gate"
[workflows."task".edges."review gate: mapped"]
from = "review gate"
to = "review status"
when = "has_status('review')"
order = 1
[workflows."task".nodes."review status"]
kind = "action"
do = "set status"
args = { status = "review" }
passes = ["ok"]
next = "qa gate"
```

`set status` is never reached for an event the repository does not map: the GitHub adapter raises on one today
(`vataga/engine/adapters/github.py`, "no status for the event").

### Command line and API

```
vataga engine restart REPOSITORY#TASK [--keep-branch]
POST /api/task/restart {"ref": str, "keep_branch"?: bool}     # api.schema.json; 409 as today
```

## Consequences

- A rename never loses a branch. A task that waits for two independent blockers waits where today it starts on one of them
  silently.
- A restart leaves the old branch and a closed PR. A repository that wants the old name sets `branch_restart = ""` or uses
  `--keep-branch`.
- A non-English title gives a branch name of the number alone. A role that names branches in English can come later, if
  wanted.
- `#1048` (a waiting task is read again once a blocker it may stack on has begun) reaches `master` before the stacking task
  (#1054). Without it, the daemon never asks `stacking` about a task in the queue tree.
