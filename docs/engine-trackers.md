# Tracker plugins for the engine

The engine reads and moves tasks through the `Tracker` port (`vataga/engine/ports.py`). GitHub's adapter ships in the
core; any other tracker plugs in from its own package, without a change to the core.

## Register

The package declares an entry point in the group `vataga.engine.trackers`:

    [project.entry-points."vataga.engine.trackers"]
    mytracker = "my_package.engine:connect"

The entry-point name is the kind of tracker. A repository selects it by the `tracker` setting, the part before the colon:

    [repositories.myproject]
    tracker = "mytracker:anything-the-plugin-reads"

The core finds the plugin by that name (`vataga/engine/trackers.py`). A name that is not registered, a plugin that
does not import, two plugins with one name, or an object without the port's methods stops the command with a message
naming the problem and the registered names. Without a colon-prefixed kind the tracker is GitHub's.

## The factory

`connect(settings, repository)` returns the tracker of one repository. `settings` is the engine's loaded settings
(`vataga/engine/settings.py`): read the plugin's own keys through `settings.value("repositories.<name>.<key>")`
and the statuses through `repositories.<name>.statuses.<event>`. Every rule of how work flows stays in the settings; the
plugin holds none. The code host stays GitHub's, resolved from the repository's `path`.

`statuses.review` is the status for review. Where it is mapped, the `task` workflow sets it when the pull request is
opened, and again, instead of `taken`, when a task whose pull request is open is taken again. Where it is not, the
tracker is not asked for it and the task keeps the status it has. No status for review is mapped by default.

## The port

The returned object has these methods (`ports.Task`, `ports.Epic` and `ports.QueueEntry` are the values they exchange). A plugin written for the earlier port (`queue_candidates`, number-only epics) has to be updated: the method list below is the port as it now is:

- `task(number) -> Task`: one task read now; `state` is `open` or `closed`, `status` the tracker status of an open task
  (None when it has none).
- `queue() -> list[QueueEntry]`: the tracker's queue in its own order, the open items in the status the settings map the event `queue`
  to. A `QueueEntry` has a `kind`, `"task"` (its `task`) or `"epic"` (its `epic`, a `ports.Epic`), so a task's number and an epic's
  id never collide: an epic `"12"` and a task 12 are two entries. GitHub: an issue with sub-issues is an `epic` entry (`id` = its
  number as text), any other a `task` entry.
- `blockers(number) -> list[int]`: the numbers of the tasks that still block this one; raise when the answer is
  incomplete rather than return a partial list.
- `set_status(number, event) -> bool`: set the status the settings map `event` to; False when it is already there.
  Look before writing.

- `close(number, reason) -> bool`: close the task, `reason` being the setting `close_reason` (shipped `completed`); False when
  it is already closed. Look before writing.
- `closing_reference(number) -> str`: the words the engine adds to a PR body so that the tracker itself closes the task when the
  PR merges (GitHub: `Closes #<number>`); `""` when the tracker has no such words.

- `epic(id) -> Epic`: one epic read now (`id`, `title`, `state`, `status`, `url`, `body`, `updated`, `labels`); `TrackerError` when it cannot be read.
- `epic_tasks(id) -> list[int]`: the numbers of the tasks an epic groups (GitHub: its sub-issues), open or closed; `[]` for an id that is no
  epic. The engine queues an epic as its open tasks in the order `blockers` gives; the plain tasks keep their slots and fill them in
  dependency order. The recheck of an open `split` (`engine writes recheck`) takes a part as attached when it is listed here; a
  tracker whose attaching takes a further write also has `linked_parts(number) -> list[int]`, read instead (optional; Forgejo: the
  parent line and the dependency edge).
- `epic_of(number) -> str | None`: the id of the epic the task is a sub-task of (GitHub: GraphQL `issue.parent`, as text), `None` for a
  task in no epic; `TrackerError` when the read fails (never `None` for "unknown").
- `parent_of(number) -> int | None` (optional read, `trackers.OPTIONAL`): the task this one is a part of (GitHub: the sub-issue parent; Forgejo: the
  parent line; a tracker whose epics are not tasks: the card the part hangs under), `None` for none; `TrackerError` when the read fails. The
  `rules` step walks it up to find the examples a part may turn on (`docs/engine-settings.md`, "rules"). A tracker without it has no parts.
- `set_epic_status(id, event) -> bool` and `close_epic(id, reason) -> bool`: `set_status` and `close` for an epic. The shipped steps
  `task status: done` and `close task` call them (or the task methods) by what the reference's workflow works on; no step names epics.

An epic's id is the id of a reference (`<repository>#epic-<id>`) and names journals and locks, so the setting `id_pattern` of the
`epic` and `epic local` workflows (shipped `[1-9][0-9]*`) is what a tracker with other ids changes, e.g. `[A-Za-z0-9][A-Za-z0-9_-]*`.
The settings check refuses an `id_pattern` that can match `/`, start with `.` or be `..`. An epic's branch and folder are named by the id
(`{number}` of `epic_branch_name` and `epic_folder`); its PR and its prompt carry its title and body.
- `split(number, tasks) -> list[int]`: create `tasks` (`{title, body}` and, only when set, `labels`: names) as sub-tasks of `number` and return their numbers; a sub-task
  with the same title is not made again. Look before writing. Read the repository's labels once, and when a wanted label is absent raise
  `MissingLabels(names)` before making anything; a label is never created.
- `create_task(title, body, labels=())` follows the same rule: a wanted label the repository lacks raises `MissingLabels(names)` before the task is made.

Two further reads are optional (`trackers.OPTIONAL`); a plugin without them loads as before, and its open comment and issue
writes are not settled by `engine writes recheck` or the daemon:

- `find_comment(number, marker) -> int | None`: the id of the engine account's comment of the issue that holds `marker`, all pages.
- `events_after(number, event_id) -> list[dict]`: the issue's events after that id, oldest first (all for None), each
  `{"id": str, "kind": str, "actor": str}`. The kinds that settle a write are those of `writes/verify.EVENT_KINDS`, and `actor`
  is compared with the tracker's `me()`, or with the code host's account when the tracker has no `me`. Before a `set_status`,
  `close`, `add_blocker` or `attach` the engine reads the id of the last of these events: by `last_event(number) -> str | None`
  when the tracker has it, else from `events_after(number, None)`. It is read twice, before the write is admitted and again
  before the call: when it changed in between, the write is held and asked again.

Checks need no plugin: step `checks` reads the code host's checks (`checks_from = "codehost"`, shipped), or runs the repository's
own command, `[repositories.<name>] check` (machine layer), in the task's worktree as a process of its own
(`checks_from = "command"`; `"both"`: the host first, then the command). The result, the head and the tail of the output are
journalled; `checks: failed` goes to the worker with that tail.

The PR body is the setting `pr_body` (`[repository_defaults]`, a repository may override) filled from the journal of the current
head: `{summary}` (the last worker's `data.summary`), `{checks}` (command, exit and the last `pr_body_check_lines` lines of the
tail), `{check_notes}` (the flaky tests and base failures of the checks; empty when none), `{review}` (the reviewer's verdict and its findings that are not `must`), `{task_url}`, `{closing}`, `{title}`; a field
with nothing behind it reads `none`. The code host port's `edit_pr(pr, body)` writes it again when the text changed (a new head,
checks or review); the journal entry `{pr_body: <digest>}` remembers the last text written. The write passes the forbidden-words guard.

A task with one open blocker that has a PR is stacked on it (setting `stack_on_blockers`, shipped true; several blockers: below): the engine reads the blocker's
branch from the code host, so the plugin holds nothing for it. A task whose open blocker has no PR yet waits (`wait blocked by #N`; setting
`wait_for_blockers`, shipped true); `blockers` raises when a blocker is not readable or is in another repository, and the task then
waits with that reason.

A task stacks on the one blocker whose open PR holds the heads of the PRs of its other open blockers; when none does, it waits (with `wait_for_blockers = false` it starts on the target instead). The heads are
compared as they are fetched locally, so a head not fetched yet waits too. A begun task keeps the base it started on (a blocker's branch while that blocker's PR is open). It still reads its blockers and
names in `blocked` those whose code that base does not hold, without stopping the round under way. When that blocker's PR is closed or merged (not gone), the task never takes another blocker's branch: it wants the target and names its other open blockers in `blocked`; a PR that is gone is stacked again as before.

**The name of a task's branch** is made once, by the round's step `branch` (`branch`, shipped `feat/sp-{number}/{slug}`), and journalled in its
result (`data.name`, with `data.base` the branch the round starts on); every later read takes it from the journal, so a title renamed in the tracker
does not move the branch, its PR or its worktree. A title has a slug only when it has at least one letter and every letter in it is one of `a-z` and
`A-Z`; any other title gives `branch_fallback` (shipped `feat/sp-{number}`). A task begun before names were journalled keeps the branch its first
`started` entry names. An owner's restart starts on a fresh branch
(`branch_restart`) in a folder of its own, unless `--keep-branch` (or the page's keep choice) is given. On a fresh branch the open PR of
the old one is closed with the comment `restart_note` (the code host port's `close_pr(pr, note)`); the old branch stays. The blocker of a task is looked for by the name its journal gives, on this machine or, on a hub, in the replica of the machine
that works on it; a runner has no journal of a blocker another machine works on and looks for the name its title gives.

Inside an epic a member's blockers are waited for until delivered into the epic branch; with `stack_in_epic` (shipped false, needs
`merge_method = "merge"`) a member is stacked on the blocker whose open PR holds the heads of the PRs of its other open blockers and,
when that blocker merges, retargeted onto the epic branch, or onto the branch of another open blocker that then holds the rest. It waits when no open blocker's PR holds the others. A blocker without an open PR (outside the epic, or a member not offered) is named held and waited for, but does not stop the member from stacking on the open member blocker's branch.

A failure is raised as a subclass of `vataga.ports.tracker.TrackerError`, so the commands report it instead of
failing with a traceback.

## Forgejo

The engine ships a Forgejo tracker next to GitHub's: `[repositories.<name>] tracker = "forgejo:owner/name"`, with `host_url`
(`https://host[:port]`) and `token_file` in the machine layer. A status is one `<status_prefix><name>` label. An epic is an issue
that other issues name as their parent by a whole body line, `forgejo.parent_line` (shipped `Part of #{number}`), kept next to the edge
"parent depends on child"; `blockers` leaves the children out, `epic_of` follows the body line, and `split` makes each child, its line and
its edge so that a call cut off at any point is completed by the next. A list read follows every page or raises `IncompleteRead`.
`mentions` reads the notifications, so the token needs the `read:notification` scope.

`code_host = "forgejo"` is the code host of the same server. Its `post_review` and `reply` work as recorded on a real Forgejo: a review is posted with
its inline comments by line (`new_position`), and since Forgejo has no reply call, a reply is a review of one comment on the same line of the same
file, which Forgejo shows in the same conversation. Forgejo cannot resolve a comment (the API has no call for it), so `resolve` is not in the host's
`supports()`, and a workflow with the step `resolve threads` cannot be enabled for a Forgejo repository; the shipped workflows do not use it.
The webhook of a Forgejo repository is made by `vataga engine webhook on` (see Webhooks).

## Check a plugin without writing

    vataga engine tracker <repository>#<task>

prints the task list, the task and its blockers. The probe wraps the tracker so that `set_status` is refused before it
reaches the plugin.

## The shipped workflows

A workflow is a table `[workflows.<name>]` in the settings (shipped values: `vataga/shipped/defaults.toml`; every key:
`settings.schema.json`). The engine knows no workflow or step by name: the steps, their order and what happens after each result
are settings. A repository changes one key with `[repositories.<r>.workflows.<name>]`; a list or table value (`steps`,
`per.head`, `on."<key>"`) replaces the whole value, an empty list is a value. The workflows a repository runs are
`enabled_workflows` in `[repository_defaults]` or `[repositories.<r>]`.

| Workflow | References | Works on | Starts from | Steps |
|---|---|---|---|---|
| `task` | `owner/name#12` | a task | the tracker's queue | taking (a task whose PR is open goes back to review, any other one is taken: take task), branch, close replaced PR, worker, reviewer, rules, merge base, conflict review, push, checks, open PR, review status, owner yes on merge, merge, task status: done, close task |
| `task local` | `owner/name#12` | a task | the tracker's queue | take task, branch, worker, reviewer, rules, merge base, conflict review, checks, owner yes on merge, merge locally, task status: done, close task (not enabled) |
| `epic` | `owner/name#epic-10` | an epic | `epics` | epic branch, merge base, push, checks, open PR, owner yes on merge, merge, tasks status: done, close tasks, task status: done, close task (not enabled) |
| `epic local` | `owner/name#epic-10` | an epic | `epics` | epic branch, merge base, checks, owner yes on merge, merge locally, tasks status: done, close tasks, task status: done, close task (not enabled) |
| `pr comments` | `owner/name#pr-5` | my PR | `our PRs` | pr branch, merge base, fixer, reviewer, checks, owner yes on push, push, owner yes on reply, reply in threads |
| `pr review` | `owner/name#review-5` | a colleague's PR | `PRs to review` | review checkout, pr reviewer, owner yes on review, post review |
| `mention` | `owner/name#mention-issue-9` | a comment naming me | `mentions` | inbox entry |

### Delivery without a PR, and epic branches

The word **target** is the branch the work is delivered into; **epic branch**, **local merge** and **task local** are in
`product/glossary.md`.

**`task local`** is `task` with no PR and no code host: `base_from = "local"` (the target is read from the local repository),
`fetch = false`, `checks_from = "command"`. The repository's `check` command runs on the committed files only: untracked files are removed before and after it
(journalled in `data.cleaned`), and edited or staged tracked files make the result `changed` and send the task back to the worker. The owner's yes approves the local head, and
`merge locally` makes the merge commit (`merge_message`) on the target: the target ref moves only if it is still the head the
commit was built on, then the main checkout follows. A main checkout that is not on the target or has changes makes the step wait
with one inbox notice; it goes on by itself when the checkout is clean. If the target moved meanwhile the result is `behind` and
the task goes back to `merge base` and is checked again. Enable it in place of `task`:

```toml
[repository_defaults]
enabled_workflows = ["task local", "pr comments", "pr review", "mention"]
```

(The list of enabled workflows is the `enabled_workflows` of `[repository_defaults]`; under `[repositories."owner/name"]` the name `workflows`
holds the tables that change one workflow, as below.)

Both share the empty prefix: a journal begun by one is continued by the other. A journal of a workflow that is no longer enabled
is not stepped; the inbox shows `workflow <name> is not enabled` until you enable it again or answer `stop`.

`task local` is a scheme (nodes and edges, as `pr review` is): the layers change it leaf by leaf. To publish the target afterwards,
add the nodes after `merge locally` and the edges that route to them:

```toml
[repositories."owner/name".workflows."task local".nodes."merge locally"]
next = "owner yes on push target"

[repositories."owner/name".workflows."task local".nodes."owner yes on push target"]
kind = "ask"
options = ["yes", "no"]
passes = ["yes"]
approves = "target"
next = "push target"

[repositories."owner/name".workflows."task local".nodes."push target"]
kind = "action"
do = "push target"
passes = ["ok"]
max_visits = 3
on_limit = "push target: round limit"      # the ask below, that the third visit goes to
next = "task status: done"

[repositories."owner/name".workflows."task local".edges."push target: moved"]
from = "push target"
to = "push target"
when = "result == 'moved'"
order = 1

[repositories."owner/name".workflows."task local".edges."push target: changed"]
from = "push target"
to = "owner yes on push target"
when = "result == 'changed'"
order = 2

[repositories."owner/name".workflows."task local".edges."push target: owner"]     # every other result is a question
from = "push target"
to = "@owner"

[repositories."owner/name".workflows."task local".nodes."push target: round limit"]
kind = "ask"
options = ["one more round", "stop"]

[repositories."owner/name".workflows."task local".edges."push target: round limit: one more round"]
from = "push target: round limit"
to = "push target"
when = "result == 'one more round'"
order = 1

[repositories."owner/name".workflows."task local".edges."push target: round limit: stop"]
from = "push target: round limit"
to = "stop"
when = "result == 'stop'"
order = 2

[repositories."owner/name".workflows."task local".edges."push target: round limit: orchestrator"]
from = "push target: round limit"
to = "orchestrator"
when = "role_answers('push target: round limit') && visits('push target: round limit') < 2"

[repositories."owner/name".workflows."task local".edges."push target: round limit: owner"]
from = "push target: round limit"
to = "@owner"

[repositories."owner/name".workflows."task local".edges."owner yes on push target: no"]
from = "owner yes on push target"
to = "stop"
when = "result == 'no'"
order = 1
```

The push sends the exact commit the yes was for, with a lease on the remote head it read; a remote that is not an
ancestor of it is `diverged`, a question. A `merge locally` that is `behind` or `changed` merges the base again (by the edges
`merge locally: behind` and `merge locally: changed`; `task` and `task local` have no interrupt `redo`: the target is taken in once, see "The target is taken in once" below);
the interrupt `redo` of `pr comments` and the epics waits for the role that writes code: it merges the base only when the role has not run or its last run handed its work over (not after `failed`, a question or `not committed`);
a crash inside `merge locally` is settled from the `{old, new}` pair its `started` entry recorded, under the integration lock.

**The target is taken in once**. A target that moves while the task is worked, reviewed or checked changes
nothing. The order is: `task`: worker, reviewer, rules, `merge base`, `push`, checks; `task local`: worker, reviewer, rules, `merge base`,
checks. The engine merges the target into the branch once, after the review and the rules and right before the checks. A stacked task takes in its blocker's branch the same way, and the target once the blocker is merged. The target is taken in again only when
the merge finds that it moved since (`merge: behind`, `merge locally: behind`) or the checks of a stacked task say `base moved`: then the rules, the checks
and QA run again, the worker and the review do not. A conflict runs the worker, and then the review of the resolution only.

- **A review counts for the change of the task, not for the head** (`per = ["change"]`). The change is `<fork>..<head>`: the commit where the task left its
  base and the last commit of its own work. A clean merge of the target that the engine made alters neither. A merge is clean when git says so: after
  it the engine asks git for the same merge again (`Git.clean_merge`), and the entry of `merge base` records `clean_of`, `base_commit` and `fork` in its
  `data` only then. What a role writes does not count. Everything else needs a review: a new commit, whoever made it, a merge made by hand or a merge a
  hook changed, the work of a blocker the new base does not hold (its pull request was closed, or its branch was written anew), and a blocker merged by
  squash (git cannot tell that its work is in the target). A resolution of a conflict with the target alters neither as well (below).
- **After a conflict only its resolution is reviewed.** A resolution is what every run makes of an open merge of the target, until the task goes on to
  `push` (`task local`: `checks`) or the rules check (the step tagged `rules_check`) sends it back: what the worker fixes then is a new change. The engine records it in `data.resolution` (`of`, `base_commit`, `fork`, `commit`); a merge a git hook altered is one
  too. A workflow no node of which lists `resolution` in `per` records none, and a resolved conflict is reviewed with the whole task. After `merge base` the node `resolution gate` sends a resolution to `conflict review`, a second node of the role `reviewer` (`per = ["resolution"]`,
  the fact `resolution` is `<of>..<commit>`). It is given git's messages of the merge and `git diff <tree> <commit>`, where `<tree>` is the merge git makes
  by itself, conflict markers included; `no_go` goes back to the worker. To go to the checks without it, set in the repository's settings
  `[repositories.<name>.workflows."task".edges."resolution gate: review"]` with `when = "false"` (`task local` likewise). Commits taken in from somebody
  else are no resolution: they get the full review.
- **The owner's yes on a merge counts for the change too** and its resolutions (`owner yes on merge` has `per = ["change", "resolution"]`, and the payload of the merge is both), so a target
  that moves while the owner thinks costs no second yes. The node `yes gate` before the ask lets a yes that stands (`stands('owner yes on merge')`: the
  latest answer passed and counts for the change now, though the path was cut back past it) go on to `merge gate`. A new commit, whoever made it, takes the
  yes away, and so does a resolution.
- A conflict goes to the worker (the interrupt `conflict`, with its limit of five, `conflict: limit`) and then to the review of the resolution; a worker that ran three times
  is no reason to ask the owner.
- **The branch is pushed once its review and rules passed and the target is taken in**. Until then the commits are on this machine only. The head of a
  task is the commit of its local branch, else the head of the remote one; the checks are asked for a pushed head only. `push` counts for the change and the head of
  the remote branch (`per = ["change", "resolution", "remote_head"]`), so it runs again when somebody else moves that branch. After the worker, `review gate` passes the reviewer
  only while its `go` still holds (`stands('reviewer')`). The scheme check refuses a workflow where a role that writes code reaches a node tagged `publishes`
  without passing one tagged `pr_review`.
- A round that ends undelivered (a stop, a closed task) keeps the local branch of `task` while the remote lacks a commit of it; only the worktree goes. A restart
  that keeps the branch starts from it. Another machine goes on only from what was pushed.
- `push` has the argument `take_in = true`: it reads the remote branch now (not a head it read earlier) and takes in what it has before it pushes. A branch the
  remote lacks is pushed again; a remote that is ahead moves the worktree forward to it (`taken: true` in the `data`, nothing pushed); a remote and a worktree that
  both have new commits are merged, and the merge is pushed (`changed` where the owner's yes was to another commit). What was taken in is reviewed and checked as any
  new commit. A merge with a conflict stays open in the worktree and goes to the worker as the interrupt `conflict` does (its prompt says somebody else pushed to the
  branch); it has the limit of five and its question to the owner. The head the engine pushed last (`data.commit` of the latest `ok` of a step tagged `publishes`, after the
  last restart on a fresh branch) is the mark: a worktree that holds it while the remote does not is `rewritten`, a remote that holds it while the worktree does not is
  `dropped`. Each leads to the ask of its name (`push: rewritten`, `push: dropped`, options `retry` and `stop`), which names both heads and
  goes to the orchestrator first where it answers; the engine changes nothing. The push goes over the head `take_in` read; `moved`,
  for a branch that moved in between, leads back to `push` and needs no limit. A push without `take_in` (the epic's) goes over `expected_remote`.
- A push the remote refuses by a rule of its own (a protected branch, a hook), or while its branch did not move, is `refused`, with or without `take_in`.
  It never goes back to the round: in `task`, `epic` and `pr comments` it is the ask `<step>: refused` with the reason git gave
  (`retry` pushes again, `stop` ends the task). The orchestrator, where it answers, gets the ask at most twice in a round; after that it is the owner's.
- A push the code host refuses for what the commits hold (GitHub's secret protection, a file too large) is `content refused`. In `task` it goes
  to the worker and in `pr comments` to the fixer, who is told the host's answer and the commits that were never pushed, to write them anew; it
  spends a round of that role and the review follows. An epic has no role that writes code, so there it is the ask `push: refused`.
- `push` says `not shown` when the pull request still shows an old head 120 seconds after the engine's last push of it; it leads to the ask
  `push: not shown`, which the orchestrator gets first where it answers. Until then the step waits and the worker does not run.

**Epic branches.** With `epic_branch = true` (shipped `false`), a task whose epic is in the queue is started from and delivered
into the epic's branch (`epic_branch_name`, shipped `epic/{number}-{slug}`, rendered once and journalled in the epic's journal
together with the target, so a newer `release-*` or a renamed epic changes nothing for it; an epic whose title has a letter outside a-z, or none,
gets `epic_branch_fallback`, shipped `epic/{number}`, with the epic's id). Its PR targets the epic branch and has
no closing reference; with `task local` the merge goes into the epic's worktree (`epic_folder`, shipped `epic-{number}`). Members
may be worked on in parallel but are delivered in the epic's order, one at a time; their task statuses and closing wait for the
epic. The epic is delivered whole through the workflow `epic` (a PR) or `epic local`; enable it beside the task workflow:

```toml
[repository_defaults]
enabled_workflows = ["task", "epic", "pr comments", "pr review", "mention"]

[repositories."owner/name"]
epic_branch = true
```

Both epic workflows are schemes (nodes and edges): the waits for the sub-tasks are the nodes `checks gate`, `open PR gate` (`epic`) and
`merge gate`, and `epic` waits for the code host's pending checks at `host checks gate`. The epic waits (`members_not_ready`) while an open sub-task is not in its branch, and a task added after the checks passed makes
it wait again and check again. After the epic is delivered, `tasks status: done` and `close tasks` act on the members delivered
with it; a task of that epic taken later goes to the target as an ordinary task. The epic's worktree and local branch are kept
until the epic is delivered (with `base_from = "local"` they hold the only copy of the members' work); the remote branch is never
deleted by the engine. `task` and `epic` need the same `base_from`, and only one workflow per source (`tracker queue`, `epics`)
may be enabled.

**The target.** `base` is a branch name, or a glob such as `release-*`. A glob picks one branch among the matches (local or
remote branches per `base_from`) by `base_order`: a list of alternatives, each a list of sort keys (`name version`, `name date`,
`commit date`); the first alternative whose keys all apply to every match sorts them, the highest wins. `name date` reads the
groups `year`, `month`, `day` of `base_date_pattern`; with a pattern that matches only some names that key does not apply and the
next alternative is used. For release branches named by date:

```toml
[repositories."owner/name"]
base = "release-*"
base_date_pattern = "release-(?P<day>\\d{1,2})-(?P<month>\\d{1,2})"
base_order = [["name date", "commit date"], ["name version", "commit date"]]
```

The choice is journalled by the task's step `branch` and kept until the owner restarts the task: the new round takes the target
`base` names then, also with `--keep-branch`. A glob that matches no branch stops the task with a
question naming `base`. With `base` unset, a remote workflow uses the code host's default branch and a local one stops with
`branch: no target`.

### Asking before a write

Every write the new workflows make on your behalf stands behind its own ask step: `owner yes on push` before `push`,
`owner yes on reply` before `reply in threads`, `owner yes on review` before `post review`. The yes counts for the head and the
commit it was asked about: if the branch moved, the answer is refused as stale and the workflow asks again for the new one.
Removing an ask step does not make a gated write silent: `reply in threads`, `resolve threads`, `merge`, `merge locally`, `split task`
and `push target` then ask `<node>: approval` at the write itself (see "Gated writes" in [engine-settings.md](engine-settings.md)).
`push` and `post review` are gated only by their ask step: remove it and they go without asking. A reply, a review or a push is
never made for another commit than the one approved, and a PR closed or merged meanwhile ends the round with nothing posted.
The `task` scheme keeps its shipped nodes: it pushes only the branch and PR it created itself and asks before `merge`.

### Rounds

`again_when` names what a finished round worked on (`threads` for `pr comments`, `head` for `pr review`); another round starts
only when that value changed and `starts_when` (`needs_work`, `unreviewed`) is true. A thread needs work when someone else's
comment in it is new or edited since the engine last handled it; bots and your own comments, including the engine's replies,
never count. A node's `per` lists the facts whose value its result counts for: `head` (PR head),
`commit` (local HEAD), `threads`. The `task` scheme's merge waits while threads need work (`merge_waits_for_threads`). Its edges route `"<node>: <result>"`
(or `base conflict`, `round limit`) to a node, `end`, or an ask; the interrupt `conflict: limit` asks (`base conflict: round limit`) after 5 base conflicts in a row, which use up no role's rounds.
Two references on one branch take turns: a reference waits (`branch busy`) while another runs on it, and the worktree is
removed only when the last reference that keeps it ends its round.

### Settings to change

| Setting | Shipped | Meaning |
|---|---|---|
| `enabled_workflows` | all five, including `remainder` | the workflows run for a repository |
| `pr_comments_on` | `engine` | `engine`: PRs of branches the engine works on; `mine`: every open PR by me |
| `reply_template` | `{text}\n\n(commit {commit})` | the reply in a thread |
| `merge_waits_for_threads` | true | the task's merge waits for threads that need work |
| `require_up_to_date` | true | a merge needs the target's head in the head it merges; a head without it is `behind` (`"merge: behind" = "merge base"`) and checked again |
| `merge_message` | `Merge #{number}: {title}` | the message of a local merge commit, and of a merge the engine pushes |
| `merge_via` | `host` | `host`: the code host merges and the target is checked after it (`merge: unchecked` when it moved meanwhile); `push`: the engine pushes the merge commit over the exact target head (`merge: refused` on a protected target) |
| `daemon.lock_wait` | 600 | seconds a merge into a target waits for the integration lock another merge holds; then the step is `locked` and tried at the next poll |
| `daemon.stop_grace` | 10 | seconds a Stop of the owner waits after SIGTERM before it sends SIGKILL to the task's processes that still run |
| `daemon.orphan_grace` | 600 | seconds the agents and checks may go on after nobody holds the daemon's lock (a restart within it recovers them as always); after that the watcher gives them SIGTERM, SIGKILL after `daemon.stop_grace`, and the next daemon records each as lost, `daemon gone`; 0 stops them at once |
| `daemon.launch_wait` | 30 | seconds a started agent or check waits for the engine to record its process (the `go` file); after that it exits 125 without running the command |
| `daemon.launch_grace` | 5 | seconds after `launch_wait` that a run whose process was never recorded still counts as running (a Stop waits them out); then it is finished and a retry is safe, the command never ran |
| `daemon.setup_timeout` | 600 | seconds the step `setup` (the repository's `setup` command, run in the new worktree before any role) may run; then its process group is killed and the step fails |
| `daemon.output_tail_lines` | 20 | lines of a failed command's output kept in its journal entry |
| `review_authors` | `everyone` | whose PRs `pr review` takes, or a list of logins; a PR requesting my review is always taken |
| `review_skip_drafts` | true | draft PRs are not reviewed |
| `review_reviewed_by_owner_counts` | true | a head I reviewed by hand counts as reviewed |
| `daemon.quiet_poll_interval` | 300 | threads of a PR are read again this often when its `updated_at` did not change |
| `daemon.queue_refresh` | 1800 | the queue tree is built again from the tracker this often (its blockers read again, the epics' members and their states; `facts.json` `queues`). The snapshot of an epic (`facts.json` `epics`: members, states, dependency order) is derived from the tree, never read on its own; a member the engine closes shows at once. Lists and reports read only that snapshot |
| `daemon.http_cache_entries` | 2000 | GitHub answers kept with their ETag (per URL, a list per page); every GET sends `If-None-Match` and a `304` (free of the rate limit) is answered from the cache; the least recently used is dropped |
| `daemon.idle_notice` | 900 | seconds a repository with a free slot and a startable task may start nothing before one inbox notice says the queue stands still (0 = off) |
| `daemon.rate_reserve` | 500 | GitHub requests left under which the poll reads nothing until the reset time GitHub gave (one inbox notice names it); steps that write still run |
| `daemon.webhook_poll_interval` | 1800 | a repository whose `webhooks.<provider>` (the provider of its `code_host`) is true is polled this often instead of `daemon.poll_interval`: the poll is the safety pass of the webhook, and the catch-up after the machine slept (the clock jumped more than twice this) |
| `webhooks.github`, `webhooks.forgejo` (per repository) | false | the repository's webhook on its code host is on; set by `vataga engine webhook on <repository>` |
| `webhooks.secret_file` | `~/.local/state/vataga/webhook.secret` | machine layer; the secret deliveries are signed with, created (0600) at first use |
| `queue.workflow_order` | `pr comments`, `task`, `pr review` | the order woken references are stepped (machine-wide) |

Each source reads one list per repository (issues by the queue label, open PRs, mentions); a reference whose entry in it did not change
(`updated_at`, state, status, head) is not read further until `daemon.quiet_poll_interval` has passed, unless it waits for checks or blockers.
`GET /health` has `github: {requests_last_hour, not_modified_last_hour, remaining}`.
A reference whose entry did change takes its task and open PR from those lists (no request of its own); checks, blockers and git are read as before.

### Webhooks

`vataga engine webhook on|off|status <repository>` creates, removes or shows the repository's webhook on its code host (`github` or `forgejo`; the
owner's command, never run by the daemon): URL `web.api_url` + `/api/hooks/<provider>`, the secret of `webhooks.secret_file`, the events below; `on` twice
changes nothing and also sets `repositories.<name>.webhooks.<provider>`. Deliveries come to the public listener, need no session and are accepted only
with a valid signature (GitHub: `X-Hub-Signature-256`; Forgejo: `X-Forgejo-Signature`, the bare hex HMAC-SHA256; else 401, nothing done); the answer is
204 at once, the daemon handles the delivery at its next pass. A delivery id (`X-GitHub-Delivery`, `X-Forgejo-Delivery`) is handled once
(`<state>/daemon/deliveries`). Each wake is a `webhook` line of the event log. The table is GitHub's; Forgejo's events (`X-Forgejo-Event-Type`) are `issues`,
`issue_comment`, `pull_request_comment` (a PR's comment: the task's and the PR's references), `pull_request`, `pull_request_sync`,
`pull_request_review_approved`, `pull_request_review_rejected`, `pull_request_review_comment` and `push`, woken as the rows below.

| Event | Wakes |
|---|---|
| `issues` | the references of the task; its node in the queue tree is read again (its blockers when its counts changed); a task with no node: the sources are asked |
| `sub_issues` | the references of the task (and of its sub-issue); the epic's members are read again; an epic with no node: the sources are asked |
| `issue_dependencies` | the references of the blocked task; its blockers are read again; a task with no node: the sources are asked |
| `issue_comment` | the task's references, the PR's when it is a PR's comment; the sources are asked (a new mention) |
| `pull_request`, `pull_request_sync`, `pull_request_review`, `pull_request_review_comment`, `pull_request_review_thread` | the references whose PR number or PR branch it is |
| `check_run`, `check_suite`, `status` | the references whose head is the SHA: the head last read, or the one their journal names (a push since) |
| `push` | the references whose target is the branch |
| any other | one poll of that repository |

A hook installed before `issue_dependencies` was listed does not get that event until `engine webhook on` is run again.

With the webhook on, the daemon polls the repository only every `daemon.webhook_poll_interval`; at its start, and when the clock jumped
more than twice that interval since the last poll, every repository is polled at once (cheap with the ETag cache).
A failed step does not wait for that poll: it is tried again after `daemon.poll_interval` (a step that met a failure of a service, after its backoff).

Per workflow: `starts_from_now` (only what is newer than the first poll; `mention`) and `takes_slot` (false: takes no
`queue.parallel` slot; `mention`).

### Roles

`fixer` (`roles/fixer.md`) answers each thread in `data.replies` and changes code; `pr reviewer` (`roles/pr-reviewer.md`)
returns a `draft` (`event`, `body`, `comments`) or `skip`. Change a role like any other: `[roles.<name>]` (model, effort,
rounds, skills, prompt file).

### Replace a workflow

Copy its table into your settings under a new name or the same name, change `steps`, `passes`, `on` and `per` together
(each step listed in `per` or `on` must be in `steps`), and add the name to `enabled_workflows`. Each workflow needs a unique
`prefix` and `id_pattern`. The settings loader refuses an invalid workflow with a message naming the key.
A file that still has `per_head` is refused with a message naming `per.head`.
