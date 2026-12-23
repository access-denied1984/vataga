# 5. A branch is named once; a task stacks on the blocker that holds the others

Status: accepted when the owner merges the pull request that adds this file.
Decision 3 (a split part may name open tasks it depends on) and its contract "Split part" are withdrawn by
`0006-a-task-is-cut-by-whoever-files-it.md`. In decision 2 `merge base` merges the base once, after the review
(`0018-the-target-is-taken-in-once.md`), so `close replaced PR` leads to `worker`.
In decision 5 a round that ends undelivered keeps its local branch (`0023-a-branch-is-pushed-after-its-review.md`).

## Context

- **The branch name follows the current title.**
  - The name is `branch.format(number, slug(title))` (`vataga/engine/adapters/git.py:64-65`). `Git.branch(task)` makes it
    again on every use:
    - the facts (`works_on.task_facts`, `vataga/engine/works_on.py:91`) and `ctx.branch` (the `WORKS_ON["task"].branch`
      lambda, `works_on.py:503`, read by `run.py:192`, `api.py:173`, `inbox.py:341`, `daemon.py:1218`, `run.py:2592`);
    - `Git.prepare(task, …)` and `Git.cleanup(task)` (`adapters/git.py:201-202`, `:450-451`; called at
      `vataga/engine/run.py:578`, `:829`), the setup's folder (`engine.git.folder(facts.task)`, `run.py:2591`) and the PR body's
      (`ctx.git.folder(ctx.task)`, `run.py:1106`);
    - the stacking of another task (`vataga/engine/ports.py:338`, `:349`);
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
  - `wanted` is read again on every read. Until the task's own PR opens, its base is `wanted` (`ports.py:381`), which
    `merge base` merges (`run.py:662`) and `open PR` opens the PR on (`run.py:1112`); after that, the interrupt `retarget`
    moves a PR whose base differs (`vataga/shipped/defaults.toml`, interrupt `retarget`).
  - A split part can depend only on the other parts (`needs`, indices). The splitter is shown the open cards of the task's
    epic (`vataga/engine/inputs.py:27-42`) but can name them only in text.
- **A restart continues the old branch and ignores the blockers in dispatch.**
  - `GitAdapter.worktree` starts from the remote branch when there is one (`adapters/git.py:150-166`), so a restarted task goes
    on from the stopped round's commits.
  - The daemon holds back a blocked task only when its journal is empty (`vataga/engine/daemon.py:1545`), so a restarted task
    takes a slot before the scheme's `blocked` interrupt makes it wait. The same test (`not entries[reference]`) also chooses
    the passed-over tasks (`:1543`), the sort (`:1532`), the fleet's placing (`:1549`), the idle test (`:1596`) and the
    listing (`:2188`).
  - The restart reaches a task held by another machine, the runner and the application layer as `{ref}` alone
    (`vataga/engine/api.py:385`, `fleet/runner.py:142-144`, `vataga/engine/application.py:74-76`), and the page's button
    posts `{ref}` (`vataga/web/screens/tasks.js:180`).
- **The status of a task.** The engine sets `taken` and `done`, and `queue` on the parts of a split (`run.py:305`, `:350`).
  `take task` sets `taken` on every round (node `take task`), so a task taken again with its PR open goes back from
  "in review" to "in progress".
  - `Facts.pr` is the number of the branch's PR, open or not: `pr_for_branch` gives the open one, else a merged one, else the
    latest closed one (`vataga/engine/adapters/github.py:453-465`).
  - The GitHub adapter raises for an event the repository does not map (`github.py:369-371`; Forgejo and the bridge too).
  - The engine's machine already maps `statuses.review = "in-review"` for the repository of #1069;
    nothing sets it today.

## Decision

1. **A task's branch name is made by the round's step `branch` and journalled in its result** (`data.name`). The name a step
   works on is read from the journal (`branches.branch_of`): the facts, `ctx.branch`, the run, the stacking of another task,
   the worktree and its folder, the setup, the cleanup, `task_branches` and the fleet.
   - The step `branch` is the round's second step, after `take task`. A task the daemon holds back before its round begins
     writes nothing, so "the journal is empty" still means "never begun".
   - The name of a round:
     - **a round after the owner's restart without `keep_branch`**: a fresh name (decision 5);
     - **any other round** (the first, a restart that keeps the branch): the last name the journal holds, else the branch of
       the first entry that names one (a task begun before this change), else a name made from the title.
   - A title gives a slug only when it has at least one letter and every letter in it is one of `a-z` and `A-Z`. Otherwise
     the name is `branch_fallback` (`feat/sp-{number}`), never `epic`. The epic branch has the same rule
     (`epic_branch_fallback`, `epic/{number}`). The rule is `branches.name_of(number, title, template, fallback)`, used by the
     adapter and by the fake world alike.
   - The name is never asked of the title again for a task this machine has a journal of: `Git.branch(task)` leaves the `Git`
     protocol; `prepare` and `remove` take the name and the folder; `folder` takes the number and the round's `n`.
   - **The name of a blocker another machine works on.** On the hub, `branch_of` reads the journal the listing reads
     (`fleet.roots.selected`: the replica of the machine that holds the task). A runner has no journal of a task the hub or
     another runner works on, and takes the name its title gives (`name_of`). For a blocker that was renamed or restarted on a
     fresh branch elsewhere, that name has no open PR, and the task waits for the blocker's merge instead of stacking: it
     never starts on a wrong base.
   - Until decision 5 is built, a round after a restart takes the name its title gives, which is the old branch unless the
     card was renamed.
2. **A task stacks on the one blocker whose open PR holds the heads of the PRs of all its other open blockers**, judged by git
   ancestry of the current heads (`Git.contains`). When no blocker holds the others, the task waits for merges.
   - This is the same in and outside an epic, and it covers the clause that made a stacked member wait for another blocker
     (`ports.py:356`). The lowest number is never picked. In an epic it stacks only with `stack_in_epic`, as today; a member
     delivered into the epic branch is no open blocker (`undelivered`, `ports.py:334`).
   - **A begun task stays on the base it started on.** The step `branch` journals the base the round starts on (`data.base`:
     the branch of the blocker it stacked on, else the target). While the PR of that blocker is open, it stays the task's
     base from the step `branch` on: `merge base` merges it, `open PR` opens the PR on it, and `retarget` does not move it.
     The rule chooses a base only for a task whose round has not begun or whose stacked blocker's PR is no longer open.
   - With `stack_on_blockers = false` nothing changes: no task stacks, and a blocker with an open PR does not make it wait.
     With `wait_for_blockers = false` and blockers that do not hold each other, the task starts on the target.
3. *(Withdrawn by ADR 0006: no shipped workflow cuts a task.)* **A split part may name open tasks it depends on** (`after`), but only those the splitter was shown (`open_cards`: the
   open tasks of the split task's epic; outside an epic there are none).
   - The engine writes a `blocked by` edge for each.
   - The check of the parts refuses: a number it was not shown; the split task itself; and a task that waits for the split
     task, directly or through other open tasks (`blocking`, followed over the open tasks). Each part will block the split
     task's dependents (`run_split`, `run.py:333`), so such a part and that task would wait for each other.
   - The splitter is run again with the problem.
4. **A restarted task waits for its open blockers like a task never begun** and takes no slot meanwhile. Only the daemon's
   test of blockers (`daemon.py:1545`) asks whether a round has begun since the last restart (`rounds.begun` on the entries
   after `restart_cut`) instead of whether the journal is empty. The other tests of `not entries` stay as they are (passed
   over `:1543`, the sort `:1532`, the placing `:1549`, idle `:1596`, the listing `:2188`), so the restart does not wait for
   its turn in the queue: it is the owner's act.
5. **A restart starts on a fresh branch** made from the target, named by `branch_restart` (`{name}-r{n}`):
   - `{name}` is the task's first name, so a second restart gives `-r3`, not `-r2-r3`;
   - `{n}` is 2 for the first fresh round and one more for each fresh round after it; a round that keeps the branch does not
     count. A name already on the remote is skipped for the next `{n}`.
   - A fresh round works in a folder of its own: `folder(number, n)` is the folder of the template for `n = 1` and that
     folder with `-r{n}` after it for a fresh round, so a worktree kept for another reference (`run.py:2908-2912`) is never
     in its way.
   - An epic member's fresh branch starts from the epic branch (`epic_member_branch`, `run.py:598-599`, takes the same name
     rule).

   The old branch stays on the remote. The new action `close replaced PR`, right after the step `branch` in `task`, closes
   the PR of every earlier branch the task replaced, if it is open, with the comment `restart_note`: each distinct name the journal
   holds before the last restart that did not keep the branch, oldest first, so a round that named its branch and was stopped
   before this step is covered. In any other round it does nothing. The result's `closed_pr` is the first PR closed; `closed_prs`
   lists them all when more than one was.
   - With `keep_branch` the round uses the old name and folder (the step `branch` journals the `n` it keeps), and the PR stays
     open. A round after a restart that kept the branch closes nothing, also when an earlier round was stopped before it closed
     the PRs it replaced: those PRs stay open beside the kept one.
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
   - `task local` has no PR. It keeps `taken`, gets nothing for review and does not close a PR.
   - The repository of #1069 already maps `statuses.review` on the engine's machine, so the status is set there as soon as
     this lands.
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
| `repositories.<r>.branch_restart` | str, placeholders `{name}`, `{n}` | `"{name}-r{n}"` | the name of a fresh round's branch |
| `repositories.<r>.restart_note` | str, placeholders `{number}`, `{branch}` | `"Task #{number} was started again on {branch}; this branch is kept as it was."` | the comment on the closed PR of the old branch; a repository whose PRs are in another language sets its own |
| `repositories.<r>.statuses.review` (existing key of `statuses`) | str | not shipped | the tracker's status for review; absent: the engine never sets it |

`check_templates` (`settings.py:1217-1218`) knows the new placeholders: `branch_fallback` and `epic_branch_fallback` need
`{number}` as the other branch templates do; `branch_restart` needs `{name}`, which holds the number.

### Journal

```json
{"step": "branch", "result": "ok", "data": {"target": "<target>", "name": "<branch>", "base": "<branch it starts on>", "n": 2}}
{"step": "close replaced PR", "result": "ok", "data": {"closed_pr": 41}}
{"step": "close replaced PR", "result": "ok", "data": {"closed_pr": 41, "closed_prs": [41, 42]}}
{"step": "close replaced PR", "result": "none"}
{"restart": true, "source": "owner", "keep_branch": true, "at": "<iso>"}
```

- `data.name` and `data.base` are new in the step `branch`; `data.n` is there for a fresh round and for a round that keeps a
  fresh round's branch (absent: 1).
- `keep_branch` is left out when it is false.

```python
# vataga/engine/branches.py: the step is found by its tag `target_journal` (`works_on.tagged`, as the target is today),
# not by the node's name; `flow` is the task's workflow
def name_of(number: int | str, title: str, template: str, fallback: str) -> str: ...   # an epic's id may be a string (`id_pattern`)
    # the slug of the title when it has at least one letter and all of them are a-z/A-Z, else `fallback`
def branch_of(flow, entries: list[dict]) -> str | None: ...
    # the round's journalled name: the last data.name since the last restart that did not keep the branch;
    # with no such restart, the last data.name, else the `branch` of the first entry that names one; None when there is none
def base_of(flow, entries: list[dict]) -> str | None: ...       # data.base of the round's step `branch`
def n_of(flow, entries: list[dict]) -> int: ...                  # data.n of the round's step `branch`, kept across a keep restart, else 1
def replaced_of(flow, entries: list[dict]) -> list[str]: ...     # every distinct name before the last restart that did not keep the branch, oldest first
    # (a legacy `branch` entry when no step names one); [] with no such restart or after a later restart that kept the branch
def fresh_name(flow, entries: list[dict], template: str, number: int, exists: Callable[[str], bool]) -> tuple[str, int]: ...
def begun_since_restart(entries: list[dict], on_end: str | None) -> bool: ...   # rounds.begun(entries after restart_cut, on_end)
```

### Ports (`vataga/engine/ports.py`)

```python
class Git(Protocol):
    # branch(task) and cleanup(task) are removed
    def folder(self, number: int, n: int = 1) -> str: ...   # the folder template for n = 1, with "-r{n}" after it else
    def prepare(self, branch: str, folder: str, base: str | None = None, base_from: str = "remote", fetch: bool = True) -> str: ...
    def remove(self, branch: str, folder: str) -> None: ...     # exists in the adapter (adapters/git.py:453) and joins the protocol
    def exists(self, branch: str) -> bool: ...                  # the branch is on the remote

def stacking(tracker, host, git, number, default, stack=True, wait=True, epic=None, stack_in_epic=False,
             branch_of: Callable[[int], str | None] = ..., begun_on: str | None = None, fetch=False
             ) -> tuple[str, tuple[str, ...]]: ...
# branch_of(n): the name of task n by decision 1 (this machine's journal; on the hub the replica; else the name its title gives);
# begun_on: base_of() of the task's round; kept while the PR of that branch is open

class CodeHost(Protocol):
    def close_pr(self, pr: int, note: str) -> bool: ...   # comment `note`, close, read back; False when it was closed already
```

- The action `close replaced PR` (`run.py` `ACTIONS`, kind `codehost`, results `ok` and `none`, `needs_host=("close_pr",)`).
  `close_pr` is a new write kind `("host", "close_pr")` in `vataga/engine/writes/scopes.py`, verified in
  `writes/verify.py`, built by the GitHub and Forgejo adapters and the bridge, and listed in `host_methods()`.
- `writes/scopes.READS`: `Git.exists` joins it and `Git.branch` leaves it; `Git.remove` is classified as `cleanup` is today
  (`tests/engine/test_write_scopes.py:90-94`).
- `pin.REGISTRY` (`pin.py:11`) is bumped: the facts `branch` and `pr_open` and the action `close replaced PR` are added.
- `Facts.branch: str | None` is the journalled name and `Facts.folder: str | None` the round's folder (`folder(number,
  n_of(...))`); `setup_folder` (`run.py:2588-2593`) and `pr_body` (`run.py:1106`) read it instead of `Git.folder(task)`. `Facts.pr_open: bool` says whether the PR of `pr` is open. Both are
  registry facts (`fact_registry.py`), and `tests/engine/test_fact_registry.py` lists them.
- `Daemon`: the test of blockers at `daemon.py:1545` reads `not branches.begun_since_restart(entries[reference])`; no other
  test of `not entries` changes.

### Split part (`data.tasks[i]` of the splitter)

*(Withdrawn by ADR 0006 with decision 3: no shipped workflow cuts a task; `after`, `shown`, `blocks` and these problems
are not built.)*

```json
{"title": str, "body": str, "result": str, "size"?: str, "needs"?: [int], "after"?: [int]}
```

- `cards_check.select` puts into the record `shown` (the numbers of the open tasks `open_cards` listed, without the split
  task) and `blocks` (the open tasks that wait for the split task, directly or through other open tasks: `blocking`
  followed from the split task over the open tasks).
- The problems:
  - `part <i>: #<n> is not an open task you were shown`;
  - `part <i>: #<n> waits for the parts`;
  - a repeated number.
- A remainder part has neither `needs` nor `after`.

### Shipped scheme (`task`; `task local` keeps its start, gets no review status and no `close replaced PR`)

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
# the step branch: next = "close replaced PR"
[workflows."task".nodes."close replaced PR"]
kind = "action"
do = "close replaced PR"
passes = ["ok", "none"]
next = "worker"               # ADR 0018; was "merge base", what `branch` led to before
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
- A restart leaves the old branch and a closed PR, and the owner keeps the branch for one restart when he wants the old one.
- A title with any letter outside `a-z`, or with no letter at all, gives a branch name of the number alone; that includes
  English words with an accent. In a repository whose titles are Russian, as the one #1097 came from, every branch is
  `feat/sp-<n>`: readable, but not meaningful. A role that names branches in English can come later, if wanted.
- In a fleet, a runner stacks on a blocker another machine works on only while that blocker keeps the name its title gives.
- `wanted` of a task not begun asks `Git.contains` once per pair of blockers with open PRs; a task begun on a blocker asks
  nothing new. The facts read it with `fetch = False`: a blocker head pushed from elsewhere and not fetched yet answers "no",
  and the task waits until the next fetch instead of stacking. It never starts on a wrong base.
- #1048 (a waiting task is read again once a blocker it may stack on has begun) reaches `master` before the stacking task
  (#1054). Without it, the daemon never asks `stacking` about a task in the queue tree.
