# 7. A task does not change the rules

Status: accepted when the owner merges the pull request that adds this file.

## Context

- **The rules are written by designs, and nothing stops a task from rewriting them.**
  - A design pull request writes the rules: the examples of `product/**/*.feature`, `product/glossary.md`,
    `product/contexts.md`, `product/README.md` and the ADRs of `docs/adr/` (`docs/adr/0001-a-design-is-a-pull-request.md`).
    A task's contract is its examples; it is done when they run without `@target` and pass (ADR 0001, decision 5).
  - No task with `@target` examples has reached `master` yet: every `@task-<n>` example on `master` is still `@target`.
  - Task branches under way already diverge:
    - `feat/sp-1109/check-context-import-boundaries-in-tests`, a part of #1105, removes the whole line
      `@target @task-1105`, task tag included, and adds a section to `product/README.md`;
    - the parts of #1114 (`feat/sp-1135-…`, `feat/sp-1138-…`) turn `@target @task-1114` into `@task-1114`, as
      intended.
- **The roles are not told.** `vataga/shipped/roles/worker.md` and `reviewer.md` say nothing about examples or
  `@target`: the worker reads "the acceptance" of its card, the reviewer checks the card.
- **CI cannot see the base.** `.github/workflows/pr.yml` checks out with `actions/checkout@v4` and its default depth
  (one commit, the PR's merge commit; the base branch is not fetched) and runs `python -m pytest -q -n auto`.
- **The line between a design and a task is not written down**, nor what the owner is asked during a design: so far the
  owner gave a separate yes for each push, pull request and filing.

## Decision

1. **A check in CI on every pull request that is not a design pull request** (its branch does not start with
   `design/`): the pull request may change `product/` and `docs/adr/` only by turning a line `@target @task-<n>` into
   `@task-<n>`, for the examples of its own task. `<n>` is the task's number read from the branch (`sp-<n>`).
   - Any other change there fails the check, with a message that rules change only through a design pull request:
     an example's steps, a new or removed example, a glossary row, an ADR, `product/README.md`, `product/contexts.md`,
     removing the `@task` tag, turning on another task's examples.
   - A branch with no task number may change none of it.
   - `tests/product/plain_words.txt` and the step code in `tests/product/` are not rules and stay free.
2. **The worker and the reviewer are told** in their instructions that the examples tagged with their task are its
   acceptance. The worker makes them pass and removes their `@target`, and never edits them or any other rule. The
   reviewer gives `no_go` when a task changes the rules.
3. **A design or a task** is decided by what changes, in ADR 0001 (its decision 8): a change of behaviour or of a
   decision is a design pull request; a fix of code that breaks a rule already written is a task filed at once.
4. **What the owner is asked** during a design is written in ADR 0001 (its decision 9): questions of product meaning
   and the merge of a design pull request, nothing else.
5. The check is test code under `tests/product/`, not a context: it adds no module to `product/contexts.md`.

## Contract

### Where the check lives

```python
# tests/product/rules_guard.py: the check, without pytest
RULES = ("product/", "docs/adr/")       # the folders of the rules; every file under them is a rule
DESIGN = "design/"                      # the prefix of a design branch
MESSAGE = ("rules change only through a design pull request "
           "(a branch design/<topic>, docs/adr/0001-a-design-is-a-pull-request.md)")

def task_number(branch: str) -> int | None: ...
    # the <n> of the first path segment `sp-<n>` (`feat/sp-12/fix-the-list`, `feat/sp-312`, `feat/sp-966/l5-r2`,
    # `feat/sp-1135-part`); None when the branch has none (`fix-the-list`, `dependabot/pip/x`)
def problems(branch: str, before: dict[str, str], after: dict[str, str]) -> list[str]: ...
    # pure: `before` and `after` are {path: text} of every file under RULES at the base and at the head;
    # [] for a design branch; else one line per problem, in the order of the paths and lines
def rules_at(repository: Path, rev: str) -> dict[str, str]: ...
    # `git ls-tree -r --name-only <rev> -- product docs/adr` and `git show <rev>:<path>` for each
def check(repository: Path, base_ref: str, branch: str, head: str = "HEAD") -> list[str]: ...
    # problems(branch, rules_at(merge base), rules_at(head)); the merge base is `git merge-base origin/<base_ref> <head>`.
    # Raises RulesBaseMissing(f"the base origin/{base_ref} is not fetched: the checkout of pr.yml needs fetch-depth: 0")
    # when `origin/<base_ref>` is not there
```

```python
# tests/product/test_rules_guard.py: the run in CI and the unit tests of rules_guard
def test_a_task_does_not_change_the_rules(): ...
    # base_ref = GITHUB_BASE_REF, branch = GITHUB_HEAD_REF;
    # skipped with "not a pull request: GITHUB_BASE_REF is not set" when GITHUB_BASE_REF is empty or unset;
    # fails with the message below when check() finds a problem, and with RulesBaseMissing's text when the base is missing
def test_the_pr_workflow_fetches_the_base(): ...
    # the checkout of the job `tests` in .github/workflows/pr.yml has `fetch-depth: 0`
```

The steps of the examples (`tests/product/steps/rules_steps.py`) build a scratch git repository with a remote
`origin`, a base branch and a branch, and call `check()`; they set `GITHUB_BASE_REF` and `GITHUB_HEAD_REF` only for the
example of the run outside a pull request.

### How it finds the base and the branch in CI

- `.github/workflows/pr.yml`, job `tests`: the checkout gets `with: fetch-depth: 0`, so `origin/<base>` and the history
  down to the merge base are there. The job runs the check as part of `python -m pytest -q -n auto`; no step is added.
- On a `pull_request` event GitHub sets `GITHUB_BASE_REF` (the branch the PR goes into: `master`, a blocker's branch, an
  epic branch) and `GITHUB_HEAD_REF` (the PR's branch, as named in its repository). The checkout is the PR's merge
  commit (`refs/pull/<n>/merge`).
- **What it compares:** the files under `product/` and `docs/adr/` at the merge base of `origin/<GITHUB_BASE_REF>` and
  `HEAD` with the same files at `HEAD`, as committed. For the merge commit the merge base is the base's head the PR
  was merged onto, so the difference is the PR's own change: commits of other PRs that reached the base are not in it,
  a stacked PR is compared with its blocker's branch, and a PR retargeted after its blocker merged is compared with the
  target.

### What it compares

For a branch that starts with `design/`: nothing, the check passes. For any other branch, with `n = task_number(branch)`:

- a file under `product/` or `docs/adr/` that is only at the head: `<path>: added`;
- a file that is only at the base: `<path>: removed` (a rename is both);
- a changed file that is not a `.feature` (`product/glossary.md`, `product/README.md`, `product/contexts.md`, an ADR):
  `<path>: changed`;
- a changed `.feature`: its lines are matched (`difflib.SequenceMatcher` over the lines of the base and of the head):
  - lines inserted or deleted, or a replaced run of a different length: `<path>:<line>: lines added or removed`;
  - a replaced line, one for one, is allowed only when the base line is a tag line that holds `@target` and `@task-<n>`,
    and the head line is the same line with the tag `@target` taken out: the same indentation and the other tags in the
    same order (`    @target @task-12` → `    @task-12`; `  @target @task-12 @live` → `  @task-12 @live`);
    - the same change of a line without `@task-<n>`: `<path>:<line>: turns on an example of another task`;
    - the same change on a branch with no task number: `<path>:<line>: the branch names no task`;
    - any other replaced line (a step, a title, a table row, a tag line that loses its `@task-<n>` or gains a tag):
      `<path>:<line>: changed`.

  `<line>` is the line's number at the head (for deleted lines, the number of the head line they stood before).
- `tests/product/plain_words.txt`, `tests/product/**/*.py` and everything else outside `product/` and `docs/adr/` are
  not read.

### Its failure message

```
<branch> changes the rules; rules change only through a design pull request (a branch design/<topic>, docs/adr/0001-a-design-is-a-pull-request.md):
  <problem>
  <problem>
```

For example:

```
feat/sp-1109/check-context-import-boundaries-in-tests changes the rules; rules change only through a design pull request (a branch design/<topic>, docs/adr/0001-a-design-is-a-pull-request.md):
  product/README.md: changed
  product/architecture/boundaries.feature:7: lines added or removed
```

### Locally, outside a pull request

With `GITHUB_BASE_REF` empty or unset the test is skipped with the reason
`not a pull request: GITHUB_BASE_REF is not set`, so the normal run on a machine, in a task's worktree or under
`task local` never fails on it: there the base is not known, and comparing with `origin/master` would show the work of
other tasks on an epic branch or a blocker's branch. To run it by hand:
`GITHUB_BASE_REF=master GITHUB_HEAD_REF=feat/sp-12/fix-the-list python -m pytest tests/product/test_rules_guard.py -n0`.

### The roles' instructions

`vataga/shipped/roles/worker.md`, a new item of `## Boundaries` after the one about the card's contract:

```markdown
- The examples tagged with your task (`@task-<n>` in `product/**/*.feature`) are its acceptance. Make them pass and
  remove their `@target`: that is the only change you make in `product/` and `docs/adr/`. Never edit an example, the
  glossary, the contexts, the product README or an ADR; when one is wrong, finish with `ask_owner`. The check of every
  pull request fails on any other change of the rules.
```

`vataga/shipped/roles/reviewer.md`, a new item at the end of `## What to look for`:

```markdown
6. The rules: the examples tagged with the task (`@task-<n>`) are its acceptance, and they run without `@target`. A
   change in `product/` or `docs/adr/` other than removing `@target` from them is a `must`: rules change only through
   a design pull request.
```

## Consequences

- A task whose examples are wrong cannot fix them: its worker asks, and the fix is a design pull request.
- `feat/sp-1109/check-context-import-boundaries-in-tests` fails the check as it stands: it drops the tag
  `@task-1105` and adds a section to `product/README.md`.
- A part of a split task works on a branch with the part's number, so it cannot turn on the examples tagged with the
  split task. No task is split any more once #1142 lands (ADR 0006), so the check has no case for parts: its task
  waits for #1142 and for the parts now under way (#1109, #1110, #1135–#1141) to reach `master`.
- An epic's branch (`epic_branch` on) names no task; its pull request into the target carries the changes its members'
  pull requests already passed the check with. A branch that is an epic's branch may therefore turn on the examples of
  any task, and changes nothing else. `epic_branch` is off in the shipped settings.
- A fix of a glossary row's `Name in code` after a rename in code is a design pull request.
- The check's own code (`tests/product/rules_guard.py`, `test_rules_guard.py`) is not a rule: a task may change it,
  and only the review sees a change that weakens it.
