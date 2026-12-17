# 5. A branch is named once; a task stacks on the blocker that holds the others

Status: accepted when the owner merges the pull request that adds this file.

## Context

- **The branch name follows the current title.**
  - The name is `branch.format(number, slug(title))` (`vataga/engine/adapters/git.py:64-65`). `Git.branch(task)` makes it
    again on every use:
    - the facts (`works_on.task_facts`, `vataga/engine/works_on.py:91`);
    - `Git.prepare(task, …)` and `Git.cleanup(task)` (`adapters/git.py:201-202`, `:449-450`; called at
      `vataga/engine/run.py:578`, `:829`);
    - the stacking of another task (`vataga/engine/ports.py:337`, `:350`);
    - the branches of `pr_comments_on` (`works_on.task_branches`, `works_on.py:400`).
  - `slug` drops every letter outside `a-z0-9` and falls back to the literal `epic`
    (`vataga/adapters/github/git_tools.py:10-11`). In a repository with Russian titles, 12 of 22 branches were
    `feat/sp-<n>/epic`, and the others carried fragments such as `css`.
  - A card renamed during the work loses its branch, its PR and its worktree.
  - The journal holds the name in every `started` entry. Only the run's bookkeeping reads it back (`run.py:2618-2654`,
    `vataga/engine/fleet/runner.py:752-755`); the name a step works on is made from the title.
- **Stacking counts blockers, not missing code.**
  - In an epic with `stack_in_epic`, two undelivered blockers always wait (`ports.py` `stacking`, `len(undelivered) == 1`),
    even when one blocker's PR holds the other.
  - Outside an epic, every blocker with an open PR is offered, and the task silently starts on the lowest number
    (`offered[min(offered)]`, `ports.py:359`), without the code of the others.
  - `wanted` is read again on every read, and the interrupt `retarget` moves a PR whose base differs
    (`vataga/shipped/defaults.toml`, interrupt `retarget`).
  - A split part can depend only on the other parts (`needs`, indices). The splitter is shown the open cards of the task's
    epic (`vataga/engine/inputs.py:27-42`) but can name them only in text.
- **A restart continues the old branch and ignores the blockers in dispatch.**
  - `GitAdapter.worktree` starts from the remote branch when there is one (`adapters/git.py:150-166`), so a restarted task goes
    on from the stopped round's commits.
  - The daemon holds back a blocked task only when its journal is empty (`vataga/engine/daemon.py:1545`), so a restarted task
    takes a slot before the scheme's `blocked` interrupt makes it wait. The same test (`not entries[reference]`) also chooses
    the passed-over tasks (`:1543`), the sort (`:1536`), the fleet's placing (`:1549`) and the idle test (`:1595`).
  - The restart reaches a task held by another machine, the runner and the application layer as `{ref}` alone
    (`vataga/engine/api.py:385`, `fleet/runner.py:142-144`, `vataga/engine/application.py:74-76`), and the page's button
    posts `{ref}` (`vataga/web/screens/tasks.js:180`).
- **The status of a task.** The engine sets `taken` and `done`, and `queue` on the parts of a split (`run.py:305`, `:350`).
  `take task` sets `taken` on every round (node `take task`), so a task taken again with its PR open goes back from
  "in review" to "in progress".
  - `Facts.pr` is the number of the branch's PR, open or not: `pr_for_branch` gives the open one, else a merged one, else the
    latest closed one (`vataga/engine/adapters/github.py:453-465`).
  - The GitHub adapter raises for an event the repository does not map (`github.py:369-371`; Forgejo and the bridge too).

## Decision

1. **A task's branch name is made by the round's step `branch` and journalled in its result** (`data.name`). The name a step
   works on is read from the journal (`branches.branch_of`): the facts, the run, the stacking of another task, `prepare`,
   the cleanup, `task_branches` and the fleet.
   - The step `branch` is the round's second step, after `take task`. A task the daemon holds back before its round begins
     writes nothing, so "the journal is empty" still means "never begun".
   - The name of a round:
     - **a round after the owner's restart without `keep_branch`**: a fresh name (decision 5);
     - **any other round** (the first, a task taken again after its round ended, a restart that keeps the branch): the last
       name the journal holds, else the branch of the first entry that names one (a task begun before this change), else a
       name made from the title.
   - A title gives a slug only when every letter in it is one of `a-z` and `A-Z`. Otherwise the name is `branch_fallback`
     (`feat/sp-{number}`), never `epic`. The epic branch has the same rule (`epic_branch_fallback`, `epic/{number}`). The rule
     is `branches.name_of(number, title, template, fallback)`, used by the adapter and by the fake world alike.
   - The name is never asked of the title again: `Git.branch(task)` leaves the `Git` protocol; `prepare`, `folder` and
     `cleanup` take the name.
2. **A task stacks on the one blocker whose open PR holds the heads of the PRs of all its other open blockers**, judged by git
   ancestry of the current heads (`Git.contains`). When no blocker holds the others, the task waits for merges.
   - This is the same in and outside an epic, and it covers the clause that made a stacked member wait for another blocker
     (`ports.py:356`). The lowest number is never picked.
   - **A begun task stays on the base it started on** while the PR of that blocker is open. The rule chooses a base only for a
     task whose round has not begun or whose stacked blocker's PR is no longer open.
   - With `stack_on_blockers = false` nothing changes: no task stacks, and a blocker with an open PR does not make it wait.
3. **A split part may name open tasks it depends on** (`after`), but only those the splitter was shown (`open_cards`: the
   open tasks of the split task's epic; outside an epic there are none).
   - The engine writes a `blocked by` edge for each.
   - The check of the parts refuses: a number it was not shown; the split task itself; and a task the split task blocks,
     since each part will block it (`run_split`, `run.py:333`) and the two would wait for each other.
   - The splitter is run again with the problem.
4. **A restarted task waits for its open blockers like a task never begun** and takes no slot meanwhile. Every test of the
   daemon that asks "never begun" asks whether a round has begun since the last restart (`rounds.begun` on the entries after
   `restart_cut`), not whether the journal is empty. The restart itself does not wait for its turn in the queue: it is the
   owner's act.
5. **A restart starts on a fresh branch** made from the target, named by `branch_restart` (`{name}-r{n}`):
   - `{name}` is the task's first name, so a second restart gives `-r3`, not `-r2-r3`;
   - `{n}` is 2 for the first fresh round and one more for each after it. A name already on the remote is skipped for the next
     `{n}`.

   The old branch stays on the remote. The step `branch` of the fresh round closes the old branch's PR, if it is open, with
   the comment `restart_note`.
   - With `keep_branch` the round uses the old name and the PR stays open. `branch_restart = ""` makes every restart keep
     the branch.
   - The owner asks for `keep_branch` on the command line, through the API, and on the page: "Start again" opens a choice,
     with "On a fresh branch" first and "On the old branch, the pull request stays" second.
   - The choice travels with the restart to the machine that holds the task.
   - Tasks stacked on the old branch keep today's rule: once its PR is closed they are moved onto the target, and their PRs
     then show the old branch's commits until they are rebuilt.
6. **The engine sets the status for review where the repository maps it** (`statuses.review`):
   - when the PR is opened;
   - when a task whose PR is **open** is taken again, instead of `taken`.

   With no `statuses.review` the status is left as it is: `set status` takes `optional = true` and then skips an event the
   repository does not map (result `ok`, `data.skipped`) instead of asking the tracker.
   - `task local` has no PR. It keeps `taken` and gets nothing for review.
   - The repository of #1069 maps `statuses.review` in its machine settings after this lands, with the owner's yes.
7. All of this changes legacy code. No new context.
8. **A story of a screen state that is not built yet carries the tags `target`, `task-<key>` and `!test`**: the story runner
   skips it, as `@target` keeps an example out of the product tests. Its task removes the tags and lists the state in
   `stories/states.json`.

## Contract

### Settings (`SPEC`, `settings.schema.json`, `defaults.toml`, beside `branch` and `epic_branch_name`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repositories.<r>.branch_fallback` | str, placeholder `{number}` | `"feat/sp-{number}"` | the branch name when the title gives no slug |
| `repositories.<r>.epic_branch_fallback` | str, placeholder `{number}` | `"epic/{number}"` | the epic branch name when the epic's title gives no slug |
| `repositories.<r>.branch_restart` | str, placeholders `{name}`, `{n}`, `{number}` | `"{name}-r{n}"` | the name of a fresh round's branch; `""`: a restart keeps the branch |
| `repositories.<r>.restart_note` | str, placeholders `{number}`, `{branch}` | `"Task #{number} was started again on {branch}; this branch is kept as it was."` | the comment on the closed PR of the old branch |
| `repositories.<r>.statuses.review` (existing key of `statuses`) | str | not shipped | the tracker's status for review; absent: the engine never sets it |

The placeholder check of `settings.py` (`:1217-1218`) knows the new placeholders.

### Journal

```json
{"step": "branch", "result": "ok", "data": {"target": "<target>", "name": "<branch>", "closed_pr": 41}}
{"restart": true, "source": "owner", "keep_branch": true, "at": "<iso>"}
```

- `data.name` is new in the step `branch`; `data.closed_pr` is there only when the step closed one.
- `keep_branch` is left out when it is false.

```python
# vataga/engine/branches.py
def name_of(number: int, title: str, template: str, fallback: str) -> str: ...   # ASCII letters only, else `fallback`
def branch_of(entries: list[dict]) -> str | None: ...
    # the round's journalled name: the last data.name since the last restart that did not keep the branch;
    # with no such restart, the last data.name, else the first entry's `branch`; None when the round has none yet
def fresh_name(entries: list[dict], template: str, number: int, exists: Callable[[str], bool]) -> str: ...
```

### Ports (`vataga/engine/ports.py`)

```python
class Git(Protocol):
    # branch(task) is removed
    def folder(self, branch: str) -> str: ...
    def prepare(self, branch: str, base: str | None = None, base_from: str = "remote", fetch: bool = True) -> str: ...
    def cleanup(self, branch: str) -> None: ...
    def remove(self, branch: str, folder: str) -> None: ...     # exists in the adapter (adapters/git.py:453) and joins the protocol
    def exists(self, branch: str) -> bool: ...                  # the branch is on the remote

def stacking(tracker, host, git, number, default, stack=True, wait=True, epic=None, stack_in_epic=False,
             branch_of: Callable[[int], str | None] = ..., begun_on: str | None = None, fetch=False
             ) -> tuple[str, tuple[str, ...]]: ...
# branch_of(n): the journalled branch of task n (a blocker with none has no PR);
# begun_on: the base the task's round started on; kept while the PR of that branch is open

class CodeHost(Protocol):
    def close_pr(self, pr: int, note: str) -> bool: ...   # comment `note`, close, read back; False when it was closed already
```

- `close_pr` is a new write kind `("host", "close_pr")` in `vataga/engine/writes/scopes.py`, verified in `writes/verify.py`,
  built by the GitHub and Forgejo adapters and the bridge, and listed in `host_methods()`. The action `branch` names it
  among the host methods it needs, so the scheme check refuses a host without it when `branch_restart` is not `""`.
- `Facts.branch: str | None` is the journalled name. `Facts.pr_open: bool` says whether the PR of `pr` is open. Both are
  registry facts (`fact_registry.py`), and `tests/engine/test_fact_registry.py` lists them.

### Split part (`data.tasks[i]` of the splitter)

```json
{"title": str, "body": str, "result": str, "size"?: str, "needs"?: [int], "after"?: [int]}
```

- `cards_check.select` puts into the record `shown` (the numbers of the open tasks `open_cards` listed, without the split
  task) and `blocks` (the open tasks the split task blocks).
- The problems:
  - `part <i>: #<n> is not an open task you were shown`;
  - `part <i>: #<n> waits for the parts`;
  - a repeated number.
- A remainder part has neither `needs` nor `after`.

### Shipped scheme (`task`; `task local` keeps its start and gets no review status)

```toml
start = "taking"
[workflows."task".nodes."taking"]
kind = "xor"
next = "take task"
[workflows."task".edges."taking: open PR"]
from = "taking"
to = "back to review"
when = "pr_open"
order = 1
[workflows."task".nodes."back to review"]
kind = "action"
do = "set status"
args = { status = "review", optional = true }
passes = ["ok"]
tags = ["takes"]
next = "branch"
# after "open PR": open PR -> review status -> qa gate
[workflows."task".nodes."review status"]
kind = "action"
do = "set status"
args = { status = "review", optional = true }
passes = ["ok"]
next = "qa gate"
```

### Command line, API, fleet and page

```
vataga engine restart REPOSITORY#TASK [--keep-branch]
POST /api/task/restart {"ref": str, "keep_branch"?: bool}     # the request shape is the parser's (api.py post_restart); 409 as today
```

- `relay.call(..., "restart", {"reference": ..., "keep_branch": bool})`; `fleet/runner.handle_restart` and
  `inbox.restart_task(engine, ref, keep_branch=False)` take it; `application.restart_task(ctx, ref, keep_branch=False)`.
- Page: `stories/tasks.stories.js` `StoppedTaskRestart` (fixtures `task/stopped.json`, `task/restart_ok.json`), with the
  strings `restart.fresh` ("On a fresh branch") and `restart.keep` ("On the old branch, the pull request stays") in
  `vataga/web/strings/en.json` and `ru.json`.

## Consequences

- A rename never loses a branch. A task that waits for two independent blockers waits where today it starts on one of them
  silently.
- A restart leaves the old branch and a closed PR. A repository that wants the old name sets `branch_restart = ""`, or the
  owner keeps the branch for one restart.
- A title with any letter outside `a-z` gives a branch name of the number alone; that includes English words with an accent.
  A role that names branches in English can come later, if wanted.
- `wanted` of a task not begun asks `Git.contains` once per pair of blockers with open PRs; a task begun on a blocker asks
  nothing new.
- #1048 (a waiting task is read again once a blocker it may stack on has begun) reaches `master` before the stacking task
  (#1054). Without it, the daemon never asks `stacking` about a task in the queue tree.
