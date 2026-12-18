# 7. A task does not change the rules

Status: accepted when the owner merges the pull request that adds this file. It adds decisions 8 and 9 to
`0001-a-design-is-a-pull-request.md`.

## Context

- **The rules are written by designs.** A design pull request writes the examples of `product/**/*.feature`,
  `product/glossary.md`, `product/contexts.md`, `product/README.md` and the ADRs of `docs/adr/`
  (`docs/adr/0001-a-design-is-a-pull-request.md`). A task's contract is its examples; it is done when they run without
  `@target` and pass (ADR 0001, decision 5). The owner merges a design pull request; nothing else may change the rules.
- **Tasks under way change rules.** On 17-18 December:
  - `feat/sp-1109/check-context-import-boundaries-in-tests`, a part of #1105, removes four lines `@target @task-1105`,
    task tag included, retags `product/architecture/boundaries.feature:48` from `@target @task-1105` to
    `@target @task-1110`, and adds a section to `product/README.md`;
  - `feat/sp-1138/count-worker-rounds-on-checks-return-edg`, a part of #1114, rewrote a step of its example
    (`product/task-workflow/role-failed.feature:103`, "the inbox holds the question" became "the journal holds the
    question") and undid it at 19a0be75 after review; it now changes the shared step `_holds` of
    `tests/product/steps/inbox_steps.py` to also accept a journal entry, which weakens every example that uses it;
  - `feat/sp-1135/...` and `feat/sp-1138/...` turn `@target @task-1114` into `@task-1114`: the examples of the task
    they were split from (#1114, the epic of both: `Tracker.epic_of`).
- **Nothing in the engine looks at it.** The task workflow runs `checks` before `open PR` (`vataga/shipped/defaults.toml:444-450`)
  and its `merge gate` waits on no check of the code host (`:623-626`); `vataga` merges task pull requests without the
  owner (`merge_without_owner`). A test in `.github/workflows/pr.yml` would run after the engine decides: PR #1081 was
  merged at 09:03:57 on 18 December while its `tests` run (09:03:49-09:14:04) was still going, and that run failed.
  Other repositories do not run vataga's CI at all, may have no `product/` folder, and may keep their tasks in another
  tracker.
- **A head can change after the checks.** The fixer of `pr comments` pushes to a task's pull request, and `merge base`
  makes a new head; the merge takes the head the branch has then.
- **The roles are not told.** `vataga/shipped/roles/worker.md` and `reviewer.md` say nothing about examples or
  `@target`. On the owner's machine, since 18 December, the reviewer's own instructions
  (`~/.config/vataga/roles/reviewer.md`, set as `roles.reviewer.instruction`) carry the rule as an item 6, and the
  worker's own instructions (`roles.worker.instruction`, a full copy of the shipped `worker.md`) carry nothing.
- **Where the prompt is built.** `run.PROMPT` (`vataga/engine/run.py:1452-1461`) joins the role's instructions and the
  parts `{history}{languages}{skills}{live_check}{qa}`, each filled from settings and empty when they say nothing.
- **What git can already tell.** The port `Git` has `changed_paths(base, head)` and `changed_lines(base, head, path)`
  (`git diff <base>...<head>`, `vataga/engine/ports.py:309-310`), but no way to read a file at a commit.

## Decision

1. **The engine checks every head before it merges a task's branch.** A new action `rules` runs right after the
   `merge gate`, before the merge, once per head, in each workflow that merges a task's branch (`task`, `task local`). It compares the head with the
   point where the branch left its target (`git diff <target>...<head>`, as the pull request shows it), so a stacked
   branch is compared with its blocker's branch and a retargeted one with its new target.
   - `ok`: the head changes no rule, or only turns on the examples of the task (decision 2).
   - `changed`: the task goes back to its worker with the problems, by the edge `rules: changed`, and counts a round of
     the worker as `checks: failed` does; at the worker's limit the owner gets the question `worker: round limit`.
     A change of the rules is never merged, with or without the owner's yes.
   - The engine runs it, not CI: it holds wherever the engine merges, on any code host and tracker, before the merge.
2. **What a task may change.** In the files of the rules (decision 3) a task's head may only turn an example on: take
   `@target` out of the tags of an example that carries the task's own tag or the tag of the task it is a part of
   (`Tracker.epic_of`; parts filed by a worker's split before ADR 0006 turn on their parent's examples). The tags of an
   example are those of its tag lines, also when `@target` stands on a line of its own; a line that held only `@target`
   may go. Anything else is a problem: a step, a title, a table row, a new or removed example, a tag taken out or added
   other than `@target`, another task's example, a file added, removed or changed that is no `.feature` (the glossary,
   the README, an ADR).
3. **The rules are a setting.** `rules.paths` lists the folders and files of the rules, `rules.task_tag` the tag that
   names a task (`{number}` is the task's number from the engine's reference, never from the branch), `rules.target_tag`
   the tag that keeps an example out of the run. Shipped: `["product/", "docs/adr/"]`, `"@task-{number}"`, `"@target"`.
   A path the repository does not have guards nothing; `rules.paths = []` turns the check and the roles' part of
   decision 4 off. A repository sets its own in `repositories.<r>.rules`.
4. **The roles are told, from the same setting.** A part `{rules}` of `run.PROMPT`, filled for `worker`, `fixer` and
   `reviewer` when the repository has rules, names the paths and the task's tag: the worker and the fixer make the
   task's examples pass and take out their `@target`, and change nothing else there; when an example is wrong they
   ask. The reviewer gives `no_go` for any other change there. Empty when `rules.paths` is empty or none of its paths
   exists. The shipped `reviewer.md` gains one item for what the engine cannot see: a step definition that an example
   already uses, loosened so that it accepts more (`tests/product/steps/**`, or the repository's own steps), is a `must`.
5. **The line between a design and a task** is decision 8 of ADR 0001, and **what the owner is asked during a design**
   is its decision 9 (the owner's answers to this design).
6. **The interim rules on the owner's machine end with the release of #1146**: the item 6 of
   `~/.config/vataga/roles/reviewer.md` and the matching line of the worker's own instructions go, and
   `roles.reviewer.instruction` is removed when nothing else is left in that file. Until #1145 is released, the
   reviewer's item is what holds the rules on the machine.
7. **No order behind the tasks under way.** #1145 and #1146 wait for nothing: decision 2 lets a part turn on its
   parent's examples, so the parts under way pass as they should, and the ones that change rules (#1109 as it stands)
   go back to their worker.
8. **No new context.** The action is a step of the legacy `vataga/engine/run.py` beside `checks` and `merge base`, its
   pure part a function of `vataga/engine/rules.py` beside the other step helpers; nothing moves into a module
   (`docs/adr/0002-new-code-by-context.md`, decision 4).

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"]["rules"] and SPEC["repositories"] (Each) ["rules"]
"paths": Leaf("list", description="The folders (ending in `/`) and files of the rules a task may not change: it may only take "
                                  "`target_tag` out of the tags of its own examples. [] = no rules: no check, no `{rules}` part."),
"task_tag": Leaf("str", description="The tag that names a task's examples; `{number}` is the task's number."),
"target_tag": Leaf("str", description="The tag that keeps an example that is not built yet out of the run."),
```

```toml
[repository_defaults.rules]
paths = ["product/", "docs/adr/"]
task_tag = "@task-{number}"
target_tag = "@target"

[workflows."task".nodes."merge gate"]
next = "rules"                                   # was "merge"

[workflows."task".nodes.rules]
kind = "action"
do = "rules"
passes = ["ok"]
per = ["head"]
next = "merge"

[workflows."task".edges."rules: changed"]
from = "rules"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"
```

`task local` gets the same node between its `merge gate` and its `checkout gate` (`defaults.toml:1443-1452`: the
`merge gate` gets `next = "rules"`, the node `rules` has `next = "checkout gate"`) and the same edge
`[workflows."task local".edges."rules: changed"]`. Both are the only way into the merge of their workflow: no edge
leads to `merge`, `checkout gate` or `merge locally` (checked on `defaults.toml` at 5485722c).

### The action (`vataga/engine/run.py`, `vataga/engine/rules.py`)

```python
# run.py, ACTIONS
"rules": action("git", run_rules, "ok", "changed"),

def run_rules(ctx, step) -> Done: ...
    # paths = rules.paths of the repository; [] → Done("ok", head=head)
    # head = the head the merge takes (ctx.facts.head)
    # target = the branch the merge goes into, as `merge` takes it (`ctx.facts.wanted or ctx.facts.target`, run.py:809),
    #          as a ref: targets.ref_of(remote, target, base_from)
    # fork = ctx.git.fork_point(target, head)
    # changed = [p for p in ctx.git.changed_paths(target, head) if rules.under(p, paths)]
    # before = {p: ctx.git.text_at(fork, p) for p in changed}; after = {p: ctx.git.text_at(head, p) for p in changed}
    # own = {task_tag.format(number=n) for n in (number, epic)}: number = ctx.ref's task number;
    #       epic = int(ctx.tracker.epic_of(number)) when that is a number, else left out
    # found = rules.problems(own, target_tag, before, after)
    # Done("ok", head=head) when found == [], else Done("changed", {"problems": found}, head=head)

# rules.py: pure
def under(path: str, paths: list[str]) -> bool: ...     # `path` is one of `paths` or under a folder of them
def problems(own: set[str], target_tag: str, before: dict[str, str | None], after: dict[str, str | None]) -> list[str]: ...
    # one text per problem, in path then line order:
    #   "<path>: added" | "<path>: removed" | "<path>: changed" (a file that is no .feature)
    #   "<path>:<line>: changed" (a step, a title, a row, a tag other than target_tag)
    #   "<path>:<line>: lines added or removed" (a new or removed example or step)
    #   "<path>:<line>: turns on an example of another task" (target_tag out of an example without a tag of `own`)
    # <line> is the line at the head
def example_tags(text: str) -> list[tuple[int, list[str]]]: ...
    # (the line of a `Scenario`/`Scenario Outline`/`Example` keyword, the tags of its tag lines and of its `Rule` and
    #  `Feature`), so a tag on a line of its own counts as the example's
```

```python
# ports.py, Git
def text_at(self, rev: str, path: str) -> str | None: ...      # `git show <rev>:<path>`; None when the path is not there
def fork_point(self, base: str, head: str) -> str: ...         # `git merge-base <base> <head>`
```

A head with a `changed` result goes to the worker with `{"problems": [...]}` as the input of its next round, as
`checks: failed` does.

### The `{rules}` part (`vataga/engine/run.py`)

```python
def rules_part(ctx, role: str) -> str: ...
    # "" unless role in ("worker", "fixer", "reviewer") and an entry of rules.paths exists in the worktree
```

For the worker and the fixer:

```
The rules of this repository are <paths>. The examples tagged <task_tag> are the acceptance of this task: make them
pass and take <target_tag> out of their tags. Change nothing else there; when an example is wrong, ask. The engine
sends back a head that changes anything else there.
```

For the reviewer:

```
The rules of this repository are <paths>. A change there other than taking <target_tag> out of the tags of the
examples tagged <task_tag> is a `must`, and the verdict is `no_go`.
```

`vataga/shipped/roles/reviewer.md`, a new item at the end of `## What to look for`:

```markdown
6. A loosened step: a step definition that existing examples already use, changed so that it accepts more than it
   did, is a `must`. A task adds steps; it does not widen the ones others rely on.
```

### ADR 0001

- Decision 8 and decision 9 as the owner accepted them (`docs/adr/0001-a-design-is-a-pull-request.md`). Decision 9's
  last sentence reads: "Outside a design the engine still asks him about money, keys, infrastructure and, unless
  `merge_without_owner`, the merge of tasks." Decision 8's fix task is filed by whoever finds the broken rule: the
  architect, or a role through a finding (ADR 0008).

### Texts

- `docs/engine-settings.md`: a section on `rules` (decisions 1 to 3).
- `product/glossary.md`: **example**, **acceptance**, **rules** (the latter names `rules.paths`).

## Consequences

- A task whose examples are wrong cannot fix them: its worker asks, and the fix is a design pull request.
- `feat/sp-1109/...` as it stands goes back to its worker once #1145 is released (`product/README.md: changed`, the four
  removed tags, the retag); until then the reviewer's interim item says the same. `sp-1135`, `sp-1138` (on the
  examples of #1114) and `sp-1142` (on its own) pass.
- The loosened shared step of `sp-1138` is outside the rules' paths: only the review sees it (decision 4).
- A repository without `product/` or `docs/adr/` gets no check and no `{rules}` part, with the shipped settings.
- A design pull request is no task of the engine and is not checked; the owner's merge keeps the rules.
- `.github/workflows/pr.yml` is not changed.
