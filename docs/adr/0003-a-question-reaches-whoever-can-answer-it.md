# 3. A question reaches whoever can answer it

Status: accepted when the owner merges the pull request that adds this file.
Decisions 1 and 5 are changed by `0021-the-scheme-says-what-a-failure-does.md`.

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
    This happens where the checks run the repository's command (`checks_from = "command"` or `"both"`); the shipped
    `codehost` runs none.
  - A role that writes no code also gets `changed` when the head moved under it or it left a file in its worktree
    (`vataga/engine/run.py:2013-2019`, `2065-2068`), and no edge routes that.
- **`checks: failed → worker` has no bound** (`vataga/shipped/defaults.toml`, edge `checks: failed`: it counts the node
  `checks`, which has no limit).

The question is checked only for display, and the answer not at all:
- `inbox.question_of` reads a role's question against the settings `inbox.option_id`, `options_max`, `question_max`,
  `label_max` and `detail_max` (`vataga/engine/inbox.py:150-215`). A question that fails it is shown to the owner "as it is,
  without the buttons" (`vataga/shipped/roles/worker.md:54`), and the role is never told.
- The orchestrator's `answer` passes whatever option it names (`orchestrator: answer to worker` fires on `result == 'answer'`).
  Only an answer to a scheme's ask is held to `node.options` (`record_answer`, `vataga/engine/run.py:2418-2429`). 5 of the
  orchestrator's 43 answers on the machine named an option nobody offered, and all five followed a `failed` worker. The
  workaround edge of the machine, `worker: failed orchestrator` (`when = "!passed() && result != 'split' && result !=
  'ask_owner' && role_answers('worker')"`), names `role_answers`, so the engine takes it for a route of a question
  (`scheme_check.is_route`) and starts the orchestrator for a worker that asked nothing.

Two more gaps:
- **Kinds.** `questions.always_owner` mixes the owner's authorities (`money`, `keys`, `product`) with a claim of fact
  (`infrastructure`). A role routes itself around the answering role by writing that claim.
- **History.** A role's history reaches back only through runs the owner answered (`vataga/engine/run.py:1497-1524`). An
  answer of the orchestrator therefore cuts the owner's earlier decision and the reviewer's findings out of the next prompt
  (#792), and a role's own refused result is cut from its next prompt too.

`inbox.render` prints only the engine's options and never the question (`vataga/engine/inbox.py:606-622`), and the daemon path
of the command line rebuilds items without it (`vataga/cli.py:899-901`). `engine answer` passes its word to `answer_qid`, which
takes only an engine option, so a role's option is refused. The example `product/inbox/agent-question.feature` passes only
because it goes through the API (`inbox.apply_answer` with `choice`).

## Decision

1. **`failed` is a result of every role, and every role has a bound for it.**
   - The scheme check accepts `failed` on a role's edges.
   - Every role node of the shipped schemes has the edge `<node>: failed` back to itself (`return = true`), bounded by its
     `max_visits` or its role's `rounds`.
   - A role node at its limit asks its `on_limit`. The nodes that have none get one:
     - the orchestrator and triage of `finding` get the new asks `orchestrator: round limit` and `triage: round limit`
       (`one more round`, `stop`);
     - `qa again` gets `qa: round limit`, the ask of the same role. With `max_visits = 1`, a `qa again` that failed asks it at
       once: it is not run again.
   - The answering node (`role = "{setting:questions.answered_by}"`) has no `on_limit`. At its limit the owner gets the
     question it was given, the asker's own, with its options; the answering role's last result is the output shown with it
     (decision 5). The scheme check counts the answering node as limited when the setting names the owner (no role runs it)
     or a role with `rounds`.
   - Without an answering role the owner gets the round-limit ask. With one, the answering role gets it first, as every other
     decision ask.
   - A repository's own workflow routes `failed` as it wants; the scheme check warns about a role node that has no edge for
     `failed`, since that result would reach the owner with no question.
   - A failed run, a `no_go` and an answered question all count toward the same `rounds`. The owner's #1060 wanted `failed` to
     go to the orchestrator at once; decision 3 of the design replaced that with "run again, then ask".
2. **A role that writes no code is run again when the head moved under it or a tracked file changed**: an edge
   `<node>: changed` back to itself, bounded as above. The files it left untracked are removed after its run, before the
   engine compares, and journalled (decision 3), so a command it ran leaves no `changed`.
3. **The result of the checks is the result of the commit.**
   - When the checks run the repository's command (`checks_from = "command"` or `"both"`), the engine removes the untracked,
     not ignored files of the task's worktree before and after the command, and journals which ones it removed. This uses
     `git clean -fd`; `.vataga/` is kept out by `info/exclude`, written before the first clean. Where the checks are the code
     host's, nothing runs in the worktree and nothing is removed.
   - After a run of a role that writes no code, the engine removes the untracked, not ignored files that were not in the
     worktree when it started, the same way, and journals them.
   - `changed` then means a moved head or an edited tracked file. It goes back to the worker, as it already does in
     `task local`.
   - Every edge from the checks back to the worker counts the worker's rounds (`limit_of`).
4. **There is one rule for a role's question.**
   - The rule of `inbox.question_of` moves into the context `questions`, with its limits still read from `inbox.*`. To it is
     added one more: no option id may be one of `inbox.actions` (`retry`, `stop`, `repin`), the options the inbox adds to every
     role's question.
   - The inbox, the inputs of a prompt and the result check all call that one rule. A question of a role without the check
     (`qa`, `splitter`, `triage`) and a question in an old journal that uses such an id are shown to the owner "as it is,
     without the buttons", as `worker.md:54` already says of a question that breaks the rule.
   - A role whose question breaks it gets the verdict `invalid question`. It is run again with the problems in its prompt, up to
     its `rounds`.
   - A scheme's ask (a round limit) is a question too, but its options are the scheme's (`node.options`) and the role rule does
     not apply to them.
5. **Only a question reaches the answering role, and its answer is checked.**
   - The scheme check refuses an edge into the answering node that is not a route, other than the node's own edges back to
     itself, and a route from a role node whose guard names a result that is not one of the role's questions
     (`roles.<r>.asks`), or names none. The workaround edge of the
     machine is refused by it, and is removed by hand before this lands (see the description).
   - A run that answers no question, such as the orchestrator of a finding, is not checked.
   - The answering role is given the question and the ids of its options, as the input `question` already does
     (`inputs.py:137-150`), and its result is checked:
     - an `answer` that names an option must name an offered one, and it carries a text; an answer to a scheme's ask must name
       one of its options (`record_answer` already needs it);
     - an escalation must carry a reason;
     - an escalation of a question whose kind is a claim must also carry `evidence` (decision 6).
   - A refused result gets the verdict `invalid answer`. A `failed`, a `changed` and an `invalid answer` of the answering role
     each run it again on the same question, up to its `rounds`. After that, and on an escalation, the owner gets the asker's
     question with its options, and beside it what the answering role's last result says: its reason, its `evidence` (the
     command, its exit code and the tail of its output), its `problems`, or the error of a `failed`.
   - The check is set on the role `orchestrator`. A repository whose `questions.answered_by` names another role sets
     `check = "answer"` on it to have its answers checked. Its settings load either way: the scheme check gives every
     answering node the verdicts of the answer check.
   - The verdicts that answer and escalate are the settings `roles.<r>.answers` and `roles.<r>.escalates`. The engine reads
     `answers` wherever it asks today whether a result is `answer` (`interpret.py:229`, `record_answer` `run.py:2425`).
6. **A kind is the owner's to decide, a claim, or neither.**
   - `questions.always_owner` holds the kinds the owner decides: `money`, `keys`, `product`.
   - `questions.claims` holds the kinds that are a claim of fact: `infrastructure`. No kind (`""`) and any other kind are
     neither: the question goes to the answering role, which answers it as any other.
   - A question whose kind is a claim goes to the answering role, which is told the kind as the asker's claim. It checks the
     claim by running the failing command again in the task's worktree, and escalates it only with `evidence`: the command, its
     exit code and the tail of its output. What the command leaves untracked is removed after the run (decision 3).
   - The orchestrator's instructions and the prompt of a role that writes no code (`run.py` `READS`, "Change nothing…") allow
     commands that change no Git state. The task of this decision first confirms that
     its isolation lets it run the repository's check command. If it cannot, the task stops and says so instead of shipping a
     check no role can pass.
7. **A role run's history** comes in two parts:
   - first, every answer of the owner in the current round, whichever role asked;
   - then, everything recorded since this role last handed over its work (its last result in `roles.<r>.passes`); with no hand
     over yet, since the round began. An answer of the owner already told in the first part is not repeated here.

   Earlier rounds are not told. An answer longer than `questions.history_answer_max` characters is cut there and names the
   index of its entry in the task's journal (the index a question's `qid` uses). A role's own refused result reaches its next
   prompt through the result check (decisions 4 and 5), not through the history.
8. **The command line answers through the same use case as the API.**
   - `engine inbox` shows a role's question and its options, with the recommended one marked. Both of its paths, the daemon's
     `GET /api/inbox` and the journals read offline, build the same `inbox.Item` with its question and call `inbox.render`.
   - `engine answer` takes an option of the role or of the engine, or the owner's words alone. The word becomes the arguments
     of `inbox.apply_answer`, the API's path, both when the daemon runs and offline; a notice (`#0`) keeps its path.
9. **The rules of decisions 4, 5 and 7 are the context `questions`** (core, module `vataga/questions`, `product/contexts.md`):
   its `domain` holds what a valid question, a valid answer and a history are. The legacy code (`run.py`, `inbox.py`,
   `checks.py`, `inputs.py`, `interpret.py`, `scheme_check.py`, `cli.py`) calls it and keeps none of these rules itself.
   `inbox._question` and `inbox.question_of` become calls into it.

## Contract

Declared here and built by the tasks of this design. Names in `backticks` are new unless stated.

### Settings (`vataga/engine/settings.py` `SPEC`, `settings.schema.json`, `vataga/shipped/defaults.toml`)

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `repository_defaults.questions.always_owner` (existing) | list of str | `["money", "keys", "product"]` (was also `"infrastructure"`) | the kinds the owner decides |
| `repository_defaults.questions.claims` | list of str | `["infrastructure"]` | the kinds that are a claim the answering role checks with evidence; `""` is never one |
| `repository_defaults.questions.history_answer_max` | int ≥ 100 | `1000` | characters of one owner answer a history shows before it is cut |
| `roles.<r>.asks` | list of str | worker `["ask_owner"]`, fixer `["ask_owner"]`, reviewer `["escalate"]`, others `[]` | the verdicts of the role that are a question |
| `roles.<r>.answers` | list of str | orchestrator `["answer"]`, others `[]` | the verdicts that answer the open question |
| `roles.<r>.escalates` | list of str | orchestrator `["escalate"]`, others `[]` | the verdicts that pass the open question to the owner |
| `roles.<r>.check` (existing) | str | worker, reviewer, fixer: `"question"`; orchestrator: `"answer"` | the result check (`vataga/engine/checks.py` `CHECKS`) |

`roles.<r>.verdicts` does not change: the verdicts of the two new checks (`NONE`, `INVALID`) and the engine's results are not
in it, so `agents.finish_text` (`run.py:1663`) never offers them to a role. The existing checks keep their verdicts listed
(`qa` and `splitter`, `defaults.toml:330`, `:345`). `qa` (`walk`) and `splitter` (`cards`) keep their checks,
so their questions stay unchecked by this design.

### Scheme check (`vataga/engine/scheme_check.py`)

```python
ENGINE_RESULTS = ("failed", "changed")      # "changed" only for a role that writes no code

def _domain(scheme, live, node): ...
    # a role node: live.verdicts(role) + ("failed",) + ("changed",) when the role writes no code
    #              + (check.NONE, check.INVALID) of CHECKS[roles.<role>.check] when it has one
    #              + the verdicts of the answer check for an answering node, whatever its check;
    # a role with no verdicts keeps an empty domain, as now: an unresolved `{setting:…}` role, and the owner, whom
    # `questions.answered_by = "owner"` names (no role runs the node)
def _check_role(scheme, live, node, path, err): ...
    # the results a route needs (`_named_results`) minus those _domain adds are checked against `verdicts`, as now
def limited(node): ...       # inside check_graph
    # as now; and an answering node is limited, without `on_limit`, when its role for the repository is the owner or has `rounds`
def _routes(scheme, live, err): ...
    # an edge into an answering node that is not a route, other than its own edges back to itself:
    #   "only a route reaches <node>";
    # a route from a role node whose guard names no result, or a result outside roles.<r>.asks:
    # "<edge> sends <node> a result that is no question: <results>"
def _failed_unrouted(scheme, live, warn): ...
    # a warning for a role node with no edge whose guard names `failed`
```

Every check runs once per repository (`live.repository`) as now; a test loads the shipped settings with a repository whose
`questions.answered_by` is the shipped `owner`, and with one that names `orchestrator`.

### Decision on the answering node (`vataga/engine/interpret.py`)

- `_Chain.leave(node)` of an answering node whose edge leads back to `node` itself (`failed`, `changed`, `invalid answer`
  while it has visits) runs it again: the new `Step` carries `answers = <the asker>` of the entry it leaves. Only when no such
  edge leads back (its limit, or a result no edge of its own routes) does it return `_owners_question(asker, entry)`.
- `_Chain.route` is unchanged: at the limit of a node with no `on_limit` it leads to `@owner`, which `leave` turns into the
  asker's question.
- `_owners_question(asker, entry)` sets the ask's `reason`, which the run journals as `shows` and the inbox shows as the
  item's output (`interpret.py:186-188`, `run.py:2864-2866`, `inbox.py:488`), to `questions.owner_note(entry)`: one line per
  part of the answering role's last result that it has, in this order: `reason`; `evidence` as `<command>: exit <exit>`
  followed by its `tail`; each of `problems`; for a `failed` without a reason, `the <role> left no result`; for a `changed`, `the head moved or a tracked file
  changed under the <role>`.

### Result checks (`vataga/engine/checks.py` `CHECKS`; the module protocol of `checks.py`, as `walk` and `cards_check`)

```python
# vataga/engine/question_check.py: the asking side
NAME = "question"
NONE = "no question asked"        # never: refusal never refuses
INVALID = "invalid question"
SETTINGS = {}
TEMPLATES = {}
def select(ctx, role, folder) -> dict: ...        # {"asks": roles.<role>.asks, "limits": Limits as a dict}
def refusal(ctx, selection) -> list[str]: ...     # always []
def prompt(ctx, selection, last_checks, tail_lines) -> str: ...   # the problems of the role's last `invalid question`, if it is its last result
def record(selection, mask) -> dict: ...          # the selection
def problems(verdict, data, record) -> list[str]: ...   # [] unless verdict in record["asks"]; else question_problems(data, Limits(**record["limits"]))

# vataga/engine/answer_check.py: the answering side
NAME = "answer"
NONE = "no question given"        # never: refusal never refuses
INVALID = "invalid answer"
SETTINGS = {}
TEMPLATES = {}
def select(ctx, role, folder) -> dict | None: ...
    # None: the run answers no question (its started entry has no `answers`): unchecked;
    # else {"asker", "text", "ids", "kind", "scheme": bool, "claim": bool, "answers": [...], "escalates": [...]}
def refusal(ctx, selection) -> list[str]: ...     # always []
def prompt(ctx, selection, last_checks, tail_lines) -> str: ...   # the problems of its last `invalid answer`, if it is its last result
def record(selection, mask) -> dict: ...          # the selection
def problems(verdict, data, record) -> list[str]: ...   # answer_problems(verdict, data, record)
```

`run.py:2072` calls `check.problems(verdict, data, info["check"])` with the record the start journalled, so the limits travel
in the record.

### Shipped scheme (data, in every workflow that has these nodes)

```toml
[workflows."task".edges."worker: failed"]              # one per role node of every workflow, the answering node included
from = "worker"
to = "worker"
when = "result == 'failed'"
order = 0
return = true

[workflows."task".edges."reviewer: changed"]           # one per role node whose role writes no code, the answering node included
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

[workflows."task".edges."orchestrator: invalid answer"]   # every answering node
from = "orchestrator"
to = "orchestrator"
when = "result == 'invalid answer'"
order = 0
return = true

[workflows."task".nodes."qa again"]                    # existing, in every workflow that has it; gains on_limit
on_limit = "qa: round limit"

[workflows.finding.nodes.orchestrator]                 # existing; gains on_limit (and triage: "triage: round limit")
on_limit = "orchestrator: round limit"

[workflows.finding.nodes."orchestrator: round limit"]  # new; the same for "triage: round limit"
kind = "ask"
options = ["one more round", "stop"]
recommended = "one more round"

[workflows.finding.edges."orchestrator: round limit: one more round"]
from = "orchestrator: round limit"
to = "orchestrator"
when = "result == 'one more round'"
order = 1

[workflows.finding.edges."orchestrator: round limit: stop"]
from = "orchestrator: round limit"
to = "stopped"
when = "result == 'stop'"
order = 2

[workflows.finding.edges."orchestrator: round limit: owner"]
from = "orchestrator: round limit"
to = "@owner"

[workflows."task".edges."checks: changed"]             # `task`; `task local` has it; `pr comments` goes to "fixer"
from = "checks"
to = "worker"
when = "result == 'changed'"
order = 1
limit_of = "worker"

[workflows."task".edges."checks: failed"]              # existing; gains limit_of (also `task local`, and `pr comments` with "fixer")
limit_of = "worker"
```

`finding` has no route to an answering role, so its new asks need no `role_answers` edge and no line in
`questions.authorities`. A test loads every shipped workflow and checks that each role node has its `failed` edge and a limit
that asks or, for an answering node, leads to the asker's question.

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
    kind: str = ""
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
def is_claim(kind: str, claims: list[str]) -> bool: ...                          # kind != "" and kind in claims
def owner_note(entry: dict) -> str: ...    # what the owner is shown beside the asker's question (see interpret above)
def answer_problems(verdict: str, data: dict, record: dict) -> list[str]: ...
    # verdict in record["answers"]: data.text not empty; data.option, when given, in record["ids"]; record["scheme"]: data.option required
    # verdict in record["escalates"]: data.reason not empty; record["claim"]: data.evidence = {"command": str, "exit": int, "tail": str}

# vataga/questions/domain/history.py
@dataclass(frozen=True)
class History:
    owner_answers: tuple[str, ...]    # "- <step>: <option> <text>", cut at answer_max with "(journal entry N)", N its index
    since_hand_over: tuple[str, ...]  # "- <step>: <result> <data>", without the owner's answers already in owner_answers

def history(round_entries: list[tuple[int, dict]], role: str, passes: list[str], answer_max: int) -> History: ...

# vataga/questions/application/__init__.py: what legacy code calls
def check_question(data: dict, loaded) -> list[str]: ...
def check_answer(verdict: str, data: dict, record: dict) -> list[str]: ...
def open_question(round_entries: list[dict], scheme, asker: str, loaded) -> Question | None: ...
def history_of(round_entries: list[tuple[int, dict]], role: str, loaded) -> History: ...
class UnknownOption(Exception): ...   # the message names the role's ids and the engine's options
def resolve_answer(question: Question | None, engine_options: list[str], option: str | None, text: str | None,
                   words: str | None) -> dict: ...
    # the arguments of inbox.apply_answer: {"choice": id, "text": text} for a role's option,
    # {"choice": None, "text": words} for the owner's words, {"option": option, "text": text} for an engine option;
    # `a:<id>` / `e:<option>` choose the side (old journals hold role ids equal to engine options); else UnknownOption
```

### Git (`vataga/engine/ports.py` `Git`, `vataga/engine/adapters/git.py`)

```python
def clean(self, folder: str, keep: list[str] = ()) -> list[str]: ...
    # `git clean -fd` outside `.vataga/` (in `info/exclude`) and outside `keep`: the untracked, not ignored paths it removed
```

### Journal

- The checks' started entry gains `cleaned: [paths]`, the files removed before the command, so a result recorded after a
  restart still has them; the result entry gains `data.cleaned = {"before": [paths], "after": [paths]}`. A list that would be
  empty is left out.
- The result entry of a role that writes no code gains `data.cleaned = [paths]` when the engine removed files after it.
- A started entry of a checked role carries `check`: for `question` it is `{"asks": [...], "limits": {...}}`; for `answer` it is
  the record above.
- A refused result: `{"step": "<node>", "result": "invalid question" | "invalid answer", "data": {"problems": [str]}}`, as
  `run.py:2071-2073` writes for every check.
- An answering role's escalation of a claim: `data.evidence = {"command": str, "exit": int, "tail": str}`.

### Prompt and inbox

- The history block replaces `Recorded since you last ran` (`run.py` `history`) with two headings:
  `Decisions of the owner in this round:` and `Recorded since you last handed over:`.
- A new input `claim` (`vataga/engine/inputs.py` `INPUTS`, `roles.orchestrator.inputs`), empty unless the kind is a claim:
  `the asker marked this question "<kind>": a claim, not a fact; check it by running the failing command again, and escalate it
  only with evidence`.
- The owner's question after the answering role's rounds, or after its escalation, is the asker's, with its options. Beside
  it is `owner_note` of the answering role's last result, as the item's `output`, which the inbox already shows with a
  question (the page's output block, `last output:` on the command line). No screen changes, and the API does not change.

### The command line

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

- `inbox.render(items)` prints the question and both lists. `inbox.item_of_api(row) -> Item` builds an item from a row of
  `GET /api/inbox` with its `question` and `recommended`; `cli.py:899-901` calls it instead of building the item itself.
- `run_engine_answer` (`cli.py:269-300`): for a task, it reads the open question of the `qid` from the journal
  (`inbox.asked_question`), calls `resolve_answer`, and passes the result to `inbox.apply_answer(engine, qid, args)`, both
  when the daemon runs and offline; offline, one step follows as now. A notice keeps its path.
- `OPTION` is an option id of the role or an option of the engine. `a:<id>` and `e:<option>` choose the side.
- `--words TEXT` without `OPTION` answers the role's question in the owner's words.
- An unknown `OPTION` (`UnknownOption`) exits with 2 and names both lists.

## Consequences

- A result no edge routes still ends with the owner through the implicit `else` edge. But every role's `failed`, a reading
  role's `changed`, the checks' `changed`, an invalid question and an invalid answer each have an edge and a limit that asks, so
  none of them reaches the owner except through a question with options.
- A role that keeps failing costs up to its `rounds` runs before anyone is asked. With an answering role, the round-limit
  question costs one more run of that role.
- A file the worker forgot to `git add` is removed before the checks, and the journal names it. The worker's next run is told
  it, in what was recorded since it last handed over.
- Removing `infrastructure` from `questions.always_owner` changes `tests/engine/test_orchestrator.py`,
  `docs/engine-settings.md` and `orchestrator.md`; the task of decision 6 changes them.
- The workaround edges `worker: failed orchestrator` of the machine settings stop loading with the route rule of decision 5.
  They are removed by hand after decision 1 lands and before the route rule does.
- `product/inbox/agent-question.feature` uses the option ids `by-hand` and `other-way`, because `retry` is the engine's.
