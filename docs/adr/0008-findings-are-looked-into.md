# 8. Findings are looked into

Status: accepted when the owner merges the pull request that adds this file. It amends decision 5 of
`0006-a-task-is-cut-by-whoever-files-it.md` (the key of the shipped list).
Its reader `inbox.open_daemon_notice` is withdrawn by `0017-a-notice-of-a-repository-stands-on-its-own.md`.

## Context

- **Every role may report what it noticed outside its task.** The instructions of `worker`, `reviewer`, `fixer`, `qa`,
  `pr-reviewer` and `splitter` say: put it in `"noticed": [{"location": "path:line", "seen": ..., "why": ...}]`, "each
  item is entered once as a finding for the owner's workflow" (`vataga/shipped/roles/worker.md:58-59`,
  `reviewer.md:42-43`, `fixer.md:48-49`, `qa.md:45-46`, `pr-reviewer.md:45-46`, `splitter.md:66-67`). They do not say
  what to write when there is no line to name.
- **No shipped repository has that workflow.** When a role's result is read, each item of `noticed` is entered through
  `run.enter_noticed` (`vataga/engine/run.py:1869-1874`, called at `:2075`); `findings.enter` asks
  `findings.workflow_of` for the enabled workflow with `works_on = "finding"` and `starts_from = "command"` and raises
  `<repository> runs no workflow with works_on = "finding" and starts_from = "command": a finding has nowhere to go`
  when there is none (`vataga/engine/findings.py:109-115`). The engine then writes one note in the task's journal,
  `a finding of <role> was not entered: <problem>` (`run.py:2076-2077`), and goes on. The workflow `finding` is shipped
  but "Not enabled: list `finding` in the repository's `workflows`" (`vataga/shipped/defaults.toml:4440`, the workflow
  at `:4447`); the shipped list is `workflows = ["task", "pr comments", "pr review", "mention"]` (`:4872`). A test holds
  it off (`tests/engine/test_finding_workflow.py:324`).
- **A finding that is refused is dropped the same way.** `findings.make` refuses a location that is not `file:line`
  (`findings.py:29`, `:46-54`); the refusal is the same journal note. An item with no `location` at all is passed over
  with no note, and so is an item that is no mapping, such as a plain line of text (`findings.py:218-219`).
  `vataga engine finding add` calls the same `findings.make` (`vataga/cli.py:313`), so a refused finding cannot be
  entered by hand either.
- **The owner never sees the note.** A note is a journal line: no inbox entry, no message. The journals of the owner's
  machine, all its repositories, hold 356 such notes from 9 to 18 December: 287 findings with nowhere to go and 69
  refused (mostly a location `path`, `path::test` or `path:function`). On 17 December workers and reviewers of five
  tasks (#1043, #1109, #1135, #1136, #1138) reported 21 times that `tests/live/test_browser_secrets.py` fails because
  the browser it drives is not installed; 15 of the reports had a `file:line` and had nowhere to go, 6 had none and were
  refused. Every one was dropped. On 18 December the owner added `finding` to the machine's
  `repository_defaults.workflows`.
- **What the workflow `finding` does once it runs.** On the owner's machine, in the first two hours after `finding` was
  enabled (18 December, 07:08-09:10), `access-denied1984/vataga` entered 18 findings. Five ended with the notice
  `owner notice: filed`, and six with a question of `triage`. The inbox shows four of those six without buttons: their
  labels hold 67, 73, 82, 100 and 122 characters, over `inbox.label_max` (64, `inbox.py:195`), because the question of
  `triage` is not checked (ADR 0003, decision 4). Several of those questions say the role could not run the tests in its isolation;
  that is decision 6 of ADR 0003, built by #1119. The workflow has `takes_slot = false` (`defaults.toml:4452`), so its
  agents are never counted in `queue.parallel` (`daemon.py:1474-1477`, `:1547`, `:1578`). The owner's standing
  requirement is that `queue.parallel` counts the working agents.
- **Where a list of workflows can be set.** `repository_defaults.workflows` is a list, "the workflows the daemon runs
  for a repository" (`vataga/engine/settings.py:595`), but `repositories.<r>.workflows` is the table of the
  repository's own values of the keys of `[workflows.<name>]` (`settings.py:694`). A list there stops the load with
  `repositories.<r>.workflows must be a table` (`settings.py:904`), and TOML refuses a key that is both a table and a
  list. A repository can set `repository_defaults.workflows` in its own layer, the settings repository's
  `engine/<r>.toml` or the file the hub sends (`settings.py:1733-1741`, `REPOSITORY_FOLDER` `:33`). The machine layer
  is read last (`:1745`), though, so a machine's list wins over it. In the machine file the list is one for every
  repository: on the owner's machine two repositories change workflows of their own
  (`[repositories."<owner>/<name>".workflows.epic]`, `...workflows.task.edges."worker: failed orchestrator"`) and
  run the same list as the others.
- **The readers of the list.** `refs.enabled` reads it and keeps only defined workflows; with no list anywhere it gives
  every defined one (`vataga/engine/refs.py:42-46`). Five places read the raw list instead, through
  `repository_value(..., "workflows")`, which looks at `repositories.<r>.workflows` first, a path that only holds tables,
  so it always gives `repository_defaults.workflows` (`settings.py:1086-1088`):
  `daemon.py:323` (`find`: the references each workflow finds), `daemon.py:1015` (whether the queue is read this poll),
  `refs.py:45` (inside `enabled`), `take.py:58` (`text_of`) and `works_on.py:195` (`member_text`). A name in the list
  that is no workflow is dropped silently by `refs.enabled` and makes `daemon.py:323` look up the source `None`.
- **The question of `triage` goes to the owner.** In `finding` the edge `triage: owner` leads to `@owner`
  (`defaults.toml:4592-4594`), while a question of the worker or the reviewer goes to the answering role first
  (`questions.answered_by`, edges `worker: ask orchestrator` and `reviewer: escalate orchestrator`,
  `defaults.toml:759-771`). The owner's standing requirement is that a role's question reaches the answering role
  first. The edge `triage: invalid question` that a check of its question needs cannot load alone: the scheme check
  wants an `on_limit` ask on a node that returns to itself (`scheme_check.py:147-154`), which #1137 adds as
  `triage: round limit`, and at that limit `run.py:2072-2073` replaces the role's data with its problems, so its
  question would be lost.
- **The settings page writes the machine file through the load's own check** (`PUT /api/settings`,
  `vataga/engine/api.py:934-939`), so a page edit that leaves a file the load refuses is refused.
- **ADR 0006 writes the same list.** Its decision 5 adds `remainder` to the shipped `repository_defaults.workflows` and,
  at the release of #1142, to the machine's (`0006-a-task-is-cut-by-whoever-files-it.md`, decisions 5 and 10).
- **A notice of journal 0 is found by the last open `asked` entry.** `inbox.open_ask` gives the last `asked` entry no
  step has followed. It passes over only a held write's and a stand's entries and reads no `token`
  (`inbox.py:277-286`). The daemon's notices `NOT_UPDATED`, `RATE_LIMITED` and `IDLE` read it to know whether theirs is
  still open (`daemon.py:644`, `:655`, `:790`, `:1602`, `:1634`), and so does the runner's `REVOKED`
  (`vataga/engine/fleet/runner.py:740`). It also reads task journals: whether a task asks the owner and is held
  (`daemon.py:176`, `:1554`, `:1618`, `:2125`, `:2216`), where a guard's question on a branch carries a token
  (`run.py:2463-2464`) and must keep holding its task. The owner's `seen` of any notice writes a step with
  the notice's token (`inbox.see_notice`, `inbox.py:747-748`). After it, `open_ask` gives None, and the daemon writes
  its own notice again although it is still open.
- **A repository's notices already have a place.** Journal 0 of a repository holds its notices; an `asked` entry there
  is an inbox row of kind `notice` with the option `seen` (`vataga/engine/inbox.py:500-512`), the row's output is the
  entry's `reason` (`:507-512`, `:526` for a replica), `inbox._open` keeps notices of different tokens apart
  (`inbox.py:289-302`, `entries.py:43-45`), and `inbox.see_notice` closes one (`inbox.py:721-749`) under the journal's
  `step_lock` (`:728`). The owner's phone gets each question once (`notify.due`, `notify.py:89-97`), cut at
  `TEXT_LIMIT` (3500 characters, `vataga/engine/adapters/telegram_bot.py:31`, `:111`).
- `docs/engine-settings.md:578` and `:622`, `docs/engine-trackers.md:157-161` and `:247`, the glossary row **task
  local** (`product/glossary.md:21`) and the docstring of `vataga/engine/daemon.py:11` describe the list as `workflows`.

## Decision

1. **The workflow `finding` is enabled by default** (the owner's decision). The shipped list of the workflows a
   repository runs gains `finding`; the comment of `[workflows.finding]` says it is enabled by default. A repository that
   does not want it lists its workflows without it (decision 2). The scheme of `finding` needs no code host method
   (`scheme_check.needs_host` gives none), so no repository's host refuses it.
2. **A repository sets which workflows it runs** (the owner's decision). The list moves to a key of its own,
   **`enabled_workflows`**, set in `repository_defaults` and in `repositories.<r>`. The tables of
   `repositories.<r>.workflows` keep their meaning. The name is not `runs`: a **run** is already a process the engine
   started (`product/glossary.md`), and the glossary and the engine already say a workflow is *enabled*
   (`refs.enabled`, `workflow <name> is not enabled`).
3. **One reader, one order.** `refs.enabled(loaded, repository)` is the one reader of the list. It takes
   `repositories.<r>.enabled_workflows` when any layer sets it, else `repository_defaults.enabled_workflows`. For one
   key, the layers rank as for every key: shipped, then the repository's layer, then the fleet's, then the machine's,
   the last one set wins. So `repositories.<r>.enabled_workflows`, in any layer, wins over the machine's `repository_defaults`; a
   `repository_defaults.enabled_workflows` written in a repository's own file still loses to the machine's. The
   five readers that call `repository_value(..., "workflows")` call `refs.enabled`.
4. **The old list is still read, never beside the new one.** `repository_defaults.workflows` written as a list in a
   layer is read as `repository_defaults.enabled_workflows` of that layer, so a machine's old list still wins over the
   shipped new one. A layer that holds both keys stops the load, naming both: one of them would be dropped silently.
   Each load that reads the old name says so once in the daemon's log, naming the file:
   `<file>: repository_defaults.workflows is read as repository_defaults.enabled_workflows; rename it`. A later design
   removes the old name (it then stops the load with `moved to`, `settings.moved`); nothing is migrated on the machine
   now. Setting or resetting `enabled_workflows` through the settings page (`PUT /api/settings`) removes
   `repository_defaults.workflows` of the same layer in the same write, and the page shows the old key's value under the new name, so the move from
   one key to the other is one edit.
5. **A wrong list stops the load.** `repositories.<r>.workflows` written as a list stops the load with a message that
   names `repositories.<r>.enabled_workflows`. A name in either list that is no workflow of the settings or of the
   repository's own tables stops the load, naming the key and the name; until now it was dropped silently.
6. **A finding nothing looks into reaches the owner** (architect). It is one of two kinds:
   - the repository runs no workflow for findings;
   - the item is refused: no `location`, a location that is not `file:line`, an empty `seen` or `why`, or an item that
     is no `{location, seen, why}` at all.

   What happens to it:
   - The task's journal keeps its note as today; the items passed over silently until now get one too.
   - Journal 0 of the repository records the finding and why it was not looked into.
   - The repository has one open notice for them, **`findings not looked into`**. Its output names how many were not
     looked into since that notice opened and lists each in one line:
     `- <location> | <seen> | <why> — <why not> (<role> of <reference>)`.
     - The same finding (the same location, seen and why) is listed once.
     - The list is cut after `findings.notice_lines` lines with `… and <n> more`.
   - The owner answers `seen`, which closes the notice. The next finding opens a new one that counts from one.
   - The owner's phone is told once per notice, when it opens. A finding added to an open notice changes its output
     and sends nothing.
   - A finding listed there is not entered later when the workflow is enabled: nothing reads the records back to enter
     them.

   A repository may keep these records in journal 0 without a notice: `findings.not_looked_into = "journal"`. The
   shipped value is `"notice"`.
7. **A role always names a line.** A location stays `file:line`. The six role texts say what to write when no line is
   at hand:
   - for a failing test, the line of its `def` (or `it(`/`test(`);
   - for a file as a whole, `:1`.

   So `vataga engine finding add` can enter what a role reports. Widening the rule (`path`, `path::test`) is not done.
8. **A finding's agents count toward `queue.parallel`.** `[workflows.finding] takes_slot` becomes `true`, as the
   owner's standing requirement says: `queue.parallel` counts working agents. A finding that waits for the owner holds
   no slot, as a task that waits does not (`held_slots`: a running agent, or a step from its dispatch).
9. **The question of `triage` is not changed here.** It still goes to the owner unchecked, as ADR 0003 left it
   ("`finding` has no route to an answering role"), and a question whose labels are too long still reaches the owner
   without buttons, as on the owner's machine today. Checking it, its limit, and its route through the answering role
   (the owner's standing rule) are one design, #1166: it needs the loop limits of #1135 and #1137 and the owner's
   choice, for each ask of `finding`, whether the answering role may answer it. Decision 1 does not wait for it: the
   owner decided (a), and what a finding asks today reaches him.
10. **No new context.** Decisions 3 to 8 change what legacy code (`vataga/engine/refs.py`, `settings.py`, `run.py`,
    `findings.py`, `inbox.py`, the shipped scheme and role texts) does with a list it already reads and a problem it
    already reports. The notice of decision 6 is the report `findings.enter_all` already makes (`findings.py:213-228`),
    kept where the owner sees it, and the reader of decision 3 replaces five reads of one key. None is reworked
    heavily, so nothing moves into a module (`docs/adr/0002-new-code-by-context.md`, decision 4).
11. **The list of ADR 0006 is this key** (amends ADR 0006, decision 5). The shipped list `remainder` joins is
    `repository_defaults.enabled_workflows`. Whichever of #1142 and the task of decision 2 lands second keeps both
    the other's entry and the new key: when #1142 lands first, the task of decision 2 moves its list, `remainder`
    included, to `enabled_workflows`; when it lands second, #1142 adds `remainder` to `enabled_workflows`. The text of
    #1142 is not changed while its worker runs; this decision is what its review reads. At the release of #1142, `remainder` is added to whichever of the two keys the
    machine's file holds. Decision 4 makes a file with both keys stop the load.

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"]
"enabled_workflows": Leaf("list", description="The workflows the daemon runs for a repository, in order: keys of `[workflows]`; "
                                              "each finds its references through its `starts_from`. `repositories.<r>.enabled_workflows` wins."),
# SPEC["repositories"] (Each)
"enabled_workflows": Leaf("list", description="The workflows the daemon runs for this repository, in order: keys of `[workflows]` "
                                              "or of its own `workflows` tables; unset: `repository_defaults.enabled_workflows`."),
# SPEC["repository_defaults"]["findings"] (existing table, beside `sources`, `label`, `file`, `role`; a repository's own
# `repositories.<r>.findings` takes them as it takes the others)
"not_looked_into": Leaf("str", enum=("notice", "journal"), description="What the engine does with a finding nothing looks into: "
                        "`notice` records it in journal 0 and lists it in the notice `findings not looked into`; `journal` records it only."),
"notice_lines": Leaf("int", minimum=1, description="The findings the notice lists before `… and <n> more`."),
```

```toml
[repository_defaults]
enabled_workflows = ["task", "pr comments", "pr review", "mention", "remainder", "finding"]   # `remainder`: ADR 0006

[repository_defaults.findings]
not_looked_into = "notice"
notice_lines = 30

[workflows.finding]
takes_slot = true
```

- The settings page (`api.py:934-939`): a change that sets or resets `repository_defaults.enabled_workflows` in a layer adds
  `Change("repository_defaults.workflows", remove=True)` for the same layer to the same write; the view shows the old
  key's value under the new key.
- `repository_defaults.workflows` leaves `SPEC`; `flatten` reads a list there as `repository_defaults.enabled_workflows`
  of the same layer (its `segments` are the new key's) and records `(file, "repository_defaults.workflows")` in
  `Settings.renamed`, a list the daemon logs once per load.
- A layer with both keys: `SettingsError("<file>: repository_defaults.workflows and repository_defaults.enabled_workflows
  are both set; keep enabled_workflows")`.
- `repositories.<r>.workflows` given a list: `SettingsError("<file>: repositories.<r>.workflows holds the repository's own
  workflow tables; the workflows it runs are repositories.<r>.enabled_workflows")`.
- A name in `repositories.<r>.enabled_workflows` that is not in `refs.workflow_names(loaded, r)`, or a name in
  `repository_defaults.enabled_workflows` that is neither a key of `[workflows]` nor of the own `workflows` tables of
  a repository in the layers this load reads: `SettingsError("<key> names <name>, which is no workflow")`. A name in
  `repository_defaults` that only some repositories define is kept and, as today, dropped by `refs.enabled` for the
  others. A workflow defined only in one repository's file of the settings repository is listed in that repository's
  `enabled_workflows`, not in `repository_defaults`.
- `vataga/engine/settings.schema.json` is written again from `SPEC`.

### The reader (`vataga/engine/refs.py`)

```python
def enabled(loaded, repository) -> list[str]:
    """The workflows the repository runs: `repositories.<r>.enabled_workflows`, else `repository_defaults.enabled_workflows`,
    each as the last layer that sets it (shipped, repository, fleet, machine), in the order listed; every defined one when
    neither is set."""
```

Its callers instead of `repository_value(..., "workflows")`: `daemon.py:323`, `daemon.py:1015`, `take.py:58`,
`works_on.py:195`; `refs.py:45` is its own body. `settings.check_enabled` names the key the list came from in its error
(`settings.py:1316`).

### The notice (`vataga/engine/findings.py`, `run.py`, `inbox.py`)

```python
def enter_all(engine, items, task=None) -> tuple[list[Ref], list[NotEntered]]: ...

@dataclass(frozen=True)
class NotEntered:
    location: str       # as the role wrote it; "" when it gave none
    seen: str
    why: str
    because: str        # why it was not entered: the refusal or "runs no workflow with works_on = \"finding\" ..."

NOT_LOOKED_INTO = "findings not looked into"     # the text of the notice and its token

def record_not_entered(engine, found: list[NotEntered], role: str, reference: str) -> None: ...
    # under inbox.step_lock of journal 0: appends one record per item and, with `findings.not_looked_into = "notice"`
    # and no open notice of the token, the notice first
def notice_text(records: list[dict], repository: str, lines: int) -> str: ...
    # "<n> findings of <repository> were not looked into:" and one line per distinct finding, cut after `lines`
    # with "… and <k> more"
```

- Every item of `noticed` that is not entered is a `NotEntered`: a mapping without `location` too (`because` =
  `location must be said`), and an item that is no mapping (its text as `seen`, `because` = `a finding is {location,
  seen, why}`).
- `run.py` writes, for each, the task journal note `a finding of <role> was not entered: <because>` and calls
  `record_not_entered`. Its records in journal 0 are `{"not_looked_into": {"location", "seen", "why"}, "because": str,
  "role": str, "reference": str, "source": "engine"}`. The notice it opens is `{"asked": "findings not looked into",
  "token": "findings not looked into", "options": {}, "head": null, "source": "engine"}`.
- The inbox row of that notice (kind `notice`, options `["seen"]`) takes its output from `notice_text` over the records
  after the notice's own `asked` entry, not from `reason`
  (`inbox._daemon_notices`, `:507-512`, and its replica path `:526`). `seen` closes it (`inbox.see_notice`, which keeps
  the token).
- `inbox.open_ask` does not change. A new reader of journal 0, `inbox.open_daemon_notice(entries) -> dict | None` (`inbox.open_notice`, `inbox.py:323-333`, is the wait notice of a task journal and stays as it is), gives the
  last open `asked` entry with no token that is not a held write's or a stand's, taken from `inbox._open`. The
  daemon's notices (`daemon.py:644`, `:655`, `:790`, `:1602`, `:1634`) and the runner's `REVOKED`
  (`fleet/runner.py:740`) call it instead of `open_ask`. So neither the notice of findings nor the owner's `seen` of it
  opens or closes the daemon's own notices, and a task journal reads its questions as today.
- `inbox._daemon_notices(repository, entries, notice_lines: int)` takes the cut of the list. The machine's settings
  reach it through one optional parameter on the chain that lists the inbox:
  `api_json.items(state, engine_of, read=None, loaded=None)` → `inbox.listing(state, engine_of, read=None, loaded=None)`
  → `inbox._replica_items(state, engine_of, read, loaded)` and the local call (`inbox.py:592`). Both calls take
  `notice_lines` from `engine_of(repository).loaded` when the daemon serves the repository, else from `loaded`, else
  the shipped value (`notice_lines = 30`). The callers pass the machine's settings: `api.py:236`, `daemon.py:1915`
  (`open_item`), `daemon.py:1961` (`notify.run`) pass `self.loaded` / `daemon_.loaded`; `cli.py:928` passes the
  settings it loaded for the command.
- `notify` is unchanged: the notice's `qid` is sent once.

### Texts

- The six role texts (`worker.md:58-59`, `reviewer.md:42-43`, `fixer.md:48-49`, `qa.md:45-46`, `pr-reviewer.md:45-46`,
  `splitter.md:66-67`): "`location` is always `path:line`: for a failing test, the line of its `def` (or `it(`,
  `test(`); for a file as a whole, `:1`. An item with another location is not looked into; it is recorded, and listed to the owner unless the repository's
  `findings.not_looked_into` is `journal`."
- `vataga/shipped/defaults.toml:4440`: "Enabled by default (`enabled_workflows`); a repository that lists its own
  `enabled_workflows` without `finding` does not run it." `:4452`: the comment of `takes_slot` goes.
- `docs/engine-settings.md`: a section `## enabled_workflows: the workflows a repository runs` (decisions 2 to 5) and
  `:578` (task of decision 2); `:622` (task of decision 1); the `findings` section says what happens to a finding
  nothing looks into and the two keys of decision 6 (task of decision 6).
- `docs/engine-trackers.md:130` ("the workflows a repository runs are `workflows` in `[repository_defaults]` or
  `[repositories.<r>]`"), `:157-161`, `:247`, `:304`, `:375` and `docs/engine-settings.md:718`: the list is
  `enabled_workflows`; under `[repositories."owner/name"]`, `workflows` holds the repository's own workflow tables.
- The comments of `vataga/shipped/defaults.toml:1208`, `:1918` and `:3466` that tell to list a workflow in `workflows`
  (task of decision 2); `:4735` with the shipped list (decision 11).
- `product/glossary.md:21` (row **task local**) and `vataga/engine/daemon.py:11`: `enabled_workflows`.

### Tests that follow

- `tests/engine/test_finding_workflow.py:324` asserts `finding` is enabled by default.
- The fixtures and tests that write `[repository_defaults] workflows = [...]` (26 lines under `tests/`) keep working
  through decision 4; the ones that read `repository_value(..., "workflows")` read `refs.enabled`.

## Consequences

- Every repository that keeps the shipped list runs the orchestrator, and often `triage`, on each distinct finding its
  roles notice. In the first two hours on the owner's machine that was 18 findings in one repository. With decision 8
  those agents share `queue.parallel` with the tasks, so a burst of findings delays tasks instead of running unbounded.
- Until #1119 lets a role that writes no code run the repository's tests, `triage` often cannot reproduce a finding and
  escalates it to the owner; until #1166, some of those questions come without buttons.
- Reports of one problem in different words are different findings; the orchestrator's `drop` (a duplicate of an open
  task) is what keeps them from becoming tasks.
- The owner's machine already lists `finding` in its `repository_defaults.workflows`; through decision 4 it keeps
  working, and renaming the key is the owner's choice.
- A repository may now run a list of its own, also one that changes a workflow in its own tables.
