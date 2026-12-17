# 6. A task is cut by whoever files it

Status: accepted when the owner merges the pull request that adds this file. It withdraws decision 3 of
`0005-a-branch-is-named-once.md`.

## Context

- **The worker decides the size of its task.** Its instructions start with "Check the size first": when the card holds
  several independent mechanisms, the worker writes no code and finishes with `split` and the parts it sees
  (`vataga/shipped/roles/worker.md`, "Boundaries" and "The result"). `roles.worker.verdicts` is
  `["done", "split", "ask_owner"]` (`vataga/shipped/defaults.toml:269`).
- **The split goes from one agent to another.** In the workflow `task` the edge `worker: split` leads to the node
  `splitter`, the splitter's `split` to `split task`, which files the parts as sub-tasks (`run.py` `ACTIONS["split task"]`,
  `run_split`), and the round ends `split into sub-tasks`. The ask `worker: split` puts the parts to the owner only when
  `cards.confirm` is `owner`; both repositories on the owner's machine set `none`. Nine interrupts of `task` carry terms
  on `result('worker: split')` and `result('splitter')`. The workflow `task local` has no splitter: its `worker: split`
  goes to the ask `worker: split` and then to `split task`.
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
- **A result no edge routes goes to the owner** through the implicit `else` edge (`vataga/engine/scheme.py:280-282`;
  ADR 0003 keeps it).
- Decision 3 of ADR 0005 (a split part may name open tasks it depends on, `after`) and its task #1130 exist only for the
  parts of `split task`. A remainder's tasks have neither `needs` nor `after` (ADR 0005, "Split part").
- On 17 December the owner's machine took the worker's `split` away in its own settings: `roles.worker.verdicts`, the edge
  `worker: split` of both workflows with `when = "false"`, and its own copy of `worker.md`.

## Decision

1. **The worker does the task it is given, whole.** `roles.worker.verdicts` is `["done", "ask_owner"]`. Its instructions
   drop "Check the size first" and the `split` item of "The result", and say: implement the whole task as given; its size
   and its parts were decided before it reached you; when it cannot be done as written, finish with `ask_owner`.
2. **No shipped workflow cuts a task.** The workflow `task` loses the nodes `splitter`, `split task`,
   `split into sub-tasks`, `worker: split`, `splitter: round limit` and `split task: round limit`; `task local` loses
   `worker: split`, `split task` and `split into sub-tasks`. Every edge from or to them goes, and every term on
   `result('worker: split')` and `result('splitter')` in the nine interrupts of `task`. `[workflows.remainder]` stays.
3. **The splitter only cuts a remainder.** `roles.splitter.verdicts` is `["remainder", "refuse", "invalid result"]` and its
   `passes` `["remainder", "refuse"]`; `splitter.md` drops "When to split", the `split` result and its example, and its
   description says it turns a remainder into tasks.
4. **Whoever files a task cuts it, by one rule:** a task is one mechanism and has one result; its code and the examples
   that check it land in one pull request. The rule is the glossary's **size of a task**; the triage role's step 3 and the
   splitter's remainder section name it.
5. **A task too big for one pull request is a question.** The worker asks with `ask_owner`. The answering role
   (`questions.answered_by`) or the owner answers; the orchestrator's answer may leave the rest as a `remainder`, which the
   engine files as tasks of its own (`run.enter_remainder`). Nothing new is built for it.
6. **A worker that answers `split` anyway** gives a result no edge routes: the owner is asked, as for any such result. No
   task is filed.
7. **Decision 3 of ADR 0005 is withdrawn.** Its rule "A part of a split can wait for an open task" leaves
   `product/queue/stacking.feature`; its task #1130 is closed as not planned once this merges. The contract it declared
   (`after`, `shown`, `blocks`, the problems) is not built.
8. **Open rounds keep their scheme.** A journal stays on the scheme it is pinned to (`pin.py`), so a round begun before
   this change keeps the old path to its end. No migration.
9. **What stays in the engine:** the action `split task` (`run_split`), the check of a `split` in `cards_check`, and the
   tracker port's `split`. No shipped workflow uses them any more; a repository's own workflow still may. Removing them is
   not part of this change.
10. **The machine's override goes** once #1142 is released: `roles.worker.verdicts` and the two `worker: split` edges in
    the machine's settings. The machine's own `worker.md` already has the new text.

## Contract

### Settings (`vataga/shipped/defaults.toml`)

```toml
[roles.worker]
verdicts = ["done", "ask_owner"]

[roles.splitter]
verdicts = ["remainder", "refuse", "invalid result"]
passes = ["remainder", "refuse"]
```

- `[workflows."task"]` and `[workflows."task local"]`: the nodes and edges of decision 2 are removed; no node or edge is
  added. No edge, interrupt or `again_when` names them any more.
- `cards.confirm` keeps its meaning for a remainder (`owner yes on cards` in `[workflows.remainder]`).

### Role instructions

- `vataga/shipped/roles/worker.md`, "Boundaries": "Check the size first …" becomes "Implement the whole task as it is given.
  Its size and its parts are decided before it reaches you: never propose to cut it. When it cannot be done as written,
  finish with `ask_owner` (see "Asking the owner")." "The result": "the verdict is one of `done`, `ask_owner`"; the
  `split` item goes.
- `vataga/shipped/roles/splitter.md`: the description, the first paragraph and "When to split" speak only of a remainder;
  the `split` result and its example go; "A remainder" names the size of a task.
- `vataga/shipped/roles/triage.md`, step 3: "One task per behaviour change" names the size of a task.
