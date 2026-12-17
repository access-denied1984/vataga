# 3. A question reaches whoever can answer it

Status: accepted when the owner merges the pull request that adds this file.

## Context

From 4 to 16 December the owner stepped in 215 times, 123 of them with `retry`. Most of those were results no edge routed.
A node with `next` and no edge without a condition gets an implicit `<node>: else` edge to `@owner`
(`vataga/engine/scheme.py:278-282`), so every result nobody routes ends with the owner:

- **`failed`.** A role left no valid `.vataga/result.json`, its result file held two JSON values, or its process ended with an
  error. There were 26 on the engine's machine, and 10 went to the owner at once. The scheme check refuses `result == 'failed'`
  on a role's edge (`vataga/engine/scheme_check.py:201-206`), so repositories add a negated workaround edge. At its round limit
  a node with no `on_limit` goes to the owner with no question at all (`vataga/engine/interpret.py:211-222`).
- **`changed`.**
  - `checks: changed`: there were 10, and 8 of them were refused at the start because the worktree already held `uv.lock` or
    `__pycache__/`, often left there by the check command itself. Nothing removes those files, so the same refusal repeats.
  - A role that writes no code also gets `changed` when the head moved under it (`vataga/engine/run.py:2065-2068`), and no
    edge routes that.
- **`checks: failed → worker` has no bound** (`vataga/shipped/defaults.toml`, edge `checks: failed`: it counts the node
  `checks`, which has no limit).

The question is checked only for display, and the answer not at all:
- `inbox.question_of` reads a role's question against the settings `inbox.option_id`, `options_max`, `question_max`,
  `label_max` and `detail_max` (`vataga/engine/inbox.py:150-215`). A question that fails it is shown to the owner "as it is,
  without the buttons" (`vataga/shipped/roles/worker.md:54`), and the role is never told.
- The orchestrator's `answer` passes whatever option it names (`orchestrator: answer to worker` fires on `result == 'answer'`).
  Only an answer to a scheme's ask is held to `node.options` (`record_answer`, `vataga/engine/run.py:2402-2417`). 5 of the
  orchestrator's 43 answers on the machine named an option nobody offered, and all five followed a `failed` worker: it was
  started with no question.

Two more gaps:
- **Kinds.** `questions.always_owner` mixes the owner's authorities (`money`, `keys`, `product`) with a claim of fact
  (`infrastructure`). A role routes itself around the answering role by writing that claim.
- **History.** A role's history reaches back only through runs the owner answered (`vataga/engine/run.py:1497-1524`). An
  answer of the orchestrator therefore cuts the owner's earlier decision and the reviewer's findings out of the next prompt
  (#792), and a role's own refused result is cut from its next prompt too.

`inbox.render` prints only the engine's options and never the question (`vataga/engine/inbox.py:606-622`), and the daemon path
of the command line rebuilds items without it (`vataga/cli.py:899-901`). `engine answer` refuses a role's option (`record` →
`BadOption`). The example `product/inbox/agent-question.feature` passes only because it goes through the API.

## Decision

1. **`failed` is a result of every role, and every role has a bound for it.**
   - The scheme check accepts `failed` on a role's edges.
   - Every role node of the shipped schemes has the edge `<node>: failed` back to itself (`return = true`), bounded by the
     role's `rounds`.
   - A role node that has no `on_limit` gets one: a new ask `<node>: round limit` with the options `one more round` and `stop`.
     These nodes are the orchestrator of every workflow, `qa again`, and the orchestrator and triage of `finding`.
   - Without an answering role the owner gets the round-limit ask. With one, the answering role gets it first; the
     orchestrator's own round limit goes to the owner.
   - The workaround edges `worker: failed → orchestrator` of the machine settings are removed by hand after this lands, with
     the owner's yes.
   - A failed run, a `no_go` and an answered question all count toward the same `rounds`. The owner's #1060 wanted `failed` to
     go to the orchestrator at once; decision 3 of the design replaced that with "run again, then ask".
2. **A role that only reads is run again when the head moved under it**: an edge `<node>: changed` back to itself, bounded by
   its `rounds`, for every role node whose role does not write code.
3. **The result of the checks is the result of the commit.**
   - When the checks run the repository's command (`checks_from = "command"` or `"both"`), the engine removes the untracked,
     not ignored files of the task's worktree before and after the command, and journals which ones it removed. This uses
     `git clean -fd`; `.vataga/` is kept out by `info/exclude`, written before the first clean.
   - A repository turns the removal off with `checks_clean = false`.
   - `changed` then means a moved head or an edited tracked file. It goes back to the worker, as it already does in
     `task local`.
   - Every edge from the checks back to the worker counts the worker's rounds (`limit_of`).
4. **There is one rule for a role's question.**
   - The rule of `inbox.question_of` moves into the context `questions`, with its limits still read from `inbox.*`. To it is
     added one more: no option id may be one of `inbox.actions` (`retry`, `stop`, `repin`), the options the inbox adds to every
     role's question.
   - The inbox, the inputs of a prompt and the result check all call that one rule.
   - A role whose question breaks it gets the verdict `invalid question`. It is run again with the problems in its prompt, up to
     its `rounds`.
   - A scheme's ask (a round limit) is a question too, but its options are the scheme's (`node.options`) and the role rule does
     not apply to them.
5. **The answering role is checked only when it answers a question.**
   - It answers a question when the scheme routes to it from an asker, or when the owner retries a question it was asked.
   - With an open question, it is given the question and the ids of its options, and its result is checked:
     - an `answer` must name an offered option and carry a text;
     - an escalation must carry a reason;
     - an escalation of a question whose kind is a claim must also carry `evidence` (decision 6).
   - A refused result gets the verdict `invalid answer`, and the role runs again with the problems in its prompt, up to its
     `rounds`. After that the owner gets the asker's question with its options and the answering role's problems beside it.
   - A route to the answering role with no open question does not start it: the verdict is `no question`, and the owner gets the
     ask `<node>: no question`.
   - A run that answers no question, such as the orchestrator of a finding, is not checked.
   - The check is set on the role `orchestrator`. A repository whose `questions.answered_by` names another role sets
     `check = "answer"` on it.
6. **A kind is either the owner's to decide or a claim.**
   - `questions.always_owner` holds the kinds the owner decides: `money`, `keys`, `product`.
   - A question of any other kind, `infrastructure` included, goes to the answering role, which is told the kind as the asker's
     claim.
   - The answering role checks the claim by running the failing command again in the task's worktree, and escalates it only
     with `evidence`: the command, its exit code and the tail of its output.
   - The orchestrator's instructions allow commands that change no Git state. The task of this decision first confirms that
     its isolation lets it run the repository's check command. If it cannot, the task stops and says so instead of shipping a
     check no role can pass.
7. **A role run's history** comes in two parts:
   - first, every answer of the owner in the current round, whichever role asked;
   - then, everything recorded since this role last handed over its work (its last result in `roles.<r>.passes`); with no hand
     over yet, since the round began.

   Earlier rounds are not told. An answer longer than `questions.history_answer_max` characters is cut there and names the
   number of its journal entry. A role's own refused result reaches its next prompt through the result check (decisions 4
   and 5), not through the history.
8. **The command line is an adapter of the same use cases as the API.**
   - `engine inbox` shows a role's question and its options, with the recommended one marked.
   - `engine answer` takes an option of the role or of the engine, or the owner's words alone.
   - The use cases are in the `application` layer of `vataga/engine/application.py`, and the steps of the examples call them.
9. **The rules of decisions 4, 5 and 7 are the context `questions`** (core, module `vataga/questions`, `product/contexts.md`):
   its `domain` holds what a valid question, a valid answer and a history are. The legacy code (`run.py`, `inbox.py`,
   `checks.py`, `inputs.py`, `interpret.py`, `cli.py`) calls it and keeps none of these rules itself. `inbox._question` and
   `inbox.question_of` become calls into it.

## Contract

Declared here and built by the tasks of this design. Names in `backticks` are new unless stated.

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repository_defaults.checks_clean`, `repositories.<r>.checks_clean` | bool | `true` | remove the untracked files of the task's worktree before and after the check command, and journal them |
| `repository_defaults.questions.always_owner` (existing) | list of str | `["money", "keys", "product"]` (was also `"infrastructure"`) | the kinds the owner decides |
| `repository_defaults.questions.history_answer_max` | int ≥ 100 | `1000` | characters of one owner answer a history shows before it is cut |
| `roles.<r>.asks` | list of str | worker `["ask_owner"]`, fixer `["ask_owner"]`, reviewer `["escalate"]`, others `[]` | the verdicts of the role that are a question |
| `roles.<r>.answers` | list of str | orchestrator `["answer"]`, others `[]` | the verdicts that answer the open question |
| `roles.<r>.escalates` | list of str | orchestrator `["escalate"]`, others `[]` | the verdicts that pass the open question to the owner |
| `roles.<r>.check` (existing) | str | worker, reviewer, fixer: `"question"`; orchestrator: `"answer"` | the result check (`vataga/engine/checks.py` `CHECKS`) |
| `roles.<r>.verdicts` (existing) | list of str | asking roles gain `"invalid question"`; the orchestrator gains `"invalid answer"` and `"no question"` | the verdicts the role may end with; the verdicts of a check are not offered to the role in its prompt |

`qa` (`walk`) and `splitter` (`cards`) keep their checks, so their questions stay unchecked by this design.

### Result checks (`vataga/engine/checks.py` `CHECKS`; module protocol as `walk` and `cards_check`)

```python
# vataga/engine/question_check.py: the asking side
NAME = "question"
NONE = "no question asked"        # never: select never refuses
INVALID = "invalid question"
def select(ctx, role, folder) -> dict: ...        # {"asks": roles.<role>.asks}: the started entry carries `check`
def refusal(ctx, selection) -> list[str]: ...     # always []
def prompt(ctx, selection, last_checks, tail_lines) -> str: ...   # the problems of the role's last `invalid question`, if it is its last result
def record(selection, mask) -> dict: ...          # the selection
def problems(verdict, data, record) -> list[str]: ...   # [] unless verdict in record["asks"]; else questions.question_problems(data, settings)

# vataga/engine/answer_check.py: the answering side
NAME = "answer"
NONE = "no question"
INVALID = "invalid answer"
def select(ctx, role, folder) -> dict | None: ...
    # None: the run answers no question (not entered by a route, no owner retry of a question it was asked): unchecked;
    # {"question": Question | None, "answers": [...], "escalates": [...], "always_owner": [...]} otherwise
def refusal(ctx, selection) -> list[str]: ...     # ["no open question"] when selection["question"] is None
def prompt(ctx, selection, last_checks, tail_lines) -> str: ...   # the problems of its last `invalid answer`, if it is its last result
def record(selection, mask) -> dict: ...          # {"asker", "text", "ids", "kind", "scheme": bool}
def problems(verdict, data, record) -> list[str]: ...   # questions.answer_problems(verdict, data, record)
```

### Shipped scheme (data, in every workflow that has these nodes)

```toml
[workflows."task".edges."worker: failed"]              # one per role node of every workflow
from = "worker"
to = "worker"
when = "result == 'failed'"
order = 0
return = true

[workflows."task".edges."reviewer: changed"]           # one per role node whose role does not write code
from = "reviewer"
to = "reviewer"
when = "result == 'changed'"
order = 0
return = true

[workflows."task".edges."worker: invalid question"]    # worker, reviewer, fixer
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

[workflows."task".nodes.orchestrator]                  # existing; gains on_limit (also qa again, finding.orchestrator, finding.triage)
on_limit = "orchestrator: round limit"

[workflows."task".nodes."orchestrator: round limit"]   # new ask, no route to an answering role
kind = "ask"
options = ["one more round", "stop"]
recommended = "one more round"

[workflows."task".nodes."orchestrator: no question"]   # new ask: a route reached the answering role with no question
kind = "ask"
options = ["retry", "stop"]

[workflows."task".edges."checks: changed"]             # `task`; `task local` has it; `pr comments` goes to "fixer"
from = "checks"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"

[workflows."task".edges."checks: failed"]              # existing; gains limit_of (also `task local`, and `pr comments` with "fixer")
limit_of = "worker"
```

`scheme_check._domain` of a role node is its `verdicts`, plus `"failed"`, plus `"changed"` when the role writes no code. A role
with no verdicts (an unresolved `{setting:…}` role) keeps an empty domain. A test loads every shipped workflow and checks that
each role node has its `failed` edge and a limit that asks.

### Module `vataga/questions`

```python
# vataga/questions/domain/question.py
@dataclass(frozen=True)
class Option:
    id: str
    label: str
    detail: str = ""
    recommended: bool = False

@dataclass(frozen=True)
class Question:
    asker: str                        # the node that asked
    text: str
    options: tuple[Option, ...]
    kind: str = ""                    # a claim unless it is in questions.always_owner
    done: str = ""                    # as inbox.Question today
    not_done: str = ""
    scheme: bool = False              # an ask of the scheme: options are node.options, the role rule does not apply

@dataclass(frozen=True)
class Limits:                         # read from inbox.option_id, options_max, question_max, label_max, detail_max, line_max, actions
    option_id: str
    options_max: int
    question_max: int
    label_max: int
    detail_max: int
    line_max: int
    engine_options: tuple[str, ...]

def question_of(asker: str, data: dict, limits: Limits) -> Question | None: ...   # replaces inbox.question_of
def question_problems(data: dict, limits: Limits) -> list[str]: ...              # [] when question_of gives a Question
def scheme_question(asker: str, text: str, options: list[str]) -> Question: ...
def answer_problems(verdict: str, data: dict, record: dict) -> list[str]: ...
    # verdict in record["answers"]: data.option in record["ids"], data.text not empty
    # verdict in record["escalates"]: data.reason not empty; record["kind"] a claim: data.evidence = {"command": str, "exit": int, "tail": str}

# vataga/questions/domain/history.py
@dataclass(frozen=True)
class History:
    owner_answers: tuple[str, ...]    # "- <step>: <option> <text>", cut at answer_max with "(journal entry N)"
    since_hand_over: tuple[str, ...]  # "- <step>: <result> <data>"

def history(round_entries: list[dict], role: str, passes: list[str], answer_max: int) -> History: ...

# vataga/questions/application/__init__.py: what legacy code calls
def check_question(data: dict, loaded) -> list[str]: ...
def check_answer(verdict: str, data: dict, record: dict) -> list[str]: ...
def open_question(round_entries: list[dict], scheme, asker: str, loaded) -> Question | None: ...
def history_of(round_entries: list[dict], role: str, loaded) -> History: ...
def resolve_answer(question: Question | None, engine_options: list[str], word: str) -> tuple[str, str]: ...
    # ("role" | "engine", id); a:<id> / e:<option> force the side (old journals hold role ids equal to engine options);
    # an unknown word raises ValueError naming both lists
```

### Journal

- The checks' result entry gains `data.cleaned = {"before": [paths], "after": [paths]}`; a list that would be empty is left out.
- A started entry of a checked role carries `check`: for `question` it is `{"asks": [...]}`; for `answer` it is the record above.
- A refused result: `{"step": "<node>", "result": "invalid question" | "invalid answer", "data": {"problems": [str]}}`, as
  `run.py:2071-2073` writes for every check.
- `no question`: the refusal of a check, as `run.py:1908-1910` writes it: `{"step": "<node>", "result": "no question", "data":
  {"errors": ["no open question"]}}`. The scheme then routes it to the ask `<node>: no question`.
- An answering role's escalation of a claim: `data.evidence = {"command": str, "exit": int, "tail": str}`.

### Prompt and inbox

- The history block replaces `Recorded since you last ran` (`run.py` `history`) with two headings:
  `Decisions of the owner in this round:` and `Recorded since you last handed over:`.
- A new input `claim` (`vataga/engine/inputs.py` `INPUTS`, `roles.orchestrator.inputs`): `the asker marked this question
  "<kind>": a claim, not a fact; check it by running the failing command again, and escalate it only with evidence`.
- The owner's question after the answering role's rounds (`interpret._owners_question`) shows, beside the asker's question, the
  reason, the `evidence`, or the `problems` of the answering role's last result.

### Use cases and the command line

```python
# vataga/engine/application.py
def render_inbox(ctx) -> list[str]: ...                                    # the lines `engine inbox` prints
def answer_in_words(ctx, reference: str, option: str | None, words: str | None) -> dict: ...   # what `engine answer` does
```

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

- `OPTION` is an option id of the role or an option of the engine. `a:<id>` and `e:<option>` choose the side.
- `--words TEXT` without `OPTION` answers the role's question in the owner's words.
- An unknown `OPTION` exits with 2 and names both lists.

The API does not change: `GET /api/inbox` items already carry `question` and `choices`.

## Consequences

- A result no edge routes still ends with the owner through the implicit `else` edge. But every role's `failed`, a reading
  role's `changed`, the checks' `changed`, an invalid question and an invalid answer each have an edge and a limit that asks, so
  none of them reaches the owner except through a question with options.
- A role that keeps failing costs up to its `rounds` runs before anyone is asked. With an answering role, the round-limit
  question costs one more run of that role.
- A file the worker forgot to `git add` is removed before the checks, and the journal names it; the reviewer sees it in its
  history.
- Removing `infrastructure` from `questions.always_owner` changes `tests/engine/test_orchestrator.py`,
  `docs/engine-settings.md` and `orchestrator.md`; the task of decision 6 changes them.
- `product/inbox/agent-question.feature` uses the option ids `by-hand` and `other-way`, because `retry` is the engine's.
