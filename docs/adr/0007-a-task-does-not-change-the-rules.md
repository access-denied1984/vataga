# 7. A task does not change the rules

Status: accepted when the owner merges the pull request that adds this file. It adds decisions 8 and 9 to
`0001-a-design-is-a-pull-request.md`. Decision 1 is changed by `0018-the-target-is-taken-in-once.md`: a clean merge of the
target the engine made keeps the review, and `rules` leads to `merge base`.

## Context

- **The rules are written by designs.** A design pull request writes the examples of `product/**/*.feature`,
  `product/glossary.md`, `product/contexts.md`, `product/README.md` and the ADRs of `docs/adr/`
  (`docs/adr/0001-a-design-is-a-pull-request.md`). A task's contract is its examples; it is done when they run without
  `@target` and pass (ADR 0001, decision 5). The owner merges a design pull request; nothing else may change the rules.
- **Tasks change rules** (17-18 December, as history):
  - `feat/sp-1138/...` (a part of #1114) rewrote a step of the `@task-1114` example (`role-failed.feature:103`,
    "the inbox holds" became "the journal holds"), then at 4ed06bba added a copy of that example instead of turning it
    on; after review it was merged by #1169 (17b0dee3), which turns the original example on; its commit 19a0be75 changes the shared step
    `_holds` of `tests/product/steps/inbox_steps.py` to match an engine question in the inbox by its step;
  - `feat/sp-1109/...` (a part of #1105), head ccffaf4c, retags lines of `product/architecture/boundaries.feature`
    (`@target @task-1105` taken out with its task tag, one example moved to `@task-1110`) and adds a section to
    `product/README.md`;
  - `feat/sp-1135/...` (a part of #1114) turns `@target @task-1114` into `@task-1114`: the examples of the task it was
    split from.
- **Nothing in the engine looks at it.** The task workflow runs `checks` before `open PR` (`vataga/shipped/defaults.toml:444-450`)
  and its `merge gate` waits on no check of the code host (`:623-626`); `vataga` merges task pull requests without the
  owner (`merge_without_owner`). A test in `.github/workflows/pr.yml` would run after the engine decides: PR #1081 was
  merged at 09:03:57 on 17 December while its `tests` run (09:03:49-09:14:04) was still going, and that run failed.
  Other repositories do not run vataga's CI, may have no `product/` folder, and may keep their tasks in another tracker.
- **Every way to a merge passes the review.** In `task` and `task local` the reviewer has `per = ["head"]`, so any new
  head (a worker's, a fixer's push through `pr comments`, `merge base`) goes through the review again. After it, the
  only ways on are the reviewer's `next` and the edge `reviewer: round limit: accept`, both into `checks gate` (`task`)
  or `checks` (`task local`). After `checks` there is more than one way: in `task` the edge `checks: has PR` leads to
  `qa gate` when the pull request is open (`defaults.toml:797-801`), past `open PR`.
- **A part's parent is not always its epic.** On GitHub a split part is a sub-issue, and `Tracker.epic_of` gives its
  parent (`vataga/engine/adapters/github.py:287-294`). In a tracker whose epics are not tasks (the adapter of
  another repository) a part hangs under its parent card by an edge of its own while `epic_of` gives an epic's id; Forgejo names the
  parent by a body line (`forgejo.parent_of`, `vataga/engine/adapters/forgejo.py:80`).
- **A fixer works on a pull request, not a task.** Its reference is `pr-<number>` (`works_on = "pr"`), and its facts have
  no task (`vataga/engine/ports.py:138`); `works_on.task_branches` (`vataga/engine/works_on.py:389-402`) gives the
  branch names of the repository's task references, without their numbers, and passes over a task it cannot read.
- **A decision ask needs an authority.** An ask that no action names must have a route to the answering role or a
  line in `questions.authorities` (`scheme_check.py:370-380`); shipped: `"owner yes on cards" = "approval"`.
- **Plugin trackers.** A `process:` tracker must list at `hello` every tracker method of `docs/adapters/schema/methods.json` (`bridge.py:367-372`, 19 today, 14 of them in `trackers.METHODS`); `trackers.OPTIONAL`
  (`trackers.py:19`) lists the reads a tracker may add, and `bridge.TrackerProxy` (`bridge.py:490-575`) forwards a
  closed list of methods.
- **Questions go to the answering role first.** With `questions.answered_by = "orchestrator"` (the owner's machine) a
  worker's question and `worker: round limit` reach the orchestrator before the owner, unless the question's `kind` is
  one of `questions.always_owner` (shipped: `money`, `keys`, `infrastructure`, `product`; `defaults.toml:4922-4923`).
- **The roles are not told.** `vataga/shipped/roles/worker.md` and `reviewer.md` say nothing about examples or
  `@target`. On the owner's machine, since 18 December, the reviewer's and the worker's own instructions
  (`roles.reviewer.instruction`, `roles.worker.instruction`) carry the rule, with the parent's examples allowed.
- **Where the prompt is built.** `run.PROMPT` (`vataga/engine/run.py:1452-1461`) joins the role's instructions and the
  parts `{history}{languages}{skills}{live_check}{qa}`, each filled from settings and empty when they say nothing.
- **Which branch a merge goes into.** `merge` takes `ctx.facts.base` (`run.py:1162`); `merge locally` takes
  `ctx.facts.wanted or ctx.facts.target` (`run.py:861`). The port `Git` has `changed_paths(base, head)` and
  `changed_lines(base, head, path)` (`ports.py:309-310`) but no way to read a file at a commit.

## Decision

1. **The engine checks every head of a task before its checks, its pull request and any merge.** A new action `rules`
   runs right after the review, once per head, in `task` and `task local`: the reviewer's `next` and the edge
   `reviewer: round limit: accept` lead to `rules`, and `rules` leads to `merge base`, which takes the target in before
   the checks (ADR 0018). Every new head goes through `rules`. Every new head but a clean merge of the target the engine
   made of a reviewed head goes through the review first. So nothing reaches `open PR`, `qa gate`, the owner's yes or a
   merge past `rules`, also by `checks: has PR`. It compares the head with the point where it left the branch its merge
   goes into (decision 7): `git diff <target>...<head>`.
   - `ok`: the head changes no rule, or only turns on examples it may turn on (decision 2).
   - `changed`: the task goes back to its worker with the problems, by the edge `rules: changed`, counted as a round of
     the worker (`limit_of = "worker"`). No question to the owner, no `qa` and no merge happen for that head.
   - The engine runs it, not CI: it holds in the four shipped workflows that merge (`task`, `task local`, `epic`,
     `epic local`), on any code host and tracker. For any other workflow, the scheme check warns when `rules.paths`
     is set and a `merge` or `merge locally` node is reachable without passing a `rules` node.
2. **What a task may change.** In the files of the rules a task's head may only turn an example on: take `@target` out
   of the tags of an example that carries a tag of the task or of the task it is a part of (`Tracker.parent_of`,
   decision 6). The tags of an example are those of its `Feature`, `Rule`, scenario and, for an outline, of each
   `Examples` block (each block counts as an example). Taking `@target` out of a `Rule` or `Feature` is no problem of
   its own: the examples it turns on are judged as examples, so one of another task under it is still a problem.
   Every other change is a problem:
   - a new or a removed example; a changed step, title, description or table row; a changed description of a
     `Feature` or `Rule`, a changed `Background`, a changed `Rule` without examples (a `@doc` rule);
   - a `.feature` that does not parse, or two examples with the same key;
   - a tag taken out or added other than taking `@target` out; adding `@target` turns an example off;
   - `@target` taken out of an example of another task;
   - a file of the rules added, removed or changed that is no `.feature` (the glossary, the README, an ADR); a file
     moved out of the rules is removed from them, a file moved in is added.

   Only `.feature` files are read as examples (Gherkin); any other file of the rules is compared whole.
3. **The rules are a setting, off unless a repository uses them** (the owner: designs, ADRs and examples are a way of
   working a repository chooses, not one every user must take). `rules.paths` lists the folders and files of the rules,
   `rules.task_tag` the tag that names a task (`{number}`), `rules.target_tag` the tag that keeps an example out of the
   run, `rules.question_kind` the kind a role marks a question about a wrong rule with. Shipped: `[]`,
   `"@task-{number}"`, `"@target"`, `"product"`. With `rules.paths = []` there is no check and no `{rules}` part. An
   entry of `rules.paths` is a folder (ending in `/`), a file, or a glob matched as the fact `touched` matches its
   patterns (`fnmatchcase`, `fact_registry.py:127`). A path a repository lists is guarded also while it does not exist:
   a task does not create the rules either. A repository sets its own in `repositories.<r>.rules`; vataga's own are
   set on the owner's machine (`["product/", "docs/adr/"]`) at the release of #1145. For a repository with rules and
   `questions.answered_by` other than `owner`, the load refuses a `question_kind` that is not in
   `questions.always_owner` (else that question would not reach the owner); a repository without rules is not held to
   it. The task's number is the engine's reference, never the branch name.
4. **The roles are told, from the same setting.** A part `{rules}` of `run.PROMPT` names the paths and every tag the
   task may turn on (its own and its parent's):
   - for the worker and the fixer: make those examples pass and take `@target` out of their tags; change nothing else
     there; when one is wrong, ask with the kind `rules.question_kind`, which reaches the owner whatever
     `questions.answered_by` says;
   - for the reviewer, also the one `pr comments` runs: any other change there is a `must`, verdict `no_go`; and a
     step definition that examples already use, loosened so that it accepts more, is a `must` (the engine cannot see
     that one);
   - for the answering role, when it answers a question of a task (`ctx.answers` is set and the reference works on a
     task): a change of the rules is never an answer; such a question is the owner's.

   For a fixer the task is `works_on.task_of_branch(engine, branch)` of the pull request's head; a pull request of no
   task (a design pull request) gets no part. A tracker error while the part is made gives `Pending`: the role is not
   started on that poll. The part is empty when `rules.paths` is empty, so a repository without rules hears nothing of
   examples or steps.
5. **An epic's merge is checked too.** `epic` gets `rules` right after its `merge gate` (before `merge`), `epic local`
   right after its `merge gate` (before `checkout gate`). For an epic the check sits right before the merge, not before
   the owner's yes: its branch gets new heads from its members after its pull request opens, and only that spot sees
   the head that is merged. The tags it may turn on: the epic's own when its id is a number, every member of
   `Tracker.epic_tasks(id)` whatever the id is, and each member's `parent_of`. There is no worker to send it back to:
   `changed` asks the owner (`rules: changed`, options `retry`, `stop`), an ask that `questions.authorities` names
   `approval`, so it stays the owner's. `retry` runs the check again on the same head; a head fixed by hand is a new
   head and goes again through the epic's checks, QA and `owner yes on merge` before `rules`. `max_visits = 3` only
   satisfies the scheme check: its `on_limit` leads to the same ask.
6. **The parent of a task is a port method.** `Tracker.parent_of(number) -> int | None`: GitHub the sub-issue parent,
   Forgejo the parent line, a tracker whose epics are not tasks the card its own edge hangs it under. It is an optional
   read (`trackers.OPTIONAL`). A plugin tracker lists it at `hello` when it has it; `hello` does not require the
   methods of `trackers.OPTIONAL`, and `bridge.TrackerProxy` does not call a method the plugin did not list, as
   `HostProxy.supports` does for a host (`bridge.py:599-610`). A tracker without it has no parts: only the task's own
   tag counts. The parents are walked up, the parent of the parent and so on, until `None` or a number seen before. A
   failed read gives `Pending`: the step runs again on the next poll, never a false `changed`; the journal notes the wait
   as every `Pending` does.
7. **The branch compared against is the merge's.** `run.merge_target(ctx, action)` gives the branch the action `action`
   merges into (`merge`: `ctx.facts.base`; `merge locally`: `ctx.facts.wanted or ctx.facts.target`); those two actions
   and `rules` call it, and the node `rules` names its merge (`args = { merge = "merge" }` or `"merge locally"`).
   `rules` fetches the head and that branch first, as `merge` does. The lock `host_merge_now` takes
   (`run.py:1156`) is on the same branch.
8. **The line between a design and a task** is decision 8 of ADR 0001, and **what the owner is asked during a design**
   is its decision 9 (the owner's answers to this design).
9. **The interim rules on the owner's machine end** when #1146 is released and no open round of `task` or
   `task local` still pins a scheme without the node `rules` (a round keeps the scheme it began with: `pin`,
   `vataga/engine/pin.py:1-3`, `:22-28`): the rules item of the worker's and of the reviewer's own instructions goes, and
   `roles.reviewer.instruction` is removed when nothing else is left in its file. Until then they are what holds the
   rules for such rounds. Who checks it: the architect, at the release of #1145, reads the journals and lists on #1145 the
   references of `task`, `task local`, `epic` and `epic local` whose last pin has no `ended` entry or restart after
   it (`rounds.last_ended`, `vataga/engine/rounds.py:13-15`); the items go when each of them has one. An epic round
   pinned before the release merges without `rules` too: it is listed the same way.
10. **Order.** #1145 waits for nothing. #1146 waits for #1145 (the settings and the steps of the examples are built
    once). The `parent_of` of a tracker adapter kept in another repository is a task of that repository that waits for #1145.
11. **No new context.** The action is a step of the legacy `vataga/engine/run.py` beside `checks`; its pure part is
    `vataga/engine/rules.py`; nothing moves into a module (`docs/adr/0002-new-code-by-context.md`, decision 4).

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"]["rules"] and SPEC["repositories"] (Each) ["rules"]
"paths": Leaf("list", description="The folders (ending in `/`), files and globs of the rules a task may not change: it may only take "
                                  "`target_tag` out of the tags of the examples it may turn on. [] = no rules: no check, no `{rules}` part."),
"task_tag": Leaf("str", description="The tag that names a task's examples; `{number}` is the task's number."),
"target_tag": Leaf("str", description="The tag that keeps an example that is not built yet out of the run."),
"question_kind": Leaf("str", description="The kind a role marks a question about a wrong rule with; one of questions.always_owner."),
```

```toml
[repository_defaults.rules]
paths = []                                       # no rules: a repository that uses designs lists its own
task_tag = "@task-{number}"
target_tag = "@target"
question_kind = "product"

[repository_defaults.questions.authorities]
"rules: changed" = "approval"                    # beside "owner yes on cards"

[workflows."task".nodes.reviewer]
next = "rules"                                   # was "checks gate"

[workflows."task".edges."reviewer: round limit: accept"]
to = "rules"                                     # was "checks gate"

[workflows."task".nodes.rules]
kind = "action"
do = "rules"
args = { merge = "merge" }
passes = ["ok"]
per = ["head"]
next = "merge base"                              # ADR 0018; was "checks gate"

[workflows."task".edges."rules: changed"]
from = "rules"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"

[workflows.epic.nodes."merge gate"]
next = "rules"                                   # was "merge"

[workflows.epic.nodes.rules]
kind = "action"
do = "rules"
args = { merge = "merge" }
passes = ["ok"]
per = ["head"]
max_visits = 3                                   # `retry` loops back here: the scheme check wants a limit on the cycle
on_limit = "rules: changed"                      # as `stands up` with `stands up: failed` (defaults.toml:481-489)
next = "merge"

[workflows.epic.nodes."rules: changed"]
kind = "ask"
options = ["retry", "stop"]
per = ["head"]

[workflows.epic.edges."rules: changed"]
from = "rules"
to = "rules: changed"
when = "result == 'changed'"
order = 1

[workflows.epic.edges."rules: changed: owner"]       # as "owner yes on cards: owner" (defaults.toml:4838)
from = "rules: changed"
to = "@owner"

[workflows.epic.edges."rules: changed: retry"]
from = "rules: changed"
to = "rules"
when = "result == 'retry'"
order = 1
return = true

[workflows.epic.edges."rules: changed: stop"]
from = "rules: changed"
to = "stopped"
when = "result == 'stop'"
order = 2
```

- `task local`: the same node, edge and changes (its reviewer's `next` and its `reviewer: round limit: accept` led to
  `checks` before), with `next = "merge base"` too (ADR 0018; was `"checks"`) and `args = { merge = "merge locally" }`.
  `merge base` can be reached past `rules` only by `behind`, `changed` and `base moved`, which come after it; the new head
  then makes `rules` stale (`per = ["head"]`), and it runs again.
- `epic local`: the same nodes and edges, with the `merge gate`'s `next = "rules"`, `rules.next = "checkout gate"` and
  `args = { merge = "merge locally" }`. Checked on `defaults.toml` at master 133bd0ab: `merge` of
  `epic` is reached only from its `merge gate`, `merge locally` of `epic local` only from its `checkout gate`, which only
  its `merge gate` leads to. In both, `changed` goes to an ask node `rules: changed`
  (`kind = "ask"`, `options = ["retry", "stop"]`) by an edge to `@owner` (it is an `approval` of
  `questions.authorities`, so no route to the answering role), `retry` back to `rules`, `stop` to `stopped`.

### The action (`vataga/engine/run.py`, `vataga/engine/rules.py`)

```python
# run.py, ACTIONS
"rules": action("git", run_rules, "ok", "changed"),

def merge_target(ctx, action: str) -> str: ...
    # "merge": ctx.facts.base; "merge locally": ctx.facts.wanted or ctx.facts.target; called by merge_one, the local
    # merge and run_rules

def run_rules(ctx, step) -> Done | Pending: ...
    # paths = rules.paths of the repository; [] → Done("ok", head=head)
    # head = ctx.facts.head; target = targets.ref_of(remote, merge_target(ctx, ctx.args["merge"]), base_from); both fetched
    # fork = ctx.git.fork_point(target, head)
    # changed = [p for p in ctx.git.changed_paths(target, head, renames=False) if rules.under(p, paths)]
    #           (renames=False: a moved file is its old path removed and its new path added)
    # numbers: a task: its number and its parents (trackers.parents(ctx.tracker, number): parent_of walked up until
    #          None or a number seen before);
    #          an epic: its id when it is a number, every n of ctx.tracker.epic_tasks(id), and the parents of each
    #          TrackerError → Pending(f"the parent of #{number} is not readable: {error}")
    # found = rules.problems(rules.own_tags(task_tag, numbers), target_tag,
    #                        {p: ctx.git.text_at(fork, p) for p in changed}, {p: ctx.git.text_at(head, p) for p in changed})
    # Done("ok", head=head) when found == [], else Done("changed", {"problems": found}, head=head)
```

```python
# rules.py: pure
@dataclass(frozen=True)
class Example:
    key: tuple[str, ...]     # (Feature title, Rule title or "", scenario title, Examples block index as text or "")
    line: int                # the line of its scenario keyword (of its `Examples:` for a block)
    tags: frozenset[str]     # its tags with those of its Feature, Rule, scenario and Examples block
    body: tuple[str, ...]    # its steps, description and table rows, stripped

@dataclass(frozen=True)
class Frame:                 # what is no example but is a rule all the same
    key: tuple[str, ...]     # ("feature", title) | ("rule", Feature title, Rule title) | ("background", Feature title, Rule title or "")
    line: int
    tags: frozenset[str]     # its own tags (a Feature's or a Rule's; a Background has none)
    body: tuple[str, ...]    # its description (and a text-only Rule's text) or the Background's steps, stripped

class Unparsed(Exception): ...                                # a .feature the parser refuses, or two items with one key

def under(path: str, paths: list[str]) -> bool: ...          # `path` is one of `paths`, under a folder of them, or matches a glob of them (fnmatchcase)
def own_tags(task_tag: str, numbers: list[int]) -> set[str]: ...
def parse(text: str) -> tuple[dict[tuple[str, ...], Example], dict[tuple[str, ...], Frame]]: ...   # Unparsed on either
def problems(own: set[str], target_tag: str, before: dict[str, str | None], after: dict[str, str | None]) -> list[str]: ...
    # per path, in path order:
    #   "<path>: added" | "<path>: removed"                       a file only at the head | only at the fork
    #   "<path>: changed"                                          a changed file that is no .feature
    #   "<path>: does not parse: <why>"                           Unparsed at the head (at the fork: the file is compared as text)
    # per frame of a .feature, matched by key:
    #   "<path>:<line>: <kind> changed" | "<path>:<line>: <kind> added" | "<path>: <kind> removed: <title>"
    #   "<path>:<line>: <kind> tags changed"                      a tag of a Feature or Rule added or taken out, except
    #                                                              target_tag taken out (the examples it turns on
    #                                                              are judged below)
    # per example of a .feature, matched by key:
    #   "<path>:<line>: example added" | "<path>: example removed: <scenario title>"
    #   "<path>:<line>: example changed"                           its body differs
    #   "<path>:<line>: tags changed"                              a tag added or taken out other than target_tag
    #   "<path>:<line>: turns off an example"                      target_tag added
    #   "<path>:<line>: turns on an example of another task"       target_tag taken out, no tag of `own` among its tags
    # <line> is the line at the head
```

`trackers.OPTIONAL` gains `"parent_of"`. `docs/adapters/schema/methods.json` gains `tracker.parent_of`
(`{"number": int}` → `{"parent": int | null}`); `bridge` `hello` requires every tracker method of `methods.json`
except those of `trackers.OPTIONAL` (`bridge.py:370` requires them all today); `bridge.TrackerProxy.parent_of(number)` gives `None` without a
call when the plugin did not list it at `hello`. `trackers.parents(tracker, number) -> list[int]` walks `parent_of`
(`None` for a tracker without it). `docs/adapters/protocol.md` (`hello`) and `docs/engine-trackers.md:68` say so. The GitHub and Forgejo adapters get it in
#1145; the adapter kept in another repository, in a task of that adapter's repository (its #11).

```python
# ports.py
class Git(Protocol):
    def text_at(self, rev: str, path: str) -> str | None: ...    # `git show <rev>:<path>`; None when no file is there
    def fork_point(self, base: str, head: str) -> str: ...       # `git merge-base <base> <head>`
    def changed_paths(self, base: str, head: str, renames: bool = True) -> list[str]: ...   # existing; renames=False adds `--no-renames`

class Tracker(Protocol):
    def parent_of(self, number: int) -> int | None: ...          # optional: the task this one is a part of; None for none; TrackerError on a failed read
```

### The `{rules}` part (`vataga/engine/run.py`)

```python
def rules_part(ctx, role: str) -> str: ...
    # worker, fixer, reviewer: the texts below; the answering role: when ctx.answers is set and the reference works on a
    # task (or is a PR of one); any other role, or the finding workflow's and an epic's orchestrator: ""
    # "" when rules.paths is [], or the reference is a PR with task_of_branch(...) None
    # TrackerError (parent_of, task_of_branch) → the step is Pending

# works_on.py
def task_of_branch(engine, branch: str) -> int | None: ...
    # the number of the task reference whose journal's latest `started` entry names `branch`; None for none.
    # It reads the journals only, no tracker
```

The texts, `<paths>` and `<tags>` filled in (`<tags>`: every tag of `own`, joined with " or "):

- worker, fixer: "The rules of this repository are <paths>. The examples tagged <tags> are the acceptance of this
  task: make them pass and take <target_tag> out of their tags. Change nothing else there. When an example is wrong,
  ask, with `\"kind\": \"<question_kind>\"` in the data of your question. The engine sends back a head that changes anything
  else there."
- reviewer (also the reviewer of `pr comments`): "The rules of this repository are <paths>. A change there other than
  taking <target_tag> out of the tags of the examples tagged <tags> is a `must`, and the verdict is `no_go`. So is a
  step definition that examples already use, loosened so that it accepts more than it did: a task adds steps, it does
  not widen the ones others rely on."
- the answering role: "The rules of this repository are <paths>. Changing them is never an answer: a question that
  needs it is the owner's (escalate)."

`vataga/shipped/roles/reviewer.md` is not changed: a repository without rules hears nothing of examples or steps.

### Tests of the Git port

`tests/engine/` holds a test on a real repository: after `git mv`, `changed_paths(base, head, renames=False)` gives the
old and the new path and the default gives only the new one; `text_at` gives `None` for a missing path; `fork_point`
gives the merge base. The product examples run on the fake Git of `tests/product/world.py`, which cannot show these.

### Scheme check

`scheme_check` warns, for a repository with `rules.paths` set, of every workflow in which a `merge` or `merge locally`
node is reachable without passing a guarding `rules` node:

```python
Problem("warning", f"workflows.{w}.nodes.{node}", "do", f"{w}: {node} merges without the rules check")
```

- roots: the workflow's `start` and the `to` and `after_abort` of each of its interrupts; the walk follows edges, `next`
  and `on_limit`;
- a guarding `rules` node has `per = ["head"]` and `args.merge` equal to the `do` of the merge node it guards.

### ADR 0001

- Decision 8 and decision 9 as the owner accepted them. Decision 9's last sentence reads: "Outside a design the engine
  still asks him about money, keys, infrastructure and, unless `merge_without_owner`, the merge of tasks." Decision 8's
  fix task is filed by whoever finds the broken rule: the architect, or a role through a finding (ADR 0008).

### Texts

- `docs/engine-settings.md`: a section on `rules` (decisions 1 to 7).
- `docs/engine-trackers.md:68`: `parent_of` among the optional reads.
- `product/glossary.md`: **example**, **acceptance**, **rules**.

## Consequences

- A task whose examples are wrong cannot fix them: its worker asks the owner, and the fix is a design pull request.
- With the shipped settings nothing is checked: a repository that works by designs lists its rules. vataga's are set on
  the owner's machine at the release of #1145; until then, and until #1146, the interim items of the owner's machine
  tell the worker and the reviewer.
- As they stand: `sp-1109` (ccffaf4c) gets `tags changed` and `product/README.md: changed`; `sp-1135` passes.
- The shared step `_holds` that #1169 changed still reads the inbox; it matches an engine question by its step. A step
  is no rule: only the review sees such a change (decision 4).
- A design pull request is no task of the engine: no check and no part; the owner's merge keeps the rules.
- `.github/workflows/pr.yml` is not changed.
