# 7. A task does not change the rules

Status: accepted when the owner merges the pull request that adds this file. It adds decisions 8 and 9 to
`0001-a-design-is-a-pull-request.md`.

## Context

- **The rules are written by designs.** A design pull request writes the examples of `product/**/*.feature`,
  `product/glossary.md`, `product/contexts.md`, `product/README.md` and the ADRs of `docs/adr/`
  (`docs/adr/0001-a-design-is-a-pull-request.md`). A task's contract is its examples; it is done when they run without
  `@target` and pass (ADR 0001, decision 5). The owner merges a design pull request; nothing else may change the rules.
- **Tasks under way change rules** (branch heads of 18 December):
  - `feat/sp-1109/...` (a part of #1105) at f1a54328 removes four lines `@target @task-1105`, task tag included,
    retags `product/architecture/boundaries.feature:48` to `@target @task-1110`, and adds a section to `product/README.md`;
  - `feat/sp-1138/...` (a part of #1114) at 4ed06bba adds a new example, a copy of the `@task-1114` one, at
    `product/task-workflow/role-failed.feature:105-110` instead of turning that one on; it also widens the shared step
    `_holds` of `tests/product/steps/inbox_steps.py` to accept a journal entry, which weakens every example that uses it;
  - `feat/sp-1135/...` (a part of #1114) turns `@target @task-1114` into `@task-1114`: the examples of the task it was
    split from;
  - `feat/sp-1142/...` turns its own examples on.
- **Nothing in the engine looks at it.** The task workflow runs `checks` before `open PR` (`vataga/shipped/defaults.toml:444-450`)
  and its `merge gate` waits on no check of the code host (`:623-626`); `vataga` merges task pull requests without the
  owner (`merge_without_owner`). A test in `.github/workflows/pr.yml` would run after the engine decides: PR #1081 was
  merged at 09:03:57 on 18 December while its `tests` run (09:03:49-09:14:04) was still going, and that run failed.
  Other repositories do not run vataga's CI, may have no `product/` folder, and may keep their tasks in another tracker.
- **Every way to a merge passes the checks.** In `task` and `task local` the reviewer has `per = ["head"]`, so any new
  head (a worker's, a fixer's push through `pr comments`, `merge base`) goes through the review and `checks` again before
  `open PR`, `qa`, the owner's yes and the merge; no edge, interrupt or `on_limit` leads past them. `epic` merges its
  branch into the target with no `checks` node (`defaults.toml:1985-2020`); `epic local` has one (`:2770-2805`).
- **A part's parent is not always its epic.** On GitHub a split part is a sub-issue, and `Tracker.epic_of` gives its
  parent (`vataga/engine/adapters/github.py:287-294`). In a tracker whose epics are not tasks (the adapter of
  another repository) a part hangs under its parent card by an edge of its own while `epic_of` gives an epic's id; Forgejo names the
  parent by a body line (`forgejo.parent_of`, `vataga/engine/adapters/forgejo.py:80`).
- **A fixer works on a pull request, not a task.** Its reference is `pr-<number>` (`works_on = "pr"`), and its facts have
  no task (`vataga/engine/ports.py:138`); `works_on.task_branches` (`vataga/engine/works_on.py:389-403`) gives the
  branches of the repository's task references.
- **Questions go to the answering role first.** With `questions.answered_by = "orchestrator"` (the owner's machine) a
  worker's question and `worker: round limit` reach the orchestrator before the owner, unless the question's `kind` is
  one of `questions.always_owner` (shipped: `money`, `keys`, `infrastructure`, `product`; `defaults.toml:4917-4918`).
- **The roles are not told.** `vataga/shipped/roles/worker.md` and `reviewer.md` say nothing about examples or
  `@target`. On the owner's machine, since 18 December, the reviewer's and the worker's own instructions
  (`roles.reviewer.instruction`, `roles.worker.instruction`) carry the rule, with the parent's examples allowed.
- **Where the prompt is built.** `run.PROMPT` (`vataga/engine/run.py:1452-1461`) joins the role's instructions and the
  parts `{history}{languages}{skills}{live_check}{qa}`, each filled from settings and empty when they say nothing.
- **Which branch a merge goes into.** `merge` takes `ctx.facts.base` (`run.py:1162`); `merge locally` takes
  `ctx.facts.wanted or ctx.facts.target` (`run.py:861`). The port `Git` has `changed_paths(base, head)` and
  `changed_lines(base, head, path)` (`ports.py:309-310`) but no way to read a file at a commit.

## Decision

1. **The engine checks every head of a task before it is offered for a merge.** A new action `rules` runs right after
   `checks`, once per head, in `task` and `task local` (every new head goes through the review and `checks` again, so
   nothing reaches their merge past it). It compares the head with the point where the branch left the branch its merge
   goes into (decision 7), as the pull request shows it.
   - `ok`: the head changes no rule, or only turns on examples it may turn on (decision 2).
   - `changed`: the task goes back to its worker with the problems, by the edge `rules: changed`, counted as a round of
     the worker (`limit_of = "worker"`). No question to the owner, no `qa` and no merge happen for that head.
   - The engine runs it, not CI: it holds wherever the engine merges, on any code host and tracker.
2. **What a task may change.** In the files of the rules a task's head may only turn an example on: take `@target` out
   of the tags of an example that carries a tag of the task or of the task it is a part of (`Tracker.parent_of`,
   decision 6). The tags of an example are those of its `Feature`, `Rule`, scenario and, for an outline, of each
   `Examples` block (each block counts as an example). Every other change is a problem:
   - a new or a removed example; a changed step, title, description or table row;
   - a tag taken out or added other than taking `@target` out; adding `@target` turns an example off;
   - `@target` taken out of an example of another task;
   - a file of the rules added, removed or changed that is no `.feature` (the glossary, the README, an ADR).
3. **The rules are a setting.** `rules.paths` lists the folders and files of the rules, `rules.task_tag` the tag that
   names a task (`{number}`), `rules.target_tag` the tag that keeps an example out of the run. Shipped:
   `["product/", "docs/adr/"]`, `"@task-{number}"`, `"@target"`. A path of `rules.paths` that does not exist at the
   fork point guards nothing for that head; `rules.paths = []` turns the check and the `{rules}` part off. A repository
   sets its own in `repositories.<r>.rules`. The task's number is the engine's reference, never the branch name.
4. **The roles are told, from the same setting.** A part `{rules}` of `run.PROMPT` names the paths and every tag the
   task may turn on (its own and its parent's):
   - for the worker and the fixer: make those examples pass and take `@target` out of their tags; change nothing else
     there; when one is wrong, ask with `kind = "product"`, which reaches the owner whatever `questions.answered_by`
     says;
   - for the reviewer: any other change there is a `must`, verdict `no_go`;
   - for the role that answers a question of the worker (`questions.answered_by`): a change of the rules is never an
     answer; such a question is the owner's.

   For a fixer the task is the one whose branch is the pull request's head (`works_on.task_branches`); a pull request
   of no task (a design pull request) gets no part. The part is empty when `rules.paths` is empty or none of its paths
   exists in the worktree. The shipped `reviewer.md` gains one item for what the engine cannot see: a step definition
   that examples already use, loosened so that it accepts more, is a `must`.
5. **An epic's merge is checked too.** `epic` gets `rules` right after its `merge gate` (before `merge`), `epic local`
   right after its `merge gate` (before `checkout gate`). For an epic the check sits right before the merge, not before
   the owner's yes: its branch gets new heads from its members after its pull request opens, and only that spot sees
   the head that is merged. The tags it may turn on are those of the epic and of its members (`Tracker.epic_tasks`). There is no
   worker to send it back to: `changed` asks the owner (`rules: changed`, options `retry`, `stop`).
6. **The parent of a task is a port method.** `Tracker.parent_of(number) -> int | None`: GitHub the sub-issue parent,
   Forgejo the parent line, a tracker whose epics are not tasks the card its own edge hangs it under. A tracker without the method has no parts:
   only the task's own tag counts. A failed read gives `Pending`: the step runs again on the next poll, never a false
   `changed`.
7. **The branch compared against is the merge's.** `run.merge_target(ctx, action)` gives the branch the action `action`
   merges into (`merge`: `ctx.facts.base`; `merge locally`: `ctx.facts.wanted or ctx.facts.target`); those two actions
   and `rules` call it, and the node `rules` names its merge (`args = { merge = "merge" }` or `"merge locally"`).
   `rules` fetches the head and that branch first, as `merge` does.
8. **The line between a design and a task** is decision 8 of ADR 0001, and **what the owner is asked during a design**
   is its decision 9 (the owner's answers to this design).
9. **The interim rules on the owner's machine end with the release of #1146**: the rules item of the worker's and of
   the reviewer's own instructions goes, and `roles.reviewer.instruction` is removed when nothing else is left in its
   file. Until #1145 is released, they are what holds the rules on the machine.
10. **Order.** #1145 waits for nothing. #1146 waits for #1145 (the settings and the steps of the examples are built
    once). The `parent_of` of a tracker adapter kept in another repository is a task of that repository that waits for #1145.
11. **No new context.** The action is a step of the legacy `vataga/engine/run.py` beside `checks`; its pure part is
    `vataga/engine/rules.py`; nothing moves into a module (`docs/adr/0002-new-code-by-context.md`, decision 4).

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"]["rules"] and SPEC["repositories"] (Each) ["rules"]
"paths": Leaf("list", description="The folders (ending in `/`) and files of the rules a task may not change: it may only take "
                                  "`target_tag` out of the tags of the examples it may turn on. [] = no rules: no check, no `{rules}` part."),
"task_tag": Leaf("str", description="The tag that names a task's examples; `{number}` is the task's number."),
"target_tag": Leaf("str", description="The tag that keeps an example that is not built yet out of the run."),
```

```toml
[repository_defaults.rules]
paths = ["product/", "docs/adr/"]
task_tag = "@task-{number}"
target_tag = "@target"

[workflows."task".nodes.checks]
next = "rules"                                   # was "open PR"

[workflows."task".nodes.rules]
kind = "action"
do = "rules"
args = { merge = "merge" }
passes = ["ok"]
per = ["head"]
next = "open PR"

[workflows."task".edges."rules: changed"]
from = "rules"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"
```

- `task local`: the same node between `checks` and `qa gate` (`defaults.toml:1270-1276`), with
  `args = { merge = "merge locally" }`, and the same edge.
- `epic`: the node between `merge gate` and `merge` (`args = { merge = "merge" }`); `epic local`: between `merge gate`
  and `checkout gate` (`args = { merge = "merge locally" }`). Checked on `defaults.toml` at master 794e209a: `merge` of
  `epic` is reached only from its `merge gate`, `merge locally` of `epic local` only from its `checkout gate`, which only
  its `merge gate` leads to. In both, `changed` goes to an ask node `rules: changed`
  (`kind = "ask"`, `options = ["retry", "stop"]`), `retry` back to `rules`, `stop` to `stopped`.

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
    # guarded = [p for p in paths if ctx.git.exists_at(fork, p)]
    # changed = [p for p in ctx.git.changed_paths(target, head) if rules.under(p, guarded)]
    # numbers: a task's number and ctx.tracker.parent_of(number) when the tracker has it; an epic's id when it is a
    #          number and every member of ctx.tracker.epic_tasks(id)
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

def under(path: str, paths: list[str]) -> bool: ...          # `path` is one of `paths` or under a folder of them
def own_tags(task_tag: str, numbers: list[int]) -> set[str]: ...
def examples(text: str) -> dict[tuple[str, ...], Example]: ...
def problems(own: set[str], target_tag: str, before: dict[str, str | None], after: dict[str, str | None]) -> list[str]: ...
    # per path, in path order:
    #   "<path>: added" | "<path>: removed"                       a file only at the head | only at the fork
    #   "<path>: changed"                                          a changed file that is no .feature
    # per example of a .feature, matched by key:
    #   "<path>:<line>: example added" | "<path>: example removed: <scenario title>"
    #   "<path>:<line>: example changed"                           its body differs
    #   "<path>:<line>: tags changed"                              a tag added or taken out other than target_tag
    #   "<path>:<line>: turns off an example"                      target_tag added
    #   "<path>:<line>: turns on an example of another task"       target_tag taken out, no tag of `own` among its tags
    # <line> is the line at the head
```

```python
# ports.py
class Git(Protocol):
    def text_at(self, rev: str, path: str) -> str | None: ...    # `git show <rev>:<path>`; None when no file is there
    def exists_at(self, rev: str, path: str) -> bool: ...        # `git cat-file -e <rev>:<path>`: a file or a folder
    def fork_point(self, base: str, head: str) -> str: ...       # `git merge-base <base> <head>`

class Tracker(Protocol):
    def parent_of(self, number: int) -> int | None: ...          # optional: the task this one is a part of; None for none; TrackerError on a failed read
```

### The `{rules}` part (`vataga/engine/run.py`)

```python
def rules_part(ctx, role: str) -> str: ...
    # roles: worker, fixer, reviewer, and the role of questions.answered_by when it answers a question of this task
    # "" when rules.paths is [] or none of it exists in the worktree, or the reference is a PR whose head is no branch
    # of works_on.task_branches(engine)
```

The texts, `<paths>` and `<tags>` filled in (`<tags>`: every tag of `own`, joined with " or "):

- worker, fixer: "The rules of this repository are <paths>. The examples tagged <tags> are the acceptance of this
  task: make them pass and take <target_tag> out of their tags. Change nothing else there. When an example is wrong,
  ask, with `\"kind\": \"product\"` in the data of your question. The engine sends back a head that changes anything
  else there."
- reviewer: "The rules of this repository are <paths>. A change there other than taking <target_tag> out of the tags of
  the examples tagged <tags> is a `must`, and the verdict is `no_go`."
- the answering role: "The rules of this repository are <paths>. Changing them is never an answer: a question that
  needs it is the owner's (escalate)."

`vataga/shipped/roles/reviewer.md`, a new item at the end of `## What to look for`:

```markdown
6. A loosened step: a step definition that existing examples already use, changed so that it accepts more than it
   did, is a `must`. A task adds steps; it does not widen the ones others rely on.
```

### ADR 0001

- Decision 8 and decision 9 as the owner accepted them. Decision 9's last sentence reads: "Outside a design the engine
  still asks him about money, keys, infrastructure and, unless `merge_without_owner`, the merge of tasks." Decision 8's
  fix task is filed by whoever finds the broken rule: the architect, or a role through a finding (ADR 0008).

### Texts

- `docs/engine-settings.md`: a section on `rules` (decisions 1 to 7).
- `product/glossary.md`: **example**, **acceptance**, **rules**.

## Consequences

- A task whose examples are wrong cannot fix them: its worker asks the owner, and the fix is a design pull request.
- As they stand: `sp-1109` gets `tags changed`, `example removed` and `product/README.md: changed`; `sp-1138` gets
  `example added`; `sp-1135` and `sp-1142` pass. Until #1145 is released, the interim items of the owner's machine say
  the same to the reviewer.
- The loosened shared step of `sp-1138` is outside the rules' paths: only the review sees it (decision 4).
- A repository without `product/` or `docs/adr/` gets no check and no `{rules}` part, with the shipped settings.
- A design pull request is no task of the engine: no check and no part; the owner's merge keeps the rules.
- `.github/workflows/pr.yml` is not changed.
