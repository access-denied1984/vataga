# 11. A run that did no work is no question

Status: accepted when the owner merges the pull request that adds this file. It amends decisions 4 and 9 of
`0003-a-question-reaches-whoever-can-answer-it.md` and decision 1 of `0006-a-task-is-cut-by-whoever-files-it.md`.

## Context

A worker may finish with `ask_owner` (`vataga/shipped/roles/worker.md:15`: "When it cannot be done as written, finish
with `ask_owner`"; `:13`: "a verdict is the way out"). In the workflow `task` any verdict but `done` and `failed` of the
worker goes to the answering role when there is one (`vataga/shipped/defaults.toml:809-813`, edge `worker: ask
orchestrator`, `order = 0`), else to the owner.

From 18 to 20 December the owner's machine logged 81 worker results `ask_owner`; 80 came from one model
(`codex-work:terra`). In about 40 the worker read a few files, committed nothing and asked how to go on: "How should the
unfinished implementation proceed?", "Who should complete the implementation of task 1122?". Their options were one
(`retry`, `continue-worker`, `reassign`), or one of them was "a worker goes on". The orchestrator answered `retry` or
`continue`, the same model got the same prompt and asked again: #1115 five times in a row, #1044 and #1122 twice each,
each run under a minute. The shape rule of a question (ADR 0003 decision 4) does not stop it: it refuses only an option
id of `inbox.actions` (`retry`, `stop`, `repin`, `defaults.toml:91`), and it sends a `retry` question back to the same
model as `invalid question`: the same loop.

On the same days the same model finished 259 of 303 later rounds (after a review) with `done`, and another model
finished the tasks it had given up. The work was doable; the run that asked did none and decided nothing.

## Decision

1. **A question of a role that writes code needs work or a decision.** A result in `roles.<r>.asks` (the role's own
   question, not a scheme's ask) of a role whose `writes_code` is true is **no progress** when all of these hold:
   - the run made no commit: the HEAD of its worktree after the run is the `commit` of its start entry;
   - the question has no `kind` (a question of the owner's kinds or a claim, ADR 0003 decision 6, is never no progress);
   - it offers fewer than two options, or one of its option ids goes on with the task: the id is in
     `questions.continue_ids` or starts with one of them followed by `-`.

   This is tested **before** the shape rule of ADR 0003 decision 4: a question that is no progress is no progress even
   when its shape is invalid (an option `retry`).
2. **No progress is a result, not a question.** It never reaches the answering role or the owner. The engine gives it a
   run as it gives `failed`: the role's node has the edge `<node>: no progress` back to itself, bounded as its `failed`
   edge, and the run counts toward the role's `rounds`. At the limit the owner gets the role's round-limit ask (ADR
   0003 decision 1).
3. **The run again prefers another model.** When a model is chosen for the role on a reference, a model whose last run
   of that role on that reference ended no progress goes to the end of the role's list. A run on that model with another
   result takes it back to its place. When no other model of the list is open the role runs on the same model again:
   that run counts toward `rounds` too, so a model that never makes progress ends at the round-limit ask, not in a wait.
4. **The role is told.** The prompt of the next run of the role on the reference says that the previous run ended no
   progress, which facts of decision 1 held, and that unfinished work is done in the run, not asked about.
5. **The worker's instructions** (`worker.md`): finish with `ask_owner` only for a decision you cannot make (the card's
   contract, scope or goal, a product meaning, a key, a fact about infrastructure), with at least two options; work you
   have not finished is not a question. "A verdict is the way out" goes. ADR 0006 decision 1 keeps "when it cannot be
   done as written, finish with `ask_owner`" for a card that cannot be done as written.
6. **The rule lives in the context `questions`** (ADR 0003 decision 9), beside the shape rule; it follows #1116, which
   makes that context.

## Contract

### Settings

| Key | Layer | Type | Shipped |
|---|---|---|---|
| `questions.continue_ids` | repository | list of str (option ids, `inbox.option_id`) | `["continue", "resume", "proceed", "retry", "reassign", "replan"]` |

Declared in `settings.SPEC`, `settings.schema.json`, `shipped/defaults.toml`.

### Context `questions` (`vataga/questions/domain`)

```python
NO_PROGRESS = "no progress"

@dataclass(frozen=True)
class Progress:
    committed: bool                 # the worktree's HEAD moved during the run
    continue_ids: tuple[str, ...]   # questions.continue_ids

def goes_on(option_id: str, continue_ids: tuple[str, ...]) -> bool:
    """The id is one of `continue_ids`, or one of them followed by "-" and more."""

def no_progress(data: dict, progress: Progress) -> tuple[str, ...]:
    """The facts of decision 1 that hold, in this order: "no commit", "no kind", then "fewer than two options" or
    "an option that goes on: <id>". Empty (the result is a question) unless all three kinds of fact hold."""
```

### Engine

- The start entry of a role run carries `commit`: the HEAD of its worktree when the run starts (today it carries `head`
  and `remote`, `run.py:1998-2002`).
- `run.role_recover`, for a role that writes code and a verdict in `roles.<r>.asks`, calls `questions.no_progress`
  before the result check. When it returns facts the result entry is `{"step": <node>, "result": "no progress",
  "data": {"facts": [...], "question": <the role's data>}, ...}`.
- `scheme_check.engine_results(live, role)` gives `no progress` beside `failed` for a role that writes code, so a guard
  may name it.
- In every shipped workflow with a `worker` or `fixer` node: the edge `<node>: no progress` (`to` the node, `order = 1`,
  `limit_of` the node, as its `failed` edge), and `&& result != 'no progress'` in the guard of each edge from that node
  to the answering role (`task` `worker: ask orchestrator`, `defaults.toml:809-813`; `epic` `:1777`; `task local`).
- `providers.choose(..., demote: tuple[str, ...] = ())`: the models in `demote` go to the end of the list after the
  model rules, before the open check. `run.demoted(ctx, role) -> tuple[str, ...]` reads the reference's journal for any
  subject; every `choose` of a role for a reference passes it (`run.py:1869`, `:1993`, `stand_actions.py:320`,
  `tools.py:106`), so every call sees the same choice.
- The prompt field `{no_progress}` of the worker and fixer prompts: empty, or "Your previous run ended no progress:
  <facts>. Finish the work in this run; ask only for a decision you cannot make, with two options or more."

## Consequences

- A model that keeps giving up costs one run per task before another model takes the task; the owner is asked only at
  the round limit.
- A worker with a real question and nothing written must give it a `kind` or two options that are not "go on".
- `questions.continue_ids` can miss a new wording ("keep-going"). The facts are journalled, so a miss shows, and the
  list is widened in the settings without code.
