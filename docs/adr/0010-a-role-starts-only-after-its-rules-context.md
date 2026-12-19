# 10. A role starts only after its rules context; a wait is a state

Status: accepted when the owner merges the pull request that adds this file.

## Context

- **ADR 0007 decisions 4 and 6** say a tracker error while the rules part is made gives `Pending`, the role is not started on that poll, and a failed read waits for the next poll and never a false `changed`.
- **The engine writes a generic `started` entry for every step before `kind.run`** (`vataga/engine/run.py:2564`). For a role, `role_run` writes the detailed `started` with a handle only after the prompt/model selection (`run.py:1985`). When the rules part raises `InputUnavailable`, the generic entry remains; `role_recover` finds no handle, returns `None` (`run.py:2075-2090`), and the step runs again, appending another generic entry. The run showed ~87 such entries in a second. That is the loop the design removes.
- **The example is outdated.** `A part whose parent cannot be read waits` (`product/architecture/rules-guard.feature:117-124`) ends with "the worker ... was not started again", which asserts one prompt (`tests/product/steps/rules_steps.py:530-532`). With the rules part `Pending`, the worker is started zero times. The example must be split: zero starts when the parent is unreadable from the start; one start when it was readable and becomes unreadable.
- **The inbox/CLI cannot show or answer a role's question.** `inbox.render` prints only the engine's options (`vataga/engine/inbox.py:606-622`); the daemon path rebuilds items without the question (`vataga/cli.py:899-901`); `engine answer` uses `answer_qid`, which accepts only engine options (`vataga/engine/inbox.py:752-800`). The owner cannot choose the role's options from the command line. ADR 0003 decision 8 declares the fix; this design adds the task.

## Decision

1. **RulesContext.** One use case returns, for a task or an epic, either the full set (own and ancestors, tags) or an incomplete result with the reason. A tracker without `parent_of` has no parts; `None` means no parent; a `TrackerError` means incomplete. The role prompt and the `rules` action use the same use case; the action re-reads at check time. The policy `rules.parent_unreadable` is `pending` (default) or `own_tag` (the task's own tag only, not readable ancestors, recorded `rules_partial`). `pending` never starts a role; `own_tag` starts with the own tag and checks the same partial set. The owner accepted `pending`, the notice, the answering role's paths/escalation, `None = no parent`, and stop-at-repeat.
2. **Launch invariant.** A role starts only after its rules context is complete or the policy says `own_tag`. `run_step` writes a generic start only for non-role steps; `role_run` writes the detailed `started` with a handle after preparation and before the agent start. A prepare failure writes no start. Recovery treats a handleless start as a failed preparation, not a launch; it closes it and does not relaunch in a loop. A `started` with a handle is the only proof of a launch. The same rule applies to actions/commands: a step that waits or refuses before launching writes no start, or a `not_sent`/`aborted` terminal entry.
3. **Waiting is a state.** `waiting` entries carry `waiting_for`, `reason` and `since`; a stable wait is not rewritten or duplicated; the engine retries at the poll/backoff and does not append starts. After `rules.wait_notice_after` (default 600 s, minimum 60), the daemon writes one notice (journal 0) telling the owner the step waits and why. The notice offers `seen`/`stop`, not a question, and is not repeated for the same reason. A question is for decisions only.
4. **Rules action and roles.** The action recomputes the RulesContext at check time; a failed read is `Pending`, never `changed`; the policy applies to the action and the prompt. The answering role gets the paths and the "changing the rules is never an answer" rule, without the parent tags (owner accepted), and escalates rule questions. `None = no parent`; a cycle stops at the repeated node and uses the tags already collected (owner accepted).
5. **No screen changes.** The CLI/inbox output is a terminal surface with no Storybook; the inbox page already shows a question and its options (ADR 0003); no stories. The CLI/API answer task implements ADR 0003 decision 8; no new syntax.

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"]["rules"]

"parent_unreadable": Leaf("str", description="What to do when a task's rules context is incomplete: `pending` waits for the tracker, `own_tag` starts with the task's own tag only and records `rules_partial`. The default is `pending`."),
"wait_notice_after": Leaf("int", minimum=60, description="Seconds a rules wait waits before one inbox notice tells the owner; a notice, not a question."),
```

```toml
[repository_defaults.rules]
parent_unreadable = "pending"    # pending | own_tag
wait_notice_after = 600          # seconds, >= 60
```

`rules.paths`, `rules.task_tag`, `rules.target_tag` and `rules.question_kind` stay as ADR 0007 declares them.

### The context (`vataga/engine/rules.py`, legacy)

```python
@dataclass(frozen=True)
class RulesContext:
    numbers: tuple[int, ...]       # own then ancestors; a cycle stops at the repeated node
    tags: frozenset[str]           # the task tags for those numbers
    complete: bool                 # false when a required read failed or the policy is own_tag
    reason: str = ""               # why incomplete
    own_only: bool = False         # the policy chose the task's own tag only

def rules_context(tracker, number, task_tag, *, policy="pending") -> RulesContext: ...
    # walk parent_of until None or a number seen before; absent parent_of => own only, complete=True
    # a TrackerError anywhere => complete=False, reason=..., own_only=(policy == "own_tag")
    # policy own_tag => numbers/tags are the task's own number/tag only, complete=False, reason="..."
```

`trackers.parents` and the optional `parent_of` stay as ADR 0007 declares. The pure `rules.py` computes the chain; the tracker read and the policy decision are in the application/legacy `run_rules`/`rules_part`.

### The start and the wait

- A role's start is the detailed entry `role_run` already writes:
  `{"started": step, "handle": handle, "runs": "agent", "model": ..., "head": ..., "branch": ..., "source": "engine", ...}`.
  It is written after the rules context/prompt and before `agent.start`; it is the only role start. `run_step` writes no generic start for a role.
- A non-role start is written only when the action/command launches. A `Pending` before launch writes a `waiting` entry (or a terminal `not_sent`/`aborted` for a refused write), not a start.
- A handleless `started` (old journal or a crashed prepare) is not a launch. Recovery closes it with an `aborted` entry (`cause: "preparation"`) or a waiting entry and does not start the role again in the same loop.
- A waiting entry: `{"waiting": step, "waiting_for": "tracker_read", "reason": "...", "since": <iso>, "source": "engine"}`. A stable wait is not rewritten; a changed reason writes a new entry. The daemon writes the notice once per wait/reason after `rules.wait_notice_after`; the notice is in journal 0 with its own token, offers `seen`/`stop`, and closes when answered or when the wait ends.

### The prompt (`vataga/engine/run.py`, `rules_part`)

- Worker/fixer/reviewer, complete context: the ADR 0007 text with every tag of the context.
- Answering role, incomplete context: `"The rules of this repository are <paths>. Changing them is never an answer: a question that needs it is the owner's (escalate)."` It names no parent tags.
- Answering role, complete context: the same text (it never turns on examples), so the parent tags are not part of the answering role's prompt at all.

### The command line (`vataga/cli.py`, `inbox.py`)

```
vataga engine inbox
<ref>
  asked: <step>
  question: <the role's question>
  options of the role: <id> (recommended) label | <id> label
  options of the engine: retry, stop
  answer: vataga engine answer <ref> <role-option|engine-option> [text]
          or vataga engine answer <ref> --words <text>

vataga engine answer REPOSITORY#TASK [OPTION] [TEXT] [--words TEXT]
```

`OPTION` is an option id of the role or of the engine; `a:<id>`/`e:<option>` choose the side. The word becomes the arguments of `inbox.apply_answer`, the API's path, both when the daemon runs and offline; an unknown option exits 2 and names both lists. Both paths build the same `inbox.Item` with its question and call `inbox.render`. This is ADR 0003 decision 8; no new syntax.

### Tests

- Product: the split of `A part whose parent cannot be read waits` (`@task-1145`, last step `was not started`) and `A part whose parent becomes unreadable waits a second time` (`@target @task-plan-1`, `was started once`, no second start); the notice example (`@target @task-plan-1`).
- Engine/unit: a handleless start is not a launch and recovery does not loop; a stable wait writes one waiting entry; the notice is written once after the threshold; the RulesContext for absent `parent_of`, `None`, a raise in the chain, a cycle, `pending` and `own_tag`; the answering role prompt names the paths/escalation and no parent tags.
- The policy setting and the notice threshold are in the task's plan/settings, not hard-coded.

## Consequences

- A role is not started while its rules context is incomplete; the engine writes no generic start, so the loop stops and the journal shows one waiting entry.
- The example that expected one start now expects zero when the parent is unreadable from the start; the second scenario pins the one start when the parent became unreadable after the first.
- The owner sees one notice after 10 minutes, not a question and not a tight loop; a notice is not a decision.
- The rules action recomputes; a changed head is still `changed`; a read failure is `Pending`; `own_tag` is explicit, partial and recorded, and the risk of missing parent examples is accepted in the ADR.
- The answering role is not delayed by an unrelated parent read; it gets the paths/escalation and escalates rule questions.
- The owner can answer a role's question from the CLI through the same use case as the API; no new syntax beyond ADR 0003.
- Rollout: #1145/#1146; the interim instructions end when #1146 is released and no open round pins a scheme without `rules` (ADR 0007 decision 9).