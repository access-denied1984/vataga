# 13. A task is worked step by step when it carries a plan

Status: accepted when the owner merges the pull request that adds this file. It amends decision 3 of
`0001-a-design-is-a-pull-request.md` (the `Tasks` table) and decision 4 of `0006-a-task-is-cut-by-whoever-files-it.md`
(whoever files a task also writes its plan and its size).

## Context

- **A worker run holds the whole task.** The node `worker` of `task` starts one agent with the card and the rules
  (`run.role_run`, `run.py:1960-2023`); the agent reads, writes and commits the whole task, then the engine reads its
  one result (`run.role_recover`, `:2088-2139`).
- **The models that fail, fail on long tasks.** The laptop's Qwen finished the small tasks of early December (#788, #808,
  #829) in 20–40 minutes and 30–40 tool calls; on the engine tasks of 17–19 December (#1146, #1152, #1191, #1192) it made
  100–140 calls and looped (10 of its 21 failed runs). `codex-work:terra` gave up 93 first rounds against 25 `done`, and
  finished 259 of 303 later rounds, which each fix a few named findings. A small piece of work with a named test is what
  both models do well.
- **Nothing says how big a task is or how it is built.** The size of a task (glossary) is one mechanism with one result;
  it says nothing of how many commits it takes or which model can carry it. The tracker label `size/s|m|l`
  (`cards.size_labels`, `defaults.toml:5296`) is made only by `split task`, which no shipped workflow uses (ADR 0006).
  Model rules can read a task's labels (`choice_facts.py:129`, `labels`), but no filer sets one.

## Decision

1. **A task may carry a plan.** Its body has a section `## Steps`: an ordered list, each item one step with its goal,
   the files it touches (`Files:`), the tests it turns green (`Green:`, test ids the repository's rerun command takes,
   ADR 0012) and, optionally, its size (`Size: s|m|l`). A step is one commit's worth of work: one goal, a test that shows
   it. A body without the section, or with one the engine cannot read, has no plan; an unreadable section is journalled
   as a note and the task is worked as today.
2. **The engine works a planned task one step per agent run, inside one run of the role.** The node `worker` is still
   visited once per round; within it the engine starts an agent for the first step not done, with a prompt that names
   that step, the steps before it (done) and the steps after it (not to be done now). The agent commits its step with the
   trailer `Step: <n>/<N>`. When the agent finishes with `done`, the engine checks the step (decision 3) and starts the
   next step's agent; after the last step the role's result is `done`, and the round goes on as today (push, review of the
   whole change). Any other verdict of a step's agent (`ask_owner`, `no progress` of ADR 0011, `failed`) is the role's
   result at once.
3. **A step is done when its commit is there and its tests pass.** A step is done when a commit since the round's fork
   point carries `Step: <n>/<N>` and the step's `Green:` tests pass, run with the repository's rerun command
   (`repositories.<r>.rerun`, ADR 0012) in the task's worktree. Without a rerun command only the commit is checked.
   A step whose tests fail is run again, at most `steps.tries` agent runs per step (shipped 2); then the role's result is
   `failed` with the step, its tests and their output, and the round goes on by `worker: failed` as today.
4. **Each step chooses its model.** The model of each step's agent is chosen anew, as a role's model is chosen today,
   with the step's size as the choice fact `size` (the step's `Size:`, else the task's size label, else `""`). A step on
   another model than the one before it reads the commits of the steps before it; it is told so in its prompt.
5. **The steps done are read from git.** The engine counts the steps done from the trailers of the commits between the
   round's fork point and the head (`Step: k/N` for k = 1, 2, … without a gap, N the plan's count). So a restarted daemon,
   a fresh round's branch (none done) and a later round after a review (all done) need no other record. When all steps
   are done, the worker's run is one agent run with the review's findings, as today.
6. **Whoever files a task writes its plan and its size.** A design's `Tasks` table gains the columns `Size` and `Steps`
   (the steps, or "—" for a task of one step); publishing writes them into the issue as the `## Steps` section and the
   size label. The triage role and the splitter (a remainder) write them likewise. The size of a task by its steps:
   `s` one step or one module, `m` two to four steps, `l` five or more steps or more than one context. A task filed
   without a plan is worked as today; open tasks are not rewritten.
7. **Which model may take which size is the machine's setting.** Model rules read `size` like any choice fact
   (`model_rules`); no shipped rule uses it.

## Contract

### Context `plan` (`vataga/plan/domain`, a new module of `product/contexts.md`'s `plan`)

```python
TRAILER = re.compile(r"^Step: ([1-9][0-9]*)/([1-9][0-9]*)$", re.M)
SIZES = ("s", "m", "l")

@dataclass(frozen=True)
class Step:
    number: int                 # 1-based, as listed
    goal: str                   # the item's first line
    files: tuple[str, ...]      # `Files:` paths, may be empty
    green: tuple[str, ...]      # `Green:` test ids, may be empty
    size: str | None            # `Size:`, one of SIZES

@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]     # at least one

def plan_of(body: str) -> tuple[Plan | None, tuple[str, ...]]:
    """The plan of a task body and the problems that made it unreadable: (None, ()) without a `## Steps` section,
    (None, problems) when the section is there but an item has no goal, a `Size:` not in SIZES, or a label line it does
    not know."""

def steps_done(messages: list[str], total: int) -> int:
    """How many steps are done: the largest k such that `Step: 1/total` … `Step: k/total` each appear in `messages`."""

def size_of(step: Step, labels: tuple[str, ...], size_labels: dict[str, str]) -> str:
    """The step's size, else the key of the task's size label (`cards.size_labels` read backwards), else ""."""
```

The section's form, the one the filers write and `plan_of` reads:

```markdown
## Steps
1. The parser reads a plan from the card body
   Files: vataga/plan/domain/steps.py, tests/plan/test_steps.py
   Green: tests/plan/test_steps.py::test_plan_of
   Size: s
2. …
```

### Settings

| Key | Layer | Type | Shipped |
|---|---|---|---|
| `steps.tries` | repository | int ≥ 1, agent runs per step | 2 |

### Engine

- `Git.messages(base: str, head: str) -> list[str]`: the full messages of the commits of `head` not on `base` (`git log
  --format=%B base..head`), no fetch. Declared in `ports.py`, done in `adapters/git.py`.
- `choice_facts`: the fact `size` (`"string"`, `tasked=True`): the `size` of `TaskFacts`; `TaskFacts` gains `size: str`
  (default `""`). `run.task_facts` passes it when the role is the worker and the subject has a plan, and also whenever a
  model rule reads `size` (`model_rules.reads_task`).
- The start entry of a step's agent run carries `"step": n` and `"steps": N` beside today's keys. `role_recover`, for a
  start entry with `step`: when the agent's verdict is `done`, it checks the step (decision 3) and either starts the next
  step's agent (a new start entry, the model chosen anew; `Pending(started=True)`), runs the same step again (a new start
  entry, `"try": t`), or settles the role's result. A start entry without `step` is read as today.
- The prompt field `{step}` of the worker prompt: empty without a plan or with every step done; else the step's number,
  count, goal, files and tests, the goals of the steps before it ("done, committed") and after it ("not now"), the
  trailer to write, and, on another try, the failed tests' output.
- The role's result after the last step: `done`, `data` as today plus `"steps": N`. After a step failed `steps.tries`
  times: `failed`, `data`: `{"reason": "step <n> of <N> did not pass its tests", "step": n, "tests": [...], "output":
  <tail>}`.
- `vataga/shipped/roles/worker.md`: "When the brief names a step, do that step only and commit it with its trailer";
  `triage.md` step 3 and `splitter.md` "A remainder": write `## Steps` and the size label by decision 6;
  `docs/adr/0001` decision 3 names the columns `Size` and `Steps`.

## Consequences

- A weak model gets one step and one named test at a time; a step it cannot do costs `steps.tries` runs of that step,
  not the task.
- One branch may hold commits of several models; the reviewer reviews the whole change, as today.
- A plan that is wrong (a step that cannot be done alone, a test that cannot pass until a later step) fails at that step;
  the worker's `failed` names the step, so the plan is what gets fixed.
- Tasks filed before this keep working as today until someone writes their plan.
