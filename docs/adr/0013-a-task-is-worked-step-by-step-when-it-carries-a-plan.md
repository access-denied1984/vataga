# 13. A task is worked step by step when it carries a plan

Status: accepted when the owner merges the pull request that adds this file. It amends decision 3 of
`0001-a-design-is-a-pull-request.md` (the `Tasks` table) and decision 4 of `0006-a-task-is-cut-by-whoever-files-it.md`
(whoever files a task also writes its plan and its size), and decision 1 of ADR 0006 ("the worker does the task it is
given, whole": a planned task is given to it one step at a time).
A step's `done` with files in no commit is `not committed` before decision 2 looks at it, and the run after it is no try of the step
(`0019-done-means-committed.md`).
In decision 2 the last step leads to the review and not to `push` (`0023-a-branch-is-pushed-after-its-review.md`).

## Context

- **A worker run holds the whole task.** The node `worker` of `task` starts one agent with the card and the rules
  (`run.role_run`, `run.py:1960-2023`); the agent reads, writes and commits the whole task, and the engine reads its one
  result (`run.role_recover`, `:2088-2139`). The card's whole body is in the prompt (`works_on.task_describe`,
  `works_on.py:163`).
- **The models that fail, fail on long tasks.** The laptop's Qwen finished the small tasks of early December (#788, #808,
  #829) in 20–40 minutes and 30–40 tool calls; on the engine tasks of 17–19 December (#1146, #1152, #1191, #1192) it made
  100–140 calls and looped (10 of its 21 failed runs). `codex-work:terra` gave up 93 first rounds against 25 `done`, and
  finished 259 of 303 later rounds, which each fix a few named findings. A small piece of work with a named test is what
  both do well.
- **A role's visits are its rounds.** The limit of a role node is its role's `rounds` (`interpret.limit`,
  `interpret.py:204-211`), counted as the node's visits (`replay.Replay.visits`, `replay.py:131`). A run per step as an
  ordinary visit would spend the worker's rounds and stop a task of four steps at `worker: round limit`. An interrupt's
  excursion (`via`) is no visit (`replay.py:116-123`), but it is not on the path either, so the next step could not be
  routed from it.
- **Nothing says how big a task is.** The size of a task (glossary) is one mechanism with one result. The tracker label
  `size/s|m|l` (`cards.size_labels`, `defaults.toml:5296`) is made only by `split task`, which no shipped workflow uses
  (ADR 0006); `add tasks`, which triage and the splitter of a remainder file through, gives every card the node's fixed
  `args.labels` (`run.py:421`, `:444-448`). Model rules read a task's labels (`choice_facts.py:129`), but no filer sets
  one.

## Decision

1. **A task may carry a plan.** Its body has a section `## Steps`: an ordered list, each item one step with its goal, the
   files it touches (`Files:`), the tests that show it (`Green:`, at least one pytest id) and, optionally, its size
   (`Size: s|m|l`). An example is named by its test id, and its step's commit takes its `@target` off (ADR 0001 decision
   5). A body without the section has no plan. A section the engine cannot read is noted once per body (the note carries
   the body's hash) and the task is worked as without a plan.
2. **Each step is an ordinary run of the worker that does not count as a round.** The worker's run on a planned task with
   a step not done is given that step (decision 6). Its verdict `done` becomes the engine's result **`step`**: a commit
   since its start is required (`done` with the head where it started is `failed`, "the step made no commit"); a question
   is read as any worker's, ADR 0011 included, measured from the step run's own start `commit`. `worker: step` goes to the
   action **`step tests`**. Its `passed` goes back to `worker` while a step is left, and to the review after the last one (ADR 0023); its
   `failed` goes back to `worker` for the same step while the step has tries left (`steps.tries`, shipped 2). These two
   edges back to `worker` are **uncounted**: the visit they make is on the path, but does not count toward the node's
   limit. The loop has a hard bound: at most `N × steps.tries` uncounted visits of `worker` per round (N the plan's steps),
   the runs after a `not committed` aside; past it, `step tests: next step` and `step tests: again` do not hold and the counted `step tests: failed` (or, for a
   `passed`, the counted `step tests: bound`) is taken, so a step whose commit keeps vanishing still ends at the round
   limit. When the step's tries are spent, `step tests: failed` goes back to `worker` as a counted return (`limit_of =
   "worker"`), like `worker: failed`. So a planned task spends a round only on a step that failed its tries, on a review's
   changes, and as today otherwise; the review sees the whole change after the last step.
3. **A step is done when its check passed on a commit the head still holds.** The action `step tests` runs the step's
   `Green:` ids with the repository's rerun command (`repositories.<r>.rerun`, ADR 0012), as a command run of the step
   under the same isolation, timeout and output rules as the reruns of ADR 0012: each id must be reported `PASSED`
   (`checks.outcome_from`); an id reported nowhere failed. Without a rerun command the result is `passed` with the note
   "no rerun command". The steps done are the `step tests` results `passed` of the task's **whole journal** (every round)
   for this plan (the plan's key) whose `commit` the **local HEAD** of the task's worktree still holds (`Git.contains`;
   step commits stay local until `push`, so the remote head `facts.head` would hold none). So a restarted daemon and a later round (all held) give the right steps. The steps are read from the local
   HEAD whatever happened to the round: a stop whose cleanup removed the task's worktree and local branch (`run.py:835-848`)
   leaves no step commit, since none is pushed before the last step, so the restarted task starts its steps again, as a
   fresh branch does; a restart that keeps the branch (`keep_branch`) keeps only the remote branch, which holds no step
   commit, so it starts them again too. Where the cleanup keeps the worktree (another reference keeps it,
   `run.py:2970-2973`; an epic not delivered, `:838-841`), the held step commits count and the steps go on. A plan
   changed in the body has another key: its steps start again. One function decides the done steps and the next step;
   the facts, the step a run is given and the choice's `size` all call it.
4. **The trailer is for the reader.** Each step's commit carries `Step: <n>/<N>`; the reviewer and the owner see the steps
   in the history. The engine does not count steps by it.
5. **Each step chooses its model.** A step is an ordinary role run, so it is chosen, readied, started and recorded as any
   worker run is (`role_ready`, `role_run`, `role_recover`): isolation, the model wait, a managed model, hold mode, the
   journal's end entry, `outcomes` and usage hold as today. The choice fact `size` is the size of the step the run is given
   (its `Size:`, else the task's size label, else `""`); `run.task_facts` reads the step from the journal by decision 3,
   so every choice of one start sees the same step.
6. **The step's prompt holds the step, not the task.** The worker prompt's field `{step}` names the step's number, count,
   goal, files, tests and trailer, the goals of the steps done, and, on another try, the failed tests and their output.
   `{about}` holds the card without its `## Steps` section. With every step done, `{step}` is empty and `{about}` whole, so
   a round after a review is one run with the findings, as today.
7. **Whoever files a task writes its plan and its size.** A design's `Tasks` table gains the columns `Size` and `Steps`;
   publishing writes them into the issue as the size label and the `## Steps` section. The triage role and the splitter (a
   remainder) give each card a `size` and a body with `## Steps`; `add tasks` turns a card's `size` into its label through
   `cards.size_labels`. The sizes: `s` one step or one module, `m` two to four steps, `l` five or more steps or more than
   one context. Tasks filed before are not rewritten; without a plan a task is worked as today.
8. **Which model may take which size is the machine's setting.** Model rules read `size` like any choice fact; no shipped
   rule uses it.

## Contract

### Context `plan` (`vataga/plan/domain`)

```python
SIZES = ("s", "m", "l")

@dataclass(frozen=True)
class Step:
    number: int                 # 1-based, as listed
    goal: str                   # the item's first line
    files: tuple[str, ...]      # `Files:` paths, may be empty
    green: tuple[str, ...]      # `Green:` pytest ids, at least one
    size: str | None            # `Size:`, one of SIZES

@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]     # at least one
    key: str                    # sha256 of the section's text, first 12 hex digits

def plan_of(body: str) -> tuple[Plan | None, tuple[str, ...]]:
    """(None, ()) without a `## Steps` section; (None, problems) when an item has no goal, no `Green:`, a `Size:` not in
    SIZES, or a label line other than Files, Green, Size; else (plan, ())."""

def without_steps(body: str) -> str:
    """The body without its `## Steps` section."""

def size_of(step: Step | None, labels: tuple[str, ...], size_labels: dict[str, str]) -> str:
    """The step's size, else the key whose label the task has (`cards.size_labels` read backwards), else ""."""
```

The section, as the filers write it:

```markdown
## Steps
1. The parser reads a plan from the card body
   Files: vataga/plan/domain/steps.py, tests/plan/test_steps.py
   Green: tests/plan/test_steps.py::test_plan_of
   Size: s
```

### Scheme

- `Edge` gains `counts: bool = True` (key `counts` in `EDGE_KEYS`). The decision a `counts = false` edge leads to carries
  `uncounted`; the start and result entries of that visit carry `"uncounted": true` (`record` copies it from the start
  entry, as it copies `via` and `answers`, `run.py:2449-2450`); `Replay` puts the visit on the path and in the history but
  does not add it to `visits`.
- Facts of the task (fields of `ports.Facts`, filled in `works_on.task_facts`, registered in `fact_registry` with the
  cost of `git.contains`), all from `plan.progress(plan, passed_entries, contains)`:
  - `steps_left: int`: steps of the plan not done (0 without a plan);
  - `step_tries: int`: worker runs given the current step in this round since its last `passed` (a worker `failed`
    counts, a lost run and the run after a `not committed` do not);
  - `steps_bound: bool`: the round's uncounted visits of `worker`, the runs after a `not committed` aside, are below
    `N × steps.tries`;
  - `steps_tries: int`: the setting.
- `plan.progress(plan: Plan, passed: list[tuple[int, str]], holds: Callable[[str], bool]) -> Progress` with
  `Progress(done: tuple[int, ...], next: Step | None)`: `passed` is `(step, commit)` of the journal's `step tests`
  results `passed` for `plan.key`; `holds(commit)` is `Git.contains(commit, <local HEAD>)`.
- `[workflows."task"]` and `[workflows."task local"]`:
  - node `step tests`: `kind = "action"`, `do = "step tests"`, `passes = ["passed"]`, `next` the worker node's own
    `next` (`review gate`, ADR 0023);
  - edge `worker: step`: `from = "worker"`, `to = "step tests"`, `when = "result == 'step'"`, `order = 0`;
  - edge `step tests: next step`: `to = "worker"`, `when = "result == 'passed' && steps_left > 0 && steps_bound"`,
    `counts = false`;
  - edge `step tests: bound`: `to = "worker"`, `when = "result == 'passed' && steps_left > 0"`, `order = 1`, `return =
    true`, `limit_of = "worker"`;
  - edge `step tests: again`: `to = "worker"`, `when = "result == 'failed' && step_tries < steps_tries && steps_bound"`,
    `counts = false`;
  - `step tests` results `none` (no step to check) and `changed` (the worktree moved under the run, as `checks`) go to
    `worker` as a counted return (`limit_of = "worker"`);
  - edge `step tests: failed`: `to = "worker"`, `when = "result == 'failed'"`, `order = 1`, `return = true`,
    `limit_of = "worker"`;
  - the guard of `worker: ask orchestrator` adds `&& result != 'step'`.

### Engine

- `run.role_recover`: for the worker given a step (`"plan_step": n` in its start entry), the verdict `done` with a commit since
  the start's `commit` becomes `step`, data `{"plan_step": n, "steps": N, "plan": key, "commit": <local HEAD>}` plus the role's data;
  without one, `failed`.
- `ACTIONS["step tests"]`: start entry `{"started": "step tests", "runs": "command", "plan_step": n, "plan": key,
  "tests": [...], "commit": <local HEAD>, "folder": ...}`; result `passed` / `failed` with `data` `{"plan_step", "plan", "commit", "tests":
  {id: outcome}, "tail"}`, or `none` (no step to check).
- `run.task_facts` gives `TaskFacts.size` for the worker whenever the subject has a plan, and whenever a model rule reads
  `size`. `choice_facts`: the fact `size` (`"string"`, values `SIZES` and `""`, `tasked=True`).
- The worker's start entry carries `"plan_step": n, "steps": N, "plan": key` when it is given a step (`plan_step`, not
  `step`, which names a node in the journal).
- `scheme_check.engine_results` gives `step` to a role node that has an edge on `result == 'step'`.
- `outcomes`: a `step` result is no verdict on a model; `_judge` judges only the run with the round's last commit, so
  the choice facts `tries` count every step run and `failures` only the judged one.
- `pr_body.summary_of` joins the summaries of the round's `step` results and its last `done` in order.
- `add tasks`: a card may carry `size` (one of `SIZES`; another value is a problem of the card, as today's card checks);
  its label is `cards.size_labels[size]`, beside `args.labels`; a label the repository lacks is made without it, with a
  notice, as `split task` does (`run.py:312`): `Tracker.create_task` raises `MissingLabels(names)` before making anything
  when a wanted label is missing (as `Tracker.split` does, `ports.py:242`; today it raises a plain `TrackerError`,
  `:243`), and `add tasks` then makes the card without that label and notes it. The texts of `cards.size_labels` (`settings.py:172`,
  `defaults.toml:5296`) say both actions read it.
- Settings: `steps.tries` (repository, int ≥ 1, shipped 2), in `settings.SPEC`, the schema and `defaults.toml`. A lost
  run of a step (ADR 0004) is no try.
- Role texts: `worker.md` ("When you are given a step, do that step only, commit it with its trailer, and take the
  `@target` off the examples it names"); `triage.md` step 3 and `splitter.md` "A remainder" (a card's `size` and its
  `## Steps`, by decision 7); `docs/adr/0001` decision 3 (the columns `Size` and `Steps`).

## Consequences

- A weak model gets one step and its tests at a time; a step it cannot do costs `steps.tries` runs of that step, then one
  round.
- A branch may hold commits of several models; the reviewer reviews the whole change.
- A wrong plan fails at its step, and the worker's `failed` names it, so the plan is what gets fixed.
- `uncounted` is a new kind of visit: a workflow that marks an edge `counts = false` must bound the loop itself (here by
  `steps_bound`).
