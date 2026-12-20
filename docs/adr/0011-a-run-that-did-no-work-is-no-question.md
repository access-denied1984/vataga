# 11. A run that did no work is no question

Status: accepted when the owner merges the pull request that adds this file.

## Context

A worker may finish with `ask_owner` (`roles.worker.verdicts`, ADR 0006 decision 1). The engine takes any such result that
passes the shape check of a question (ADR 0003 decision 4, `inbox.question_of`) as a question: it goes to the answering
role, then to the owner.

From 18 to 20 December the owner's machine logged 81 worker results `ask_owner`; 80 came from one model
(`codex-work:terra`). In about 40 of them the worker read a few files, wrote nothing and asked how to go on: "How should
the unfinished implementation proceed?", "Who should complete the implementation of task 1122?". Their options were one
(`retry`, `continue-worker`, `reassign`) or one of them was "a worker continues". The orchestrator answered `retry` (or
`continue`), the same model got the same prompt and asked the same question again: #1115 five times in a row, #1044 and
#1122 twice each, all under a minute and with no commit. ADR 0003 decision 4 does not stop this: it refuses only an
option id that is one of `inbox.actions` (`retry`, `stop`, `repin`), and `continue`, `reassign`, `retry-worker` pass.

On the same days the same model finished 259 of 303 later rounds (after a review) with `done`, and another model
finished the tasks it had given up (99 `done` of the sonnet runs on those tasks). The work was doable; the run that
asked did none and decided nothing.

## Decision

1. **A question of a role that writes code needs work or a decision.** A result `ask_owner` (a role's question that is
   not a scheme's ask) is `no progress` when all of these hold:
   - the run made no commit: the worktree's HEAD is the commit it had when the run started (`started.commit`);
   - the question has no `kind` (a question of the owner's kinds or a claim, ADR 0003 decision 6, is never `no
     progress`);
   - it offers one option, or one of its option ids is in `questions.continue_ids`.

   `questions.continue_ids` is a list of ids that mean "a role goes on with the task" (shipped: `continue`, `resume`,
   `proceed`, `retry`, `reassign`, `replan`, and an id that starts with one of them and `-`, such as `retry-worker`).
   The rule is part of the context `questions` (ADR 0003 decision 9), beside the rule of a valid question.
2. **`no progress` is not a question.** It never reaches the answering role or the owner. It is a result of the role
   like `failed`: the node's edge `<node>: no progress` runs the role again, and the run counts toward the role's
   `rounds`. At the limit the owner gets the round-limit ask of the role, as for `failed` (ADR 0003 decision 1).
3. **The run again goes to another model.** When the role is started again on a task, a model whose last run of this
   role on this task ended `no progress` is left out of the choice while another model of the role's list is open. When
   no other model is open, the role waits for one as it waits for a pool today; it is not started on the same model.
   A run with another result (any result but `no progress`) clears the mark of its model.
4. **The role is told.** The next run's prompt says that the previous run ended `no progress` and why (the three facts of
   decision 1), and that unfinished work is not a question: a question is a decision only the owner can make.
5. **The worker's instructions** drop "a verdict is the way out" (`roles/worker.md`, "Boundaries") and say: finish with
   `ask_owner` only for a decision you cannot make (the card's contract, scope or goal, a product meaning, a key, an
   infrastructure fact); work you have not finished is done in this run, not asked about.

## Contract

- `questions.continue_ids`: list of str, repository layer, shipped as in decision 1. Declared in `settings.SPEC`,
  `settings.schema.json`, `shipped/defaults.toml`.
- The verdict `no progress` of a role whose `writes_code` is true; the shipped workflows `task`, `task local`, `epic`
  and every workflow with a `worker` or `fixer` node get the edge `<node>: no progress` back to the node (`return =
  true`), bounded as the node's `failed` edge.
- The start entry of a role run carries `commit` (the worktree's HEAD at the start); `role_recover` compares it with the
  HEAD after the run.
- `questions.domain`: `no_progress(question, commits_made, limits) -> list[str]` (the facts that hold, empty when the
  result is a question). `run.role_recover` calls it after the shape check of decision 4 of ADR 0003.
- The choice of a model (`providers.choose`) is given the task's runs (`TaskFacts.entries`, as for `tries` and
  `failures`) and leaves out the models of decision 3. The journal entry of a start records the models left out
  (`"skipped": {"<provider:model>": "no progress"}`).

## Consequences

- A model that keeps giving up costs one run per task, not one per round: the next run is on another model.
- A worker that has a real question and wrote nothing must give the question a `kind` or two options that are not "go
  on"; the examples of this design hold such questions to the same path as today.
- `questions.continue_ids` is a list of words and can miss a new wording ("keep-going"). The facts of decision 1 are
  journalled, so a miss shows in the report and the list is widened in settings, without code.
- The check of a red base (ADR 0012) and the bounded `checks: failed` edge (ADR 0003 decision 3) are separate: this ADR
  is only about a role's question.
