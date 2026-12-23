# 6. A task is cut by whoever files it

Status: accepted when the owner merges the pull request that adds this file. It withdraws decision 3 of
`0005-a-branch-is-named-once.md`.
Decision 6 (the implicit `else` edge) is changed by `0021-the-scheme-says-what-a-failure-does.md`.

## Context

- **The worker decides the size of its task.** The third item of its "Boundaries" is "Check the size first": when the
  card holds several independent mechanisms, the worker writes no code and finishes with `split` and the parts it sees
  (`vataga/shipped/roles/worker.md:14`, and "The result"). `roles.worker.verdicts` is
  `["done", "split", "ask_owner"]` (`vataga/shipped/defaults.toml:269`).
- **The split goes from one agent to another.** In the workflow `task` the edge `worker: split` leads to the node
  `splitter`, the splitter's `split` to `split task`, which files the parts as sub-tasks (`run.py` `ACTIONS["split task"]`,
  `run_split`), and the round ends `split into sub-tasks`. The ask `worker: split` puts the parts to the owner only when
  `cards.confirm` is `owner`; both repositories on the owner's machine set `none`. Nine interrupts of `task` carry terms
  on `result('worker: split')` and `result('splitter')`; two more terms of `task` name the step `split task`
  (`!passed('split task')` of `closed`, `defaults.toml:1130`; `visits('split task') == 0` of `setup`, `:1143`), and one of
  `task local` (`visits('split task') == 0` of `setup`, `:1861`). The workflow `task local` has no splitter: its
  `worker: split` goes to the ask `worker: split` and then to `split task`.
- **What it did on 17 December.** Design #1111 had cut its work into seven tasks, design #1112 into seven, and a critic had
  checked each cut three times. The engine took #1114 and #1121; both workers answered `split`, the splitter agreed, and
  the tasks became #1135–#1138 and #1139–#1141 with nobody asked. The parts of #1121 put the code (#1139, #1140) and its
  examples (#1141) in different pull requests, so the first two land unchecked by the examples the design wrote for them.
  On the owner's machine eleven tasks show a last round that ended `split into sub-tasks`: nine of vataga (#1114 among
  them) and two of rzd-pak.
- **The other ways a task is filed already cut it.** A design cuts its tasks (`docs/adr/0001-a-design-is-a-pull-request.md`,
  the `Tasks` table). The triage role files "one task per behaviour change" (`vataga/shipped/roles/triage.md`, step 3). A
  remainder, work an answer leaves outside its task (`data.remainder`, `vataga/shipped/roles/orchestrator.md:39-54`;
  `run.enter_remainder`), is cut into tasks by the splitter in `[workflows.remainder]`, which files them with `add tasks`,
  not `split task`.
- **The remainder path is off.** `remainders.workflow_of` fails when no enabled workflow has `works_on = "remainder"`
  (`vataga/engine/remainders.py:40-45`), and `run.enter_remainder` then only writes a note (`run.py:1893-1896`). The
  shipped `repository_defaults.workflows` (`defaults.toml:4872`) lacks `remainder`, its section says "Not enabled"
  (`:4735`), and the owner's machine sets `repository_defaults.workflows = ["task", "epic close"]`.
- **A result no edge routes goes to the owner** through the implicit `else` edge (`vataga/engine/scheme.py:280-282`;
  ADR 0003 keeps it).
- Decision 3 of ADR 0005 (a split part may name open tasks it depends on, `after`) and its task #1130 exist only for the
  parts of `split task`. A remainder's tasks have neither `needs` nor `after` (ADR 0005, "Split part").
- On 17 December the owner's machine took the worker's `split` away in its own settings: `roles.worker.verdicts`, the
  tables `[workflows.task.edges."worker: split"]` and `[workflows."task local".edges."worker: split"]` with
  `when = "false"`, and its own copy of `worker.md`. Those tables hold no `from`: once the shipped edge is gone they no
  longer merge into one, and the settings fail to load (`edges.worker: split from: required`). A fresh start has no
  old settings to fall back on (`vataga/engine/daemon.py:468`).
- **A pin keeps the scheme's structure only** (`vataga/engine/pin.py:15-16`): a round's verdicts and instructions are
  read live (`run.py:1663`). `pin.refusal` refuses a pin whose action this engine lacks (`pin.py:40-56`).

## Decision

1. **The worker does the task it is given, whole.** `roles.worker.verdicts` is `["done", "ask_owner"]`. Its instructions
   drop "Check the size first" and the `split` item of "The result", and say: implement the whole task as given; its size
   and its parts were decided before it reached you; when it cannot be done as written, finish with `ask_owner`.
2. **No shipped workflow cuts a task.** The workflow `task` loses the nodes `splitter`, `split task`,
   `split into sub-tasks`, `worker: split`, `splitter: round limit` and `split task: round limit`; `task local` loses
   `worker: split`, `split task` and `split into sub-tasks`. Every edge from or to them goes, and every interrupt term
   that names one of them: the nine terms on `result('worker: split')` and `result('splitter')` of `task`, `task`
   `closed` `!passed('split task')`, `task` `setup` `visits('split task') == 0`, and `task local` `setup`
   `visits('split task') == 0`. With those gone `task`, `task local`, `remainder` and `epic` load and pass the scheme
   check (28 warnings, as on master). `[workflows.remainder]` stays.
3. **The splitter only cuts a remainder.** `roles.splitter.verdicts` is `["remainder", "refuse", "invalid result"]` and its
   `passes` `["remainder", "refuse"]`; `splitter.md` drops "When to split", the `split` result and its example, and its
   description says it turns a remainder into tasks.
4. **Whoever files a task cuts it, by one rule:** a task is one mechanism and has one result; its code and the examples
   that check it land in one pull request. The rule is the glossary's **size of a task**; the triage role's step 3 and the
   splitter's remainder section name it.
5. **A task too big for one pull request is a question.** The worker asks with `ask_owner`. The answering role
   (`questions.answered_by`) or the owner answers; the orchestrator's answer may leave the rest as a `remainder`, which the
   engine enters into `[workflows.remainder]` (`run.enter_remainder`); its tasks are filed by `add tasks`, and
   `cards.confirm` decides whether the owner confirms them first. The remainder path is turned on: the shipped
   `repository_defaults.workflows` gains `remainder` (its section no longer says "Not enabled"), and at the release of
   #1142 the machine's `repository_defaults.workflows` gains `remainder` too. The orchestrator's instructions say to
   answer a task too big this way. No other code is built for it.
6. **A worker that answers `split` anyway** gives a result no edge routes and goes on by the implicit `else` edge: with
   an answering role set (`questions.answered_by`, as on the owner's machine) it goes to that role first, otherwise to
   the owner. No task is filed.
7. **Decision 3 of ADR 0005 is withdrawn.** Its rule "A part of a split can wait for an open task" leaves
   `product/queue/stacking.feature`; its task #1130 is closed as not planned once this merges. The contract it declared
   (`after`, `shown`, `blocks`, the problems) is not built.
8. **Open rounds keep their scheme's structure.** A pin keeps the nodes and edges of a round begun before this change
   (`pin.py:15-16`); its verdicts and instructions are read live (`run.py:1663`). So a pinned round may still pass the
   old split path, but with the new verdicts: a pinned round waiting at `splitter` is told it may answer only `remainder`
   or `refuse`, and ends at `splitter: round limit` with the owner. No migration.
9. **What stays in the engine:** the action `split task` (`run_split`), the check of a `split` in `cards_check`, and the
   tracker port's `split`. No shipped workflow uses them any more; a repository's own workflow still may, and it must
   then add `split` back to the role's `verdicts` too (the scheme check refuses a `result == 'split'` the role's verdicts
   lack). Keeping the action `split task` is required: `pin.refusal` refuses a pin whose action is gone
   (`pin.py:40-56`), and the rounds of decision 8 hold it. Removing them is not part of this change.
10. **The machine's override goes in the same step as the update.** At the release of #1142, before the daemon
    restarts on its code, the machine's two `worker: split` edge tables and its `roles.worker.verdicts` are removed and
    `remainder` is added to its `repository_defaults.workflows` (decision 5); the agent that releases does it. The
    machine's `roles.worker.verdicts` already lacks `split`, so removing the edge tables is safe then; left in place they
    stop the settings from loading. The machine's own `worker.md` already has the new text.

## Contract

### Settings (`vataga/shipped/defaults.toml`)

```toml
[roles.worker]
verdicts = ["done", "ask_owner"]

[roles.splitter]
verdicts = ["remainder", "refuse", "invalid result"]
passes = ["remainder", "refuse"]
```

```toml
[repository_defaults]
workflows = ["task", "pr comments", "pr review", "mention", "remainder"]
```

- `[workflows."task"]` and `[workflows."task local"]`: the nodes and edges of decision 2 are removed; no node or edge is
  added. No edge, interrupt or `again_when` names them any more. The interrupt terms removed:
  - `task`: the nine terms on `result('worker: split')` and `result('splitter')`;
  - `task` `closed`: `!passed('split task')` (`defaults.toml:1130`);
  - `task` `setup`: `visits('split task') == 0` (`:1143`);
  - `task local` `setup`: `visits('split task') == 0` (`:1861`).
- `[workflows.remainder]`: the comment "Not enabled: list `remainder` …" (`:4735`) says it is enabled by default.
- `cards.confirm` keeps its meaning for a remainder (`owner yes on cards` in `[workflows.remainder]`).

### The machine's settings, at the release of #1142

Removed before the daemon restarts on the new code: `[workflows.task.edges."worker: split"]`,
`[workflows."task local".edges."worker: split"]` and `roles.worker.verdicts`. Added: `remainder` in
`repository_defaults.workflows`.

### Role instructions

- `vataga/shipped/roles/worker.md`, "Boundaries": "Check the size first …" becomes "Implement the whole task as it is given.
  Its size and its parts are decided before it reaches you: never propose to cut it. When it cannot be done as written,
  finish with `ask_owner` (see "Asking the owner")." "The result": "the verdict is one of `done`, `ask_owner`"; the
  `split` item goes.
- `vataga/shipped/roles/splitter.md`: the description, the first paragraph and "When to split" speak only of a remainder;
  the `split` result and its example go; "A remainder" names the size of a task.
- `vataga/shipped/roles/triage.md`, step 3: "One task per behaviour change" names the size of a task.
- `vataga/shipped/roles/orchestrator.md`, "What you do not do", gains one line: when a worker asks because its task is too
  big by the size of a task, answer which part to do now and leave the rest as a `remainder`.

### Stale texts updated

- `docs/engine-settings.md:559-570` ("The role `splitter` in the scheme `task`") and `:67` (`cards.confirm = "none"`
  as a standing yes for `split task`): the splitter of `task` is gone; a standing yes for `split task` holds only in a
  repository's own workflow.
- `vataga/shipped/defaults.toml:337-338` (the comment of `[roles.splitter]`) and `:427` (the comment of the node
  `splitter` of `task`, which goes).
- `vataga/engine/run.py:35-36`, the module docstring on `worker: split` and `split task`.
- ADR 0005, "Split part" (`0005-a-branch-is-named-once.md:208-221`): marked withdrawn (done in this pull request).

### Tests that follow

- The fixtures `tests/schemes/task.toml`, `tests/schemes/task_local.toml` and `tests/schemes/probe.toml` carry
  `worker: split`; they lose it as the shipped schemes do.
- `tests/engine/test_scheme_task.py` and `tests/engine/test_migrations.py` follow, and about 17 other modules that name
  the worker's `split`, the splitter of `task` or `split task`.
- `run_split` (`tests/engine/test_run_split.py`) keeps a fixture scheme of its own that still routes a `split` to
  `split task`, so the action stays tested.
