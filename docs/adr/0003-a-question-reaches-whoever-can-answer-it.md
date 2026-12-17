# 3. A question reaches whoever can answer it

Status: accepted when the owner merges the pull request that adds this file.

## Context

From 4 to 16 December the owner stepped in 215 times, 123 of them with `retry`. Most of those were results no edge routed.
A node with `next` gets an implicit `<node>: else` edge to `@owner` (`vataga/engine/scheme.py:279-282`), so every result nobody
routes ends with the owner:
- `failed`: a role left no valid `.vataga/result.json`, its result file held two JSON values, or its process ended with an
  error. There were 26 on the engine's machine and 10 went to the owner at once. The scheme check refuses `result == 'failed'`
  on a role's edge (`vataga/engine/scheme_check.py:201-206`), so repositories add a negated workaround edge.
- `checks: changed`: there were 10, and 8 of them were refused at the start because the worktree already held `uv.lock` or
  `__pycache__/`, often left there by the check command itself. Nothing removes those files, so the same refusal repeats.
- `checks: failed → worker` has no bound (`vataga/shipped/defaults.toml`, edge `checks: failed`). A run of the fake world
  started the worker 33 times.

Nothing checks a question or its answer:
- A role's question with no options is shown to the owner "as it is, without the buttons" (`vataga/shipped/roles/worker.md:54`).
- The orchestrator's `answer` passes whatever option it names (`orchestrator: answer to worker` fires on `result == 'answer'`).
  5 of its 43 answers on the machine named an option nobody offered, and all five followed a `failed` worker: it was started with
  no question.

Two more gaps:
- **Kinds.** `questions.always_owner` mixes the owner's authorities (`money`, `keys`, `product`) with a claim of fact
  (`infrastructure`). A role routes itself around the answering role by writing that claim.
- **History.** A role's history reaches back only through runs the owner answered (`vataga/engine/run.py:1497-1524`), so an
  answer of the orchestrator cuts the owner's earlier decision and the reviewer's findings out of the next prompt (#792).

The command line rebuilds inbox items without the question (`vataga/cli.py:899-901`), and `engine answer` refuses a role's
option. The example `product/inbox/agent-question.feature` passes only because it goes through the API.

## Decision

1. **`failed` is a result of every role.** The scheme check accepts it on a role's edges. Every role node of the shipped
   schemes has the edge `<node>: failed` back to itself (`return = true`). The role's `rounds` bound the edge, and at the bound
   the role's existing round-limit ask follows. Without an answering role the owner gets that ask; with one, the answering role
   gets it first. The workaround edges `worker: failed → orchestrator` of the machine settings are removed after this lands.
2. **The result of the checks is the result of the commit.**
   - The engine removes the untracked files of the task's worktree before and after the check command, and journals which
     ones it removed (`git clean -fd`: ignored files stay). A repository turns this off with `checks_clean = false`.
   - `changed` then means a moved head or an edited tracked file. It goes back to the worker, as it already does in
     `task local`.
   - Every edge from the checks back to the worker counts the worker's rounds (`limit_of`).
3. **A question is valid only with a text and one to six options**, each with an id and a label, at most one recommended. The
   ids `retry`, `stop`, `repin`, `yes` and `no` are the engine's. A role whose question is not valid gets the verdict
   `invalid question` and is run again with the problems, up to its `rounds`.
4. **The answering role is started only for an open question** and is given that question with the ids of its options. Its
   result is checked against the question:
   - an `answer` whose option was not offered, or that has no text, is refused;
   - an escalation with no reason is refused.

   A refused result gets the verdict `invalid answer` and the answering role runs again with the problems, up to its `rounds`.
   After that, the owner gets the question of the role that asked, with that role's options and the answering role's problems.
   With no open question the answering role is not started: the verdict is `no question`, and the owner gets the engine's own
   notice.
5. **A kind is either the owner's to decide or a claim.** `questions.always_owner` holds the kinds the owner decides: `money`,
   `keys`, `product`. A question of any other kind, `infrastructure` included, goes to the answering role, which is told the
   kind as the asker's claim. The answering role checks the claim before it escalates: it reads the output and may run the
   failing command again in the task's worktree. When the claim holds, it escalates with the evidence.
6. **A role run's history** comes in two parts:
   - first, every answer of the owner in the current round, whichever role asked;
   - then, everything recorded since this role last handed over its work (its last result in `roles.<r>.passes`); with no hand
     over yet, since the round began.

   Earlier rounds are not told. An answer longer than `questions.history_answer_max` characters is cut there and names the
   number of its journal entry.
7. **The command line is an adapter of the same use cases as the API.** `engine inbox` shows a role's question and its options,
   with the recommended one marked. `engine answer` takes an option of the role or of the engine, or the owner's words alone.
8. **The rules of 3–6 are the context `questions`** (core, module `vataga/questions`, `product/contexts.md`): its `domain`
   holds what a valid question, a valid answer and a history are, and its `application` holds the use cases. The legacy code
   (`run.py`, `inbox.py`, `checks.py`, `inputs.py`, `cli.py`) calls the use cases and keeps none of these rules itself.

## Contract

Declared here and built by the tasks of this design. Names in `backticks` are new unless stated.

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repository_defaults.checks_clean`, `repositories.<r>.checks_clean` | bool | `true` | remove the untracked files of the task's worktree before and after the check command, and journal them |
| `repository_defaults.questions.always_owner` (existing) | list of str | `["money", "keys", "product"]` (was also `"infrastructure"`) | the kinds the owner decides |
| `repository_defaults.questions.history_answer_max` | int ≥ 100 | `1000` | characters of one owner answer a history shows before it is cut |
| `roles.<r>.asks` | list of str | worker `["ask_owner"]`, fixer `["ask_owner"]`, reviewer `["escalate"]`, others `[]` | the role's verdicts that are a question: their `data` is checked as a question |
| `roles.<r>.answers` | list of str | orchestrator `["answer"]`, others `[]` | the verdicts that answer the open question: `data.option` must be offered, and `data.text` must be there |
| `roles.<r>.escalates` | list of str | orchestrator `["escalate"]`, others `[]` | the verdicts that pass the open question to the owner: `data.reason` must not be empty |
| `roles.<r>.check` (existing) | str | `"question"` for worker, reviewer, fixer, orchestrator | the result check `question` (`vataga/engine/checks.py` `CHECKS`) |
| `roles.<r>.verdicts` (existing) | list of str | asking roles gain `"invalid question"`; the orchestrator gains `"invalid answer"`, `"no question"` | the verdicts of the check |

### Shipped scheme edges (data; every workflow that has these nodes: `task`, `task local`, `epic`, `epic local`, `epic close`, `pr comments`, `remainder`, `finding`)

```toml
[workflows."task".edges."worker: failed"]          # one per role node: worker, reviewer, fixer, qa, splitter, orchestrator, triage, pr reviewer
from = "worker"
to = "worker"
when = "result == 'failed'"
order = 0
return = true

[workflows."task".edges."worker: invalid question"] # worker, reviewer, fixer
from = "worker"
to = "worker"
when = "result == 'invalid question'"
order = 0
return = true

[workflows."task".edges."orchestrator: invalid answer"]
from = "orchestrator"
to = "orchestrator"
when = "result == 'invalid answer'"
order = 0
return = true

[workflows."task".edges."checks: changed"]          # `task`; `task local` has it; `pr comments` goes to "fixer"
from = "checks"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"

[workflows."task".edges."checks: failed"]           # existing; gains limit_of (also `task local`, and `pr comments` with "fixer")
limit_of = "worker"
```

`scheme_check._domain` of a role node: its `verdicts` plus `"failed"`, plus `"changed"` when the role writes no code. A role with
no verdicts (an unresolved `{setting:…}` role) keeps an empty domain.

### Module `vataga/questions`

```python
# vataga/questions/domain/question.py
ENGINE_OPTIONS: frozenset[str] = frozenset({"retry", "stop", "repin", "yes", "no"})

@dataclass(frozen=True)
class Option:
    id: str                 # ^[a-z0-9]+(-[a-z0-9]+)*$, not in ENGINE_OPTIONS
    label: str
    detail: str = ""
    recommended: bool = False

@dataclass(frozen=True)
class Question:
    asker: str              # the node that asked
    text: str               # 1..inbox.question_max characters
    options: tuple[Option, ...]   # 1..6, ids unique, at most one recommended
    kind: str = ""          # a claim unless it is in questions.always_owner

def question_problems(data: dict) -> list[str]: ...            # [] when `data` makes a valid Question
def answer_problems(verdict: str, data: dict, open: Question | None,
                    answers: list[str], escalates: list[str]) -> list[str]: ...

# vataga/questions/domain/history.py
def history(round_entries: list[dict], role: str, passes: list[str], answer_max: int) -> History: ...
@dataclass(frozen=True)
class History:
    owner_answers: tuple[str, ...]     # "- <step>: <option> <text>" each, cut at answer_max with "(journal entry N)"
    since_hand_over: tuple[str, ...]   # "- <step>: <result> <data>" each

# vataga/questions/application/__init__.py: the use cases legacy code calls
def check_question(data: dict) -> list[str]: ...
def check_answer(verdict: str, data: dict, journal: list[dict], role: dict) -> list[str]: ...
def open_question(journal: list[dict]) -> Question | None: ...
def history_of(journal: list[dict], role: str, settings) -> History: ...
def resolve_answer(question: Question | None, engine_options: list[str], word: str) -> tuple[str, str]: ...
                                    # ("role" | "engine", id); raises ValueError naming both lists
```

### Journal

- The checks' result entry gains `data.cleaned = {"before": [paths], "after": [paths]}`; a list that would be empty is left out.
- A started entry of a role checked by `question` carries `check = {"question": {"asker", "text", "ids"}}` for the answering
  role, and nothing for an asking role.
- A refused result: `{"step": "<node>", "result": "invalid question" | "invalid answer", "data": {"problems": [str], ...the role's data}}`.
- `no question`: `{"step": "<node>", "result": "no question", "source": "engine", "data": {"problems": ["no open question"]}}`.

### Prompt

- The history block replaces `Recorded since you last ran` (`run.py` `history`) with two headings:
  `Decisions of the owner in this round:` and `Recorded since you last handed over:`.
- A new input `claim` (`vataga/engine/inputs.py` `INPUTS`, `roles.orchestrator.inputs`): `the asker marked this question
  "<kind>": a claim, not a fact; check it before you rely on it`.

### Command line

```
vataga engine inbox
demo#1  task 1
  asked: worker
  question: who?
  options of the role: by-hand (recommended) Retry it by hand | other-way Another way
  options of the engine: retry, stop
  answer: vataga engine answer demo#1 <option> [text]   or   vataga engine answer demo#1 --words <text>

vataga engine answer REPOSITORY#TASK [OPTION] [TEXT] [--words TEXT]
```

- `OPTION` is an option id of the role or an option of the engine. `a:<id>` and `e:<option>` choose the side when the id is on
  both lists, which only an old journal can hold.
- `--words TEXT` without `OPTION` answers the role's question in the owner's words.
- An unknown `OPTION` exits with 2 and names both lists.

The API does not change: `GET /api/inbox` items already carry `question` and `choices`.

## Consequences

- A result no edge routes still ends with the owner through the implicit `else` edge, but `failed`, `changed`, an invalid
  question and an invalid answer each have an edge, so none of them reaches the owner except through a question.
- A role that keeps failing costs up to its `rounds` runs before anyone is asked; with an answering role, the round-limit
  question costs one more run of that role.
- A file the worker forgot to `git add` is removed before the checks, and the journal names it.
- The answering role may run commands in the task's worktree. Its isolation must allow that, or it can only read; the task of
  decision 5 finds out which, and says so in its pull request.
- `product/inbox/agent-question.feature` uses the option ids `by-hand` and `other-way`, because `retry` is the engine's.
