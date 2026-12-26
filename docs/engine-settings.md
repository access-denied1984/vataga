# Settings in the UI

The page's **Settings** tab shows every key of the engine's settings (`vataga/engine/settings.py`, `SPEC`) and
writes the ones the owner may change. It is a form over the same layers the engine reads; no key has code of its own
except the providers and roles views.

## Layers

A key's value comes from the first layer that has it: **this machine** (`engine.toml` beside the machine file), then
the **settings repository** (`repositories/<name>.toml`, when a repository is selected), then the **recommended**
values shipped with the engine. The page labels each field with its layer. `Reset to recommended` removes the key from
`engine.toml`, so the layer below shows again.

The UI writes only the machine's `engine.toml` (and role instruction copies under `<machine folder>/roles/`). It never
writes the settings repository and never runs git. A file is written only after the edited machine layer passes every
check `settings.load` runs, for the merge without a repository and for every repository the settings list; an error
names the key (and the repository) and nothing is written.

## Settings that do not load

A workflow of one repository that does not load, at the start or after a change at work, stops that repository only: the core
steps the others, and one problem of the kind `settings` says what is wrong, at once in the queue, the inbox and Telegram
(`GET /api/problems`, `<state>/problems.json`). It closes when the settings load; `seen` puts its row in the inbox away until then.
What is wrong outside one repository's workflows stops the load as a whole.

## Keys

In the API a key is written in TOML dotted-key syntax: segments joined by `.`, a segment quoted unless it is
`[A-Za-z0-9_-]+`, e.g. `queue.parallel`, `repositories."o/app.example".public`, `workflows.task.edges."merge: behind".to`.

- `GET /api/settings` gives the list of sections; `?section=<path>` one of them, `?repository=<name>` everything of one
  repository (see "Reading by section").
- `PUT /api/settings` takes `{"version", "repository"?, "set": {key: value}, "reset": [key]}`. A new provider is one
  `set` of several leaves of one name. It answers with the sections of the keys it set or reset, not the whole view:
  `read` lists them by name (`[]` when no key is set or reset), `sections` and `tables` hold their keys and tables, and a write of a
  `providers` or `roles` key also carries `providers` (and, for `roles`, `roles`), as the read of that section does
  (`product/settings/save-answer.feature`). A key's section is its first segment, read in the merge of `repository` when the write names one. A write relayed to another machine answers as that machine's version does.
- Keys the engine calls secret (a name with `token`, `key`, `secret` or `password`, and `agents.*.env` values that are
  not a single reference) are shown as `set` / `not set` and are not settable from the UI. `agents.*.env` entries are
  written as references only: `{word}`, `{env:NAME}` or `{file:PATH}`.
- Every answer, error and event passes through a redaction of the secret values the layers hold.

## Schemes: `nodes`, `edges`, `interrupts`

A workflow with `nodes` is a scheme. Its keys live under `workflows.<w>` (and `repositories.<r>.workflows.<w>`), one leaf each:
`start`, `on_end`, `again_when`, `starts_when`, and the tables `nodes.<id>`, `edges.<id>`, `interrupts.<id>`. An id holds spaces and `:` but no `.`,
so a key with one is quoted: `workflows.task.edges."reviewer: no_go".to = "@owner"`.

- The layers merge leaf by leaf: a machine `engine.toml` that sets `edges."reviewer: no_go".to` changes that leaf and nothing else of the edge.
  `disabled = true` on a node, edge or interrupt removes the entry of every lower layer.
- A repository's own `repositories.<r>.workflows.<w>.*` leaves are laid over the global ones; each repository's merge is checked on its own, and an
  error names the file, the path, the key and the repository.
- A key a scheme does not have stops the load (`unknown key`), naming the layer file and the key.
- The check is `scheme_check.check` (the same one the scheme's own tests use): an edge to a node that does not exist is an error in every layer,
  the shipped one included. The first error stops the load; the others are in `Settings.problems`, the warnings in `Settings.warnings`.
- A workflow has `steps` or `nodes`, not both: setting both is an error naming both keys (until the old format is gone).
- A settings reload (a file edit or a PUT) with a scheme that does not pass keeps the old settings and logs the error. A file edit that breaks only one repository's workflows is taken, and stops that repository (see "Settings that do not load"). A PUT that would break them, or that leaves them broken, is refused.
- Every result of a step or an ask has an edge that takes it: a default edge (no `when`), or a guard that is true for that result. A node
  with a result no edge takes is refused, and the error names both; a written edge to `@owner` is enough. A role's results follow its
  settings: a `verdicts` entry or the words of its `check` (such as `no scenario` of `walk`) need an edge on every node that runs the role,
  in every workflow. A node with a limit of visits or rounds needs `on_limit`, except the answering role's.
- `options` of an `ask` node are at most three, each of one to three words.
- A `command` node runs `run`, a program and its arguments, in the task's worktree; no shell parses them. The words `{folder}`, `{branch}`,
  `{head}`, `{ref}`, `{file:PATH}` (the file's content) and `{env:NAME}` are replaced; another `{word}`, or a `NAME` that `env` does not list,
  is a load error. The process gets the core's variables `env` names and `RUN_DIR`, nothing else (list `PATH` or `HOME` if it needs them).
  The results are `ok` (exit 0), `failed` and `timeout` (killed because it was still running after `timeout` seconds when the engine next
  looked, so one that ended before that look is `ok` or `failed`; without the key there is no limit; a child started without `RUN_DIR`
  in its environment is not found and survives a timeout or a stop), with
  `data: {exit, tail}`; an output that holds a secret is `***`. Secret means: a secret of the settings, a `{file:}` or `{env:}` value of
  `run`, and a variable of `env` whose name says it is one (such as `token`, `key`, `secret`, `password`); the value of another variable,
  for example a URL with a password inside, reaches the journal if the command prints it. The node needs `repeat = "safe"` or a `done_when`: a run that left no
  result is started again, and a true `done_when` is `ok` without a process.

## Gated writes: what runs only on the owner's approval

The actions `merge`, `merge locally`, `split task`, `reply in threads`, `resolve threads` and `push target` are gated: each runs only on the
owner's `yes` or on a standing yes. A role's result never authorizes them. `push` and `post review` are gated only where the workflow holds the
ask that approves them (`push` of `task` is not).

- The ask that approves an action node is its `requires` key (an ask node of the same scheme; default: the ask the action is registered with,
  e.g. `owner yes on merge`, `owner yes on reply`). A scheme that renames such an ask names it with `requires`. Only an action
  node may have `requires`. The ask must be passed on every path to the node; only the default ask of a merge or a split, which have a standing yes, is exempt.
- Standing yes: `merge_without_owner = true` (`merge`, `merge locally`), `cards.confirm = "none"` (`split task`; no shipped workflow runs it, so the yes holds only in a repository's own workflow),
  `approvals.<action> = "none"` (the action of that name).
- The `yes` is bound to what the write publishes: the head of a merge or a push, the texts and thread ids of the replies, the parts of a split,
  the draft of a review. When that changes, the owner is asked again. An answer recorded without this binding authorizes nothing. A `yes` to
  `<node>: approval` of the replies, resolving or a review also counts for one head only.
- With no such `yes` (no ask before the node, a changed payload, an older answer) the owner is asked at the write itself:
  `<node>: approval`, `yes` or `stop`; `stop` ends the round at the scheme's end node `stop` (without one: stopped by the owner). Disabling the ask node of a gated action does not remove the question.

## `daemon.python`

The interpreter the engine's systemd unit (`vataga engine install`) runs, and the one each installed version's virtual
environment is built from (the launcher runs that environment's `python`, which stays with the version). Machine-only. The shipped default is the name `python3`: the first executable of that name on `PATH`
whose directory is not a virtual environment's `bin` (a `pyvenv.cfg` beside it, or the active `VIRTUAL_ENV`), so removing the
environment that ran the install does not break the unit or the hooks. A value with a `/` is a path and is used as given. The
unit also sets `Environment=PYTHONPATH=<clone>`, which brings the engine's own code but not its dependencies. The QA scenario
reader (`vataga/engine/walk/scenarios.py`) needs the third-party package `gherkin-official` (version 43.1 or newer): install
it where the unit's interpreter, this one, can import it. An installed version does not install it either: its environment
sees only the site directories of the Python that ran the install. The adapter programs (`agents.<a>.program`) need two more
third-party packages, `jsonschema` (version 4 or newer) and `websockets` (version 12 or newer), declared as runtime dependencies of the package;
install them where the unit's interpreter can import them too. An adapter whose interpreter lacks one reports it as the reason of its
`describe` (`the engine's interpreter lacks jsonschema (<interpreter>)`), and a `run` without it ends `failed` with that reason. `vataga doctor` (check `interpreters`) names a launcher or unit file whose interpreter does not exist.

## `daemon.code_repository`, `daemon.code_ref`, `daemon.runtime_path`: the code the core runs

`daemon.code_repository` (machine layer; unset = never restarts) names the repository the core's code is of; its `remote`,
`base` and inbox are used. `daemon.restart_on_update` (shipped `true`) turns the update off.

`daemon.code_ref` (machine layer, shipped `""`) is the branch or tag the core runs; empty: `repositories.<r>.base`, else
the code host's default branch. A branch wins over a tag of the same name. `daemon.runtime_path` (machine layer, shipped `""`)
is a clone the core runs from and only it updates; empty: the checkout the package is in. Then an update checks the ref out
in that checkout (the ref's branch, or a detached tag), leaving whatever was checked out there, also at start.

`vataga engine install` creates the clone at the ref, from the remote of the source the install runs from, and writes a unit
whose `PYTHONPATH` is the clone. An existing clone is left as it is. Changing `runtime_path` needs a new `engine install` and
`systemctl --user daemon-reload`.

`vataga engine install` writes `vataga-core.service`, and stops, disables and removes the `vataga-engine.service` of an earlier
release where it finds it; no run is stopped by it. A core that starts ends the orphan watcher an earlier release left (the holder
of `daemon/watcher.lock`) before it does anything else.

## `queue.take`: which cards make the queue

`queue.take` (shipped `status`; machine and settings layers) and `repositories.<r>.queue_take`, which wins for its repository.

- `status`: every card in the repository's queue status (`statuses.queue`); those `queue.order` names go first, the others follow
  as the tracker lists them.
- `order`: only the cards `queue.order` names. A name is `<repository>#<number>`: a task, or an epic, which stands for its open
  tasks in dependency order (an epic workflow's own reference, `<repository>#epic-<number>`, names the same epic). A named card
  is taken while it is open, whatever its status; nothing else is taken. Cards in the queue status that are not named are not
  started; the queue lists them as "not in the order". The sources that are not the queue (pull requests, mentions) are not
  affected.

When a task is split, all parts enter the queue status and inherit the required blocker relationships before the source closes. In `order` mode the engine also inserts missing part references immediately after the first eligible source or its open direct parent epic in `queue.order`, keeping existing entries in place. It verifies the effective order before closing the source; if admission cannot be verified, the source stays open and the split is retried. A runner cannot write an order owned by the hub. In `status` mode splitting does not edit the machine order.

A run already under way finishes whatever the setting becomes; a change applies to the next pick. `GET /api/queue` has `take`
(the value per repository), `not_in_order` (`ref`, `title`) and `unresolved` (`ref`, `reason`: `closed`, `unknown`,
`no open task`); `vataga engine queue` prints the same.

Under `order` the queue screen's "add" and "remove" still change only a card's status: they move a card the order does not name
into or out of "not in the order", and a named card stays in the queue; neither changes what is taken. A named epic's tasks are
shown at the epic's place; a task named by itself and through its epic stands where it is named first. Dragging a row (or "move to top") moves the names, it does not change them: an epic stays
one name, placed where the first of its tasks' rows is, a name with no row moved (closed, unknown, an epic with no open task) keeps
its place, and a card that no name stands for is not added. When any repository takes by order, the screen sends the moved rows as
`PUT /api/queue {"rows": [...]}` for this; `{"order": [...]}` replaces `queue.order` as given.

A task that already works against its epic's branch (`epic_branch`) keeps that epic, also when the epic leaves `queue.order` or the
queue status. A name that is no card (a pull request, a comment) orders its own source and is not listed as unresolved.

## `checks_from`: where a task's checks come from

`checks_from` says who judges the head of a task's branch in step `checks`:

| Value | The step |
| --- | --- |
| `command` | runs the repository's `check` command in the task's worktree, on this machine (the shipped `task local` workflow) |
| `codehost` | reads the code host's result for the head; no command runs, so the machine carries no test load |
| `both` | reads the code host first (a `failed` or `pending` result ends the step), then runs the command |

Set it per repository (`[repositories."owner/app"]`) or per workflow (`[repositories."owner/app".workflows.<w>]`); the workflow's value
wins. To move a repository to the code host, set the key in the machine's `engine.toml`:

```toml
[repositories."owner/app"]
checks_from = "codehost"

[repositories."owner/app".workflows."task local"]
checks_from = "codehost"
```

The shipped `task local` workflow sets `checks_from = "command"`, so the workflow override above is required for it.
Set the same override for every other workflow that explicitly sets `checks_from`; a repository-level value alone does not replace those values.

Before that, make sure the host has something to report: the repository needs a workflow that runs on a push to a task's
branch (`feat/**` as shipped), since the workflow `task` reads the checks before it opens the pull request (this repository's
is `.github/workflows/pr.yml`) and that is green on its default branch; a `check` command is no longer needed.

When the checks fail, the worker is told the name and the link of each failed check run and the failure annotations it carries, not its
log. So the workflow should name what failed in an annotation (`::error::...`), as `.github/annotate-failures.sh` does here.

What the engine then waits for, for the head commit of the task's PR (GitHub: check runs plus the combined commit status):

- `pending`: some check run is not completed or has no passing conclusion, or the status is `pending`. The step waits ("checks are
  pending") and reads again; it never times out by itself.
- `passed`: every check run completed with a passing conclusion and the status is not failing. The task goes on to review.
- `failed`: any failed check run, or a status of `failure`/`error`. The failure goes back to the worker.
- `none`: the host reports no check at all for the head. Nothing is waited for and the head counts as unchecked, so a repository
  whose workflow does not run on every PR (a path filter, a draft filter) is not protected by `codehost`.

The result is bound to the head: a new push is a new head and is read again. A required workflow that is flaky keeps the task red, which
is why the `pr` workflow must be trustworthy before the switch (see `tests/test_ci_python.py`: its Python is the lowest `requires-python`).

## `repositories.<r>.mode`, `.schedule`, `.parallel`: a repository's own mode, schedule and slot cap

Each is optional and wins for its repository; unset, the repository follows the queue.

| Key | Values | Unset |
| --- | --- | --- |
| `repositories.<r>.mode` | `always`, `schedule`, `pause` | `queue.mode` |
| `repositories.<r>.schedule` | windows `"HH:MM-HH:MM"` (local time), used by mode `schedule`; machine layer only | `queue.schedule` |
| `repositories.<r>.parallel` | a whole number of at least 1 | no cap below `queue.parallel` |

The repository's `mode = "always"` also wins over `queue.mode = "pause"`. A paused repository finishes the step it is in and starts no
next one. `queue.parallel` stays the total of the machine: a repository's cap bounds its share, and what it does not use the others
take. A slot is held by each running agent and by each started step until it is collected, for the agent it may launch.

`PUT /api/queue/repositories/<r> {mode?, schedule?, parallel?}` writes the keys to the machine's `engine.toml` and answers 200 with
the repository's `{name, mode, schedule, parallel, in_use}` (400 names the refused field, or `repositories.<r>.engine` for a
repository the engine does not serve; 404 an unknown repository). On a machine with `hub.url`, `mode` and `schedule` are not the
machine's own keys: its `engine.toml` may not set them, so the request answers 400 for them; `parallel` is its own. `GET /api/queue`
has the same rows in `repositories`; `vataga engine queue` prints them (without `in use` when no core answers).

## `stack_in_epic`

`repository_defaults.stack_in_epic` / `repositories.<r>.stack_in_epic` (bool, shipped `false`, next to `stack_on_blockers`). With `epic_branch`
on, a member of an epic starts on the branch of its blocker whose open PR holds the heads of the PRs of its other open blockers; when the blocker merges,
its own PR is retargeted onto the epic branch, or onto the branch of another open blocker that then holds the rest, and the
`merge gate` holds it until it is on the epic branch. A member waits (is held, with the base kept) when no open blocker's PR holds the others; a blocker without an open PR is waited for but does not move the member off the open member blocker's branch. `task local` ignores it. The setting needs
`merge_method = "merge"`: squash and rebase rewrite the blocker's commits, so the settings check refuses the pair, naming both keys.

## The queue tree

The core builds the queue tree again at each pass of a repository; the snapshot of an epic (members, their states, dependency
order) is derived from it. `daemon.queue_refresh` does nothing. `daemon.epic_refresh` is refused with a message naming it.

## `sources.<service>.show`, `show_login`, `settle`: where a service that does not answer is shown

The tasks that wait for one account of a service (the code host with its git remote, the tracker) share one problem, kept in
`<state>/problems.json`. It closes by itself when no task waits for the service any more.

| Key | Shipped | Meaning |
|---|---|---|
| `show` | `{ queue = 0, inbox = 600, telegram = 3600 }` | seconds from the start of the problem until it is shown in each place; a place left out is not used, `{}`: nowhere |
| `show_login` | `{ queue = 0, inbox = 0, telegram = 0 }` | the same while the reason is a refused login |
| `settle` | `600` | seconds a service has to answer before its next failure is a new problem |

`sources.default` holds the shipped values, `sources.<adapter>` replaces a table whole; the keys are the machine's.
`providers.<p>` takes the same three keys, with `sources.default` as their shipped values. A hold of a provider is a problem of
this kind: its tasks are those whose role has no open model, and it closes when the hold ends or a run of the provider succeeds. `release` on its row (also
`vataga engine answer <question> release`) lets go every hold of its account. `GET /api/problems`
answers the problems `show.queue` shows now. In the inbox `seen` puts a row away until it is a new problem. `telegram.quiet_hours` holds
for the message; `telegram.notify` does not filter it.

## `daemon.idle_notice`

Seconds (shipped 900; machine and settings layers; 0 = off). When a repository has a free slot (fewer running agents and
steps than `queue.parallel`), a task of it is ready (no problem of a service holds it), starting is allowed (`queue.mode` or the
repository's own, no cause of the machine check) and no step of the repository has started for this long, the inbox shows one
notice, "the queue stands still", in the repository's journal 0. The next start of a task of the repository closes it; a stall
after that posts a new one.

## `daemon.disk_min_mib`, `daemon.inodes_min` and the check of the machine

Before a repository takes a task the core checks the machine on the pass interval of the repository (`engine/machine_check.py`):

- the limits of every subscription provider a role lists can be read (a reading that fails is a cause, `limits:<provider>`; a recorded reading younger than `report.reading_reuse` is taken, so the poll of many repositories reads each account once per that time);
- the tracker's token works (a poll or queue read that fails with a refused login, `Bad credentials` or 401, is the cause `tracker`);
- the state folder and the temporary folder have `daemon.disk_min_mib` MiB (shipped 512) and `daemon.inodes_min` free inodes
  (shipped 1000; a file system that counts no inodes is not looked at), and a file can be written in them (`disk:state`, `disk:tmp`); 0 turns a minimum off;
- the repository's checks can run: the program of its `check` command is not missing (when `checks_from` is `command` or `both`) and
  the interpreter of the agents' hooks exists (`checks:<program>`, `checks:interpreter`). The program is the first word of the command
  after its assignments (`A=1 make`); the shell that runs the command (`sh`) is asked for it (`command -v`), so a keyword or a builtin
  (`if`, `cd`) is no missing program. Only a program that is surely missing is a cause. Nothing is a cause when the word is not a plain
  name or absolute path (`$HOME/bin/x`, `(cd x`, `./check.sh`, which is found from the task's folder), when the command sets `PATH`
  before it, when an assignment before it holds a substitution or a shell operator (`A=$(date +%s) make`), or when the command cannot be
  split into words: the check itself tells what is wrong with such a command.

While a repository has a cause it starts no new step (a step that is running goes on to its end), and its journal 0 holds one inbox notice
per cause, "the machine is not ready: ..." (token `machine:<cause>`). The notice closes by itself at the first check that finds the cause gone,
and the repository takes tasks again at that check (up to one pass interval after the cause clears); nothing is to be restarted. Both settings are in the machine and settings layers.

## `machine.needs`: what the machine needs

`[machine.needs.<name>]` is one need. The core checks it when it starts and every `every` seconds, and at once when a step
reports it missing. A step that may need one not yet checked waits until it is. An unmet need is mended by its `fix`, one at a time and only while no run uses it, once until `every` passes or the
engine is on another commit. What stays unmet is one problem of the machine (`need:<name>`) with what the command said: only the tasks
that need it wait (a need unmet in some repositories stops the steps of those alone), nothing is counted against them, and they go on when
the check passes. Role steps wait, and so do the commands the engine runs for a task (checks, reruns, `setup`, command nodes), which have no
`role` and no `agent`; a role that was to answer a question does not send it to the owner while it waits. A check that raises leaves its own
need unmet. Missing skills that no `skills` need is for make the step wait and be tried again, with a notice. A step that meets a full disk waits for the
need whose check is `disk`. A need of the check `disk` or `check program` with no `fix` has a problem only once a step reported it: the
check of the machine above tells of it already. A command of a need with `inside`, and the check `isolation` (the engine's Python
starts), run inside the boundary as a run of each served repository the need is for would (the ones the core pulls included); a repository whose runs are not isolated
is not looked at. The other checks of the engine always run outside, and so does `fix`. `skills` asks the agent of every model a
role lists or a rule may add.

| Key | Meaning | Left out |
|---|---|---|
| `check` | a command (exit 0: met), or a check of the engine: `skills`, `disk`, `check program`, `deny list`, `isolation` | required |
| `fix` | the command that mends the need; `""`: only told | `""` |
| `for` | a condition over `repository`, `workflow`, `role`, `agent` | every task |
| `inside` | the check runs in the isolation of the runs it is for | `false` |
| `every` | seconds between two checks | 3600 |
| `timeout` | seconds either command may run | 600 |
| `show` | `{place: seconds}`, as `sources.<service>.show` | 0 everywhere |

The five checks of the engine are the shipped needs. The keys are commands the engine runs, so only the shipped settings and the
machine's own `engine.toml` write them: a settings repository and a hub are refused, and so is the public listener, whatever
`web.public_readonly` says.

## `report.reading_reuse`: a recent limit reading is not read again

Before a role starts the engine reads each subscription's limits (`claude -p /usage`, the Codex app-server). The readings are
written to `<state>/providers.jsonl` (at most once per `report.reading_interval` per provider). Each line names the account
(`providers.<name>.account`, else the provider's name; a line without one is its provider's), and providers of one account share
their readings: the line with the newest `at` counts. A provider's latest line younger
than `report.reading_reuse` seconds (shipped 300) is used for a model choice, and for the provider rows of the Settings screen,
instead of running its reader; a line older, absent or unparsable runs the reader as before and records its reading. A line
whose `five_hour_resets` or `week_resets` has passed is not used. A failed read is not recorded, so the next choice reads again.
`0` reads at every choice. Callers without a state (`engine providers` on the command line) always read.

In a fleet the readings of one account are one window across machines: each runner sends its new lines to the hub with its
poll, the hub keeps them in `<state>/fleet/readings.jsonl` for `report.readings_keep` days and answers with the newest line
of each account, which the runner keeps in `<state>/fleet/ledger.json`. The newest `at` counts, whichever machine took the
reading; a runner cut off from the hub goes on with its own readings and the last ledger.

## Hand edits and `409`

`version` is the sha256 of `engine.toml` as the page read it. The file is still the owner's: editing it by hand is
allowed at any time. If the file changed after the page read it, the next `PUT` answers `409 {"error": "settings
changed", "version": <current>}`, writes nothing, and the page reloads ("changed elsewhere, reloaded"); the hand edit is
kept. Keys the file defines as a dotted key or inside an inline table are rewritten where they are, every other byte of
the file stays. When an edit cannot be proven to change only what was asked (for example inside an array of tables), the
answer is `409 {"error": "edit <key> in engine.toml by hand"}`.

Instructions of a role have their own routes, `GET|PUT|DELETE /api/roles/<name>/instruction`; their `version` is
`<sha256 of engine.toml>.<sha256 of the instruction file>`, so a hand edit of either makes the next write `409`.

A line `{include: common/architecture.md}` in an instruction is replaced by the text of that file, so the role gets it in
its prompt (a link to a file does not do that: an agent may not open it).

- The line stands alone (spaces around it are allowed). Other text in braces stays as it is.
- The path is relative to the folder of the instruction file. An absolute path, a path with `..` and a link that leads out
  of that folder are refused.
- An included file holds no `{include: ...}` line of its own.
- A missing, unreadable or refused file stops the run before the agent starts: the run ends `failed` (kind `client`) and
  the reason names the instruction and the file. `vataga engine role-probe` prints the same and exits `1`.
- The settings page and `GET|PUT /api/roles/<name>/instruction` show and save the instruction as it is written, with the
  line. A saved instruction is a copy under `<machine folder>/roles/`, so its included files are read from that folder:
  put them there (the included files are not copied). Their edits are not part of `version`.

## Reading by section

`GET /api/settings` answers the version and the list of sections (`path`, `title`) and nothing else.
`GET /api/settings?section=<path>` answers that section's keys and tables; `providers` and `roles` also carry the state
of the providers (and, for `roles`, the pick of each role). With `repository=<name>` and no `section` the answer is the
whole merge of that repository. Add `repository=` to a section read for that
repository's values.

The provider and role state of every answer comes from the readings the engine stored (`providers.jsonl`); reading the
settings runs no probe. A `local` provider is shown by the engine's latest check of its current `url`
(`<state>/local_checks.json`, written each time the engine chooses a model of a role that names it). A provider with
nothing stored is closed as `not read yet`.

With the fleet on, a provider that only other machines declare (`fleet-providers.json`) is listed too: kind and models as
reported, no layers, closed as `provider <p> is not on this machine`, and `machines` names where it is. A provider the
machine declares carries the same `machines` (empty when no other machine reports it). `engine settings show` prints a
line `provider <p> (<kind>): on <machines>` for each (`on no machine` when none holds it).

## `roles.<r>.rejects` and `report.models.producers`: judging a producer run by its review

`roles.<r>.rejects` (list, a subset of `roles.<r>.verdicts`, default `[]`; shipped `roles.reviewer.rejects = ["no_go"]`) names the verdicts that send the
reviewed work back. `report.models.producers` (list of role names, shipped `["worker", "fixer"]`) names the roles whose runs are judged. A producer run that
ended with a result is judged by the first later result of a step in `report.review_steps` on the commit it produced (`data.commit`, else the head of its
result): `accepted` when the result is in that role's `passes`, `rejected` when it is in its `rejects`. Any other result of the reviewer (`failed`, `escalate`)
is skipped and the next review of that head decides; none decides: the run is not judged. A review step with no `rejects` never rejects.

The report (`GET /api/report`, `vataga engine report`) shows the result as two blocks, always present (empty lists without a run). `models`: one row per
`(model, role, machine)` with a run started in the range (`machine` is `""` for this one): `runs`, `failed` (the agent's own `failed` result; a stop, an
abort and a release are no failure), `stopped`, `aborted`, `released`, `going`, `accepted`, `rejected` (producer runs only), `rounds_per_task` (median of the
row's runs per task), `run_minutes` (median of ended runs, start to end) and `tasks`; a figure with no data is `null`. `model_starts`: per provider and machine,
the `runtime: start` entries in the range: `starts`, `failed`, `start_seconds` (median of the `ready` starts). `first_review` is computed as before.

## `web.first_screen_ms`

The time budget in milliseconds of the reads the first screen of the Settings tab makes (`?section=look` and
`GET /api/look`). Shipped `500`; a test holds the engine to it.

## `web.budget_kb.<page>`

What a page of the owner interface may take: the KB (1024 bytes) of the answers of its reads, the inbox count
included. The pages are `inbox`, `tasks`, `queue`, `report`, `settings` and `providers`. Shipped `100`;
`tests/test_page_budget.py` holds the engine to them on a state with hundreds of tasks and journals.

## `web.row_output_chars`

The most characters of a task's last output a row of the page's lists carries (`GET /api/tasks?view=page`). Shipped
`200`; the task's own page and `GET /api/tasks` have the whole output.

## `web.settings_edit`

Machine layer only; a list of the listeners that accept settings writes: `local`, `public`. Default
`["local", "public"]`. A listener not in the list shows every field read-only and answers `403` to a write. `[]`
turns the screen into a viewer.

## `web.public_readonly`

Machine layer only; a list of patterns of keys that are shown but not written from the **public** listener (the Mini
App behind the tunnel; the local listener is not affected). A pattern is dot-separated segments, `*` matching one
whole segment; it matches a key when it matches the key's first segments, so `api` covers every `api.*`. Shipped:
the listeners and credentials (`api`, `telegram`, `web`, `funnel`, `daemon`, `agents`, `skills`), the boundary a role runs in (`isolation`), what runs a
repository (`repositories.*.check`, `repositories.*.setup`, `repositories.*.live_check`, the same two of `repository_defaults`, `repositories.*.merge_without_owner`, `repositories.*.approvals` and `repository_defaults.approvals`), `providers.*.credits|url|config_dir` and `roles.*.instruction`.

The workflow schemes (`workflows.*` and `repositories.*.workflows.*`: nodes, edges, interrupts) are not in the list: the
phone edits them, and every write is validated per repository before the file is written.

From the public listener a `set` of a matching key answers `403`; so does a `reset` of it, a `reset` of a table that
holds one on this machine, and an edit of a role instruction. Nothing is written in those cases. Edit the list in
`engine.toml` from the local listener or by hand.

## `isolation`: the boundary a role runs in

`vataga/engine/isolation.py` builds the command of a role that runs isolated: inside it only the existing paths of
`isolation.expose` (read-only) and the writable paths of the launch (with a private `/tmp`) exist, the paths of
`isolation.hide` are masked, and the environment holds only what is kept. The network is not restricted.

In a repository that `isolation.require` names, roles, the `check` and `setup` commands, `command` nodes and chat start
inside it; while it may not be used, the step waits `isolation required for <repository>: <reason>` and a chat message
fails with that text. A role or `command` node also waits when what it would be given (a live-check value, a variable of
`env`, a `{env:}` or `{file:}` word) holds a protected credential value. Process adapters and tool checks run outside: they are the engine's own channels. The `started` entry of a run
records `isolation`: the adapter, or `none`.

Known limit: a run inside cannot use git in its worktree, whose git directory lies in the main checkout, outside the
boundary. Do not enable an adapter for a repository that must be isolated yet.

| Key | Meaning | Whose |
|---|---|---|
| `isolation.adapter` | `none` (shipped), `bwrap` (needs bubblewrap) or `unshare` (util-linux and unprivileged user namespaces) | the machine's |
| `isolation.require` | `shared` (shipped): a repository whose `repositories.<r>.machines` names more than one machine must be isolated; `all`: every repository | the fleet's |
| `isolation.expose` | paths visible read-only; `~` and `{uid}` expanded, a missing path is skipped | the machine's |
| `isolation.hide` | paths masked inside the exposed and writable ones; the same expansion. Every file a `*_file` key of the machine names is masked too | the machine's |
| `isolation.env` | names of the core's variables a role gets, besides the launch's own | the machine's |
| `isolation.protected_env` | `fnmatch` patterns of names that never get inside, whatever their source | the machine's |
| `isolation.timeout` | `30` (shipped): seconds one command that tries the boundary, or reads a credential for that, may take | the machine's |

The shipped values are in `defaults.toml`. A file that `/etc` only links to outside the exposed paths (a
`/etc/resolv.conf` that points into `/run`) is not there inside: add its folder to `isolation.expose`.

The boundary is used only when no protected credential is reachable inside it. The protected values are what the
machine's `*_file` keys' files hold, the token of `gh auth token` and the password of `git credential fill` for each
served code host, read outside; a value shorter than 8 characters is ignored. The check refuses, naming the reason,
when the adapter is `none`, missing or failing; when `git` or `gh` inside answers with a credential (tried once per
core start); when a kept variable holds a value; or when a file of the exposed home paths, the worktree or a run's
state folder holds one, or cannot be read. Hidden paths are not read. The first scan reads every such file; later ones
read only the changed files (`<state>/isolation/scan.json`, which holds paths and no value).

`vataga engine isolation probe` tries the boundary on this machine and prints one JSON object (`adapter`, `ok`,
`reason`, `checks`); it exits 0 only when every check passes.

## `tests`: the machine's test queue, the tool and a repository's suites

Each check, `setup` and agent run gets the variables of the test tool
(`tools/test-affected`) from these keys, so all repositories on a machine queue their tests on one lock.
`command` nodes receive only their explicitly selected environment variables.

| Key | Variable | Meaning | Whose |
|---|---|---|---|
| `tests.queue` | `TEST_AFFECTED_QUEUE` | The lock file (`~` expanded; it must be absolute; its folder is created). Shipped `~/.local/state/vataga/test-affected.queue`. Empty: no machine queue, each repository keeps the tool's own default. | the machine's |
| `tests.reserve_mib` | `TEST_AFFECTED_RESERVE_MIB` | The memory reserve of that queue, in MiB (shipped `8192`); set only with a set `tests.queue`. It wins over a config's `queue.reserve_mib`, so every process on one queue counts one capacity. | the machine's |
| `tests.tool` | `VATAGA_TEST_AFFECTED` | The tool: an executable file of any name. Empty (shipped): `tools/test-affected` beside the running `vataga` package. | the machine's |
| `repository_defaults.tests.config`, `repositories.<r>.tests.config` | `TEST_AFFECTED_CONFIG` | The repository's suites config: an existing file; a relative path is relative to the machine settings folder. Empty (shipped): the tool reads the repository's own `tools/test-affected.json` of the checked commit. | the repository's own |

A missing or wrong value is a settings error naming the key.

From the engine's environment, every name that starts with `TEST_AFFECTED_`, `VATAGA_TEST_AFFECTED` or
`VATAGA_HOOK_DATA` is dropped from every run (also from the environment an isolated run is built from), so a run with an
empty test setting gets no inherited value of it. The variables above are the run's own: they survive the isolation's
environment filter, and `agents.<a>.env` can still set any of them for one adapter. They are never recorded in
`hidden.json` or the secrets file.

## `hooks` and `tests.forbid`: what an agent run may not do

Every agent run of a repository gets the client hooks of `repository_defaults.hooks.<name>` (a repository's `repositories.<r>.hooks.<name>`
wins leaf by leaf): `event` (`before_tool`, `after_tool` or `prompt`), `matcher` (`shell`, `read` or `edit`; empty: every tool), `command` (the words after
`vataga hook`; the first is a client hook, and the hook's own check of the rest runs at load) and `timeout` (seconds). The shipped
`command gate` runs `command-gate git-add wait test-run` on every `shell` call (`event = "before_tool"`, `matcher = "shell"`).

`tests.forbid.<name>` (`repository_defaults.tests.forbid` and `repositories.<r>.tests.forbid`) is the data of the gate's `test-run` rule: a
program an agent may not run as a whole suite. Keys: `program`, `forms`, `paths`, `value_options`, `pass_options`, `refuse_options`,
`need_options` (lists of text), `bare` (true: no positional word is a whole run) and `instead` (what the refusal tells to run). `program =
"{tool}"` is the name of the test tool (`tests.tool`), so a renamed tool is still judged. Each entry is checked at load; the error names the key.
The shipped `test-affected` entry refuses the tool without `--range` and with `--all`, `--rerun`, `--merge`. A test directory given to a runner
(`npx vitest run src/actions`) is not judged by `forms` (only exact positional words are): the refusal text and the role's instructions
steer to the tool.

The words of a hook are the client's own no more: `event` is `before_tool`, `after_tool` or `prompt` (shipped `before_tool`), and `matcher` is
`shell`, `read` or `edit` (shipped `shell`; empty: every tool). The old words are refused at load, naming the new one: `PreToolUse`,
`PostToolUse`, `UserPromptSubmit` for `event`; `Bash`, `Read`, `Edit` for `matcher`. A client that does not take a hook's event is closed for
the role with the reason `<adapter> cannot run hook <name> on <event>` (from the adapter's `describe`), and a client that cannot be described
with `<adapter> is not usable: <reason>`.

How a client receives the hooks is the adapter's business: the engine puts the entries and the gate's data in the run's `run.json`
(`hooks`, `gate_data`), and the adapter runs each hook at its event as `vataga hook <command words>` with the engine's own interpreter and package
(`PYTHONPATH=<engine root>`, `python -P`), never a `vataga` package of the worktree, and the run's folder in `VATAGA_RUN_HOME`. The gate reads
`gate_data` from `$VATAGA_RUN_HOME/run.json` and, for its `wait` rule, the last completed `shell` calls (`input.command`, `output_sha`) from
`$VATAGA_RUN_HOME/events.jsonl`. `agents.<a>.hooks_args` is refused (`agents.claude.hooks_args is gone: ...`): the adapter hands the hooks to
its client itself. The journal's `started` entry of the agent says which hooks the run carries (`hooks`: the names, or `none: <why>`).

A hook that exits 2 denies the call with its stderr as the message; one that exits any other way, prints an answer that is not a decision, times
out or crashes denies it too. The gate therefore fails closed: an unreadable `run.json`, a bad entry, an unknown rule or a crash exits 2.

## `token_file`: the key of the tracker

`repositories.<r>.token_file` (machine layer) is the file with the key of the repository's tracker. It is the GitHub token
only when `tracker` is `github:<owner>/<name>` or unset; with any other tracker, GitHub (pull requests, checks, merge) is
read with the machine's login (`gh auth token` in the repository's `path`).

## `setup`: a command run in the new worktree

`repositories.<r>.setup` (machine layer; shipped `""`, also a key of `repository_defaults`) is a shell command the step
`setup` runs in the task's worktree (an epic's: its epic worktree) before any role starts, e.g.
`ln -s ../../.venv .venv`. The step stands after `branch` in `task` and `task local`, after `epic branch` in `epic` and
`epic local`; with no command it is skipped. It runs like the `check` command: a process of its own whose handle is
journalled before it starts, found again after a restart of the core and never started twice. On exit 0 the engine writes
`<state_root>/setup/<sha256(realpath(worktree))[:16]>` (outside the worktree, removed with it) with the sha256 of the command and records `setup: ok`; a recreated worktree or a changed
command makes that entry stale, and `setup` runs again before the next role (also before the worker a base conflict
routes to; an open question is not taken back, and its answer is not refused for `setup` alone). Exit ≠ 0
or `daemon.setup_timeout` seconds (shipped 600; the process group is killed) record `failed` with the last
`daemon.output_tail_lines` lines (shipped 20); the core tries it again until the task waits for repair (see "A step
that keeps failing"). A `setup` that lost its process has not failed: see "A lost run". A Stop during
`setup` stops its process group before anything is cleaned up. The public listener shows `setup` and does not write it.

## A lost run

A run is lost when it ended without saying how:

- an agent left no result, and its wrapper wrote no exit code or the code of a killed process (137, 143);
- a command run (a check, a setup, a command node, a stand) has no exit code and no timeout mark. A command that exits 137
  by itself has failed, and one killed for its timeout has not been lost.

The step first stops what is left of the run: SIGTERM, then SIGKILL at its next pass. Once nothing is left it records
`aborted` with `lost` (`daemon gone`: the orphan watcher of an earlier release stopped the run; `process gone`: any other loss), and the core
runs the step again at once. A lost run is not a failure: `daemon.failures` does not count it. After `daemon.lost_limit` (shipped 5)
runs of one step in a row that ended again for a cause outside the model (lost, `too large`, `no result` or `client`; none of them a
failure) the task waits for repair (see "A step that keeps failing"); a result of the step, or an answer of the owner, starts the count again. A result of
another step does not. A failure of a service (the code host, the tracker or the git remote: no
connection, a timeout, a 5xx, a rate limit, a refused login), a run its provider refused (`limit`, `unavailable`, `auth`) and a
merge conflict are counted by neither limit. The core counts them with the function behind the facts
`failures_in_row` and `aborts_in_row`.

When the owner of a left process cannot be told, or a process outlives SIGKILL, nothing is started beside it: the step
records `error`, which counts as a failure of the step.

## A wait that says why

A `wait` node with `why` (a text), `why_from` (a fact of a text or a list of texts) or both tells why it holds:

```toml
[workflows.task.nodes.gate]
kind = "wait"
until = "'go' in labels"
why = "not marked to go"
why_from = "labels"
notice = true            # also a notice in the inbox
next = "stopped"
```

The journal gets one waiting entry with the text and the reasons, once per change of them, also as the first entry of a task
never started, and the row of the queue shows them: `waits: gate: not marked to go: red`. With `notice = true` the engine also
opens one notice in journal 0 of the repository (token `wait:<name of the reference>`, option `seen`). Other reasons close it and
open another; `seen` puts it away until the reasons change; it closes when the task no longer waits at such a node, is closed
or stopped.

## A step that keeps failing

The scheme of the workflow says what a failure does. Each shipped workflow has the interrupt `step fails`, of the phase `first`
with `order = -1`, so it comes before every other rule of every step:

```toml
[workflows.task.interrupts."step fails"]
phase = "first"
order = -1
when = "(failures_in_row >= 3 || aborts_in_row >= 5) && failed_on == engine_commit && failure_age < 3600"
to = "wait for repair"

[workflows.task.nodes."wait for repair"]
kind = "wait"
until = "false"        # left when the interrupt no longer holds: the task goes on where it was
recheck = 300          # a wait: seconds after which it is decided again
next = "stopped"       # any end of the workflow; never taken
```

Before the interrupt holds, a failed step is tried again after `daemon.poll_interval`. A task it holds waits, takes no slot and
asks nobody. It is tried again, once each time, when the engine runs another commit and after an hour. A `first` interrupt that
leads to a wait and reads only `failures_in_row`, `aborts_in_row`, `failure_cause`, `failure_age`, `failed_on`, `words_in_row`
and `engine_commit` is decided from the journal, before the facts of the task are read and before a started step is recovered;
a run that still goes on and the owner's Stop come first.

A task that comes to wait writes one journal entry `repair` with its step, cause and key. For a step that raised, the key is the type
of the error and the function of the engine that met it (frames of the adapters passed over); for any other failure it is the step and
the cause. A try that fails again writes no new entry. The tasks that wait for one key are one problem of `<state>/problems.json`
(kind `engine`, key `repair:<key>`) that names them. `repairs.show` says where it is shown and after how long, in seconds from the
first task that waits: shipped `{ queue = 0, inbox = 600, telegram = 3600 }`; a place left out is not used, `{}`: nowhere. A task
that joins the cause changes the row and sends no new message, and `seen` puts the row of the inbox away until it is a new problem.
It closes when the step of each task has a result, or its round ended.

For a step that raised, the engine also enters one finding for the cause (`engine finding add`'s workflow) in the repository
`repairs.repository` names (shipped: the engine's own; `""`: none). Its location is the innermost line of the engine outside the
files `repairs.helpers` lists (globs; shipped: the git and code host helpers and the wrapper of the cache), and its record holds `repair`, the key. A task that
joins the cause, and a repair that does not cure it, file nothing more; a failure that comes back after every task stopped waiting
is entered again. Nothing is entered for a failure of the workflow that works on findings, or where the repository is not served;
one that is served and enables no such workflow is named in the core's log when it is loaded.

The open tasks of such a finding join the order the queue is read in where that repository takes by order (`queue.take =
"order"`), as `repairs.queue` says: `first`, `last` (shipped) or `none`, only where `queue.order` names them. A task the order
names keeps its place there. The parts of a split task of a repair stand where it stood. `queue.order` itself is not rewritten for them.

A round whose scheme has no interrupt that reads `failures_in_row` or `aborts_in_row` (a round pinned before, a workflow of a
repository without one) asks `<step>: gave up` after `daemon.failures` failures in a row, `daemon.lost_limit` for lost runs.
New rounds of the shipped workflows do not read the two settings; the core's log says so once where a file sets them.

### A repository that wants to be asked

The shipped workflows ask nobody. A repository points the interrupt at an ask of its own, for each workflow it wants this in:

```toml
[workflows.task.interrupts."step fails"]
to = "step failed"

[workflows.task.nodes."wait for repair"]      # nothing leads to it now, and a node nothing reaches stops the load
disabled = true

[workflows.task.nodes."step failed"]
kind = "ask"
options = ["retry", "stop"]
recommended = "retry"

[workflows.task.edges."step failed: stop"]    # the default edge of the ask; `retry` follows no edge
from = "step failed"
to = "stop"
```

The question holds the task until it is answered, also after the hour and after the engine runs another commit. `retry` puts the
task back where it was, so the failed step is tried at once. After the owner's `retry` the failures are counted anew, and three
more ask again. The answering role's `retry` does not end the count, so one more failure asks again. The ask must offer `retry`
for a role to be able to answer it.

To give the question to the answering role first, the repository names that role (`questions.answered_by`) and adds the route:

```toml
[repositories.<r>.questions]
answered_by = "orchestrator"

[workflows.task.edges."step failed: orchestrator"]
from = "step failed"
to = "orchestrator"
when = "role_answers('step failed') && visits('step failed') < 2"
```

The question is written before the role is started, and the owner may answer it first. When the role cannot be started the owner
has it; when the role raises, is refused, is lost, returns `failed` or escalates, or the facts of the task cannot be read, it is the
owner's and the role is not started again for it. A `retry` of the role counts as a visit of the ask, the owner's does not.

Failed reads of the facts lead to the same question. Once a read after it fails too, nothing more is read until the question is
answered.

## `agents.<a>.program` and the adapter run settings

An adapter program (`vataga/agents/protocol.py`) starts any client as a detached run. `agents.<a>.program` (list of words, any layer; shipped for `claude`, `codex` and `hermes`:
`["{python}", "-P", "-m", "vataga.agents.<a>"]`) is its command: `{python}` is the engine's own interpreter (`sys.executable`), and the engine adds `run <home>`, `describe <client-json>`
or `limits <client-json>`. The engine starts every such program with `PYTHONPATH` = the root of the running package, inside the isolation boundary
too; inside it the package and the interpreter's virtual environment are bound read-only besides `isolation.expose`.

| Key | Shipped | Meaning |
|---|---|---|
| `agents.<a>.client.binary` | claude: `claude`, codex: `codex`, hermes: `hermes` | The client's program (machine layer). The `client` table (`binary`, `write_mode`, `read_mode`, any other key the adapter reads) goes to the adapter as `RunSpec.client` and as the argument of `describe` and `limits`, with the provider's words (`provider`, `profile`, `config_dir`) laid over it; it holds no secret. |
| `agents.<a>.client.write_mode`, `.read_mode` | claude: `bypassPermissions`, `acceptEdits`; codex: `danger-full-access`, `workspace-write` | The client's permission mode for a role that writes code (`roles.<r>.writes_code`) and for one that does not (machine layer). For Claude: `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan`; for Codex the sandbox: `read-only`, `workspace-write`, `danger-full-access`. |
| `agents.codex.client.approval_policy` | codex: `untrusted` | Codex's `approvalPolicy` (a string such as `untrusted`, `on-request`, `on-failure`, `never`, or a table such as `{ granular = { ... } }`; machine layer; a table reaches the adapter as JSON text). The shipped `untrusted` makes `app-server` ask before each command, which is what lets the hooks (the command gate) judge it; a policy that never asks lets commands run unjudged. |
| `agents.hermes.client.approval_answer` | hermes: `deny` | What the Hermes adapter answers when Hermes itself asks to approve a command (machine layer): `deny` or `allow`; anything else is refused at load. The hooks (the command gate) judge each command before Hermes asks, so `deny` stops a command the gate did not already refuse. |
| `agents.<a>.models` | codex: `terra = "gpt-6.1-terra"` | The client's name of a model where it differs from the settings' name; the adapter gets the result in `RunSpec.client` as `model` (the model without its provider when the table has no entry). |
| `agents.stop_grace` | `10` | Seconds after the first Stop of an adapter run during which only the adapter (the leader) gets SIGTERM, so it can interrupt its client and write the `stopped` outcome; after it every process of the run gets the signal. `daemon.stop_grace` then governs SIGKILL. |
| `agents.<a>.command`, `.write_args`, `.read_args` | refused | Keys of the removed command-line path. A load that finds one fails naming it: `.command` names `agents.<a>.program`, `.write_args` names `client.write_mode`, `.read_args` names `client.read_mode`. A run that path had started and that is still recorded (its state folder has no `adapter` mark) reads as `failed` with `started by a removed agent path`. |
| `agents.result_retries` | `1` | More turns an adapter run gets when the model ends without a valid result; then the run is `failed` with the errors. |
| `agents.hook_wait` | `20` | Seconds the vataga plugin's gate hooks in a Hermes gateway wait for the adapter's answer about one tool call (the socket timeout of `before_tool`, `after_tool` and `env`); a timeout refuses the call. `engine setup --host hermes` refuses a value at or above `plugins.hook_callback_timeout` of any profile in `agents.hermes.profiles` (read with `hermes -p <profile> config get plugins.hook_callback_timeout`), naming the profile and both values, because Hermes would then give up first. |
| `agents.describe_ttl` | `3600` | Seconds a `describe` answer is kept (`<state>/describe/<adapter>-<sha1 of the client table>[:12].json`). A failure is not kept. |
| `agents.describe_timeout` | `30` | Seconds a `describe` may take before it counts as failed (its reason is the text). |
| `agents.limits_timeout` | `60` | Seconds an adapter's `limits` (the account's limit windows, read through the client's own interface) may take before the reading fails as unreadable. |
| `agents.question_reply` | "Nobody answers questions during a run. Finish with the ask_owner verdict and put the question in it." | What a client's question during a run is answered with. |

A run's temporary files live in `<state>/tmp/<sha256 of the folder's real path>[:16]`, outside the worktree; removing a task's worktree removes it.

`roles.<r>.result_schema` (table, optional) holds the JSON Schema of the `data` of the role's result, one for each verdict
(`result_schema.<verdict>`). The shipped roles have one for every verdict, with
`additionalProperties = false`: a repository that writes a field of its own names it, `[roles.reviewer.result_schema.go]` `properties.risk = { type = "string" }`.
The layers are merged by verdict and by property; inside a property, and `required`, the higher layer replaces. One table for all verdicts (its keys are
words of JSON Schema, such as `required`) replaces the lower layers and is replaced by a higher by-verdict table. `properties.<name> = { enum = "{options}" }`
is filled with the option ids of the open question when the role starts; with no question or no options the property is left out. For a run that answers a
question the engine also requires `option` (an ask of the scheme) or `text` (a role's question) of the answer and `reason` of the escalation.
The prompt of the role shows the schemas. An adapter holds the result to the schema of its verdict; a client that takes a schema (Claude) is given the
union of the fields of the verdicts. A wrong form is put right in the same run (`agents.result_retries`).

## `roles.<r>.effort`: the reasoning effort of a role

`low`, `medium`, `high` or `xhigh`; the words `{effort}` of an agent's command. Every role needs it in some layer: a role
with no `effort` in any layer stops the load, naming `roles.<r>.effort`, and the engine has no default of its own. A layer
that sets only other keys of a role keeps the `effort` of the layers below. The shipped roles have `medium`. The start
entry of a role in the journal records it as `effort`, beside `model`; `vataga engine role-probe` uses it unless `--effort`
is given.

## `roles.<r>.skills`: the working practices of a role

The names of the skills a role is told to load before it starts, of the set `skills.adapter` chooses; `[]` adds no lines to the prompt. Shipped:
`worker` `test-driven-development`, `systematic-debugging`, `verification-before-completion`; `fixer` the same and `receiving-code-review`;
`triage` `systematic-debugging`, `verification-before-completion`; `qa` `verification-before-completion`; `reviewer`, `pr reviewer`,
`orchestrator` and `splitter` `[]`. Why each pair is kept or dropped: [research/superpowers-by-role.md](research/superpowers-by-role.md).

A skill is available when the agent's own client lists it (the `skills` of its `describe`): the listing holds the name, or an entry
`<set>:<name>`. A failed `describe` counts every skill missing and the owner is told its reason. `skills.superpowers.<agent>.install` is the
command shown with the missing skills. `skills.superpowers.<agent>.dirs` is gone and refused at load: the client's listing replaces the folders.

## `tiers`, `model_tiers` and `roles.<r>.tier_min`: a role's lowest model tier

- `tiers`: the tiers, the strongest first. Shipped `["strongest", "standard", "local"]`. Every model of a provider of kind
  `local` is of the last one.
- `model_tiers`: model name to tier, whichever provider or account runs the model. Shipped: `opus` and `sol` `strongest`,
  `sonnet` and `terra` `standard`. Every model a role lists, or a `replace`, `prepend` or `append` rule may add, needs a tier
  (unless its provider is `local`), else the load stops.
- `roles.<r>.tier_min`: one of `tiers`. No model below it is picked, whatever a model rule or the fallback order says.
  Shipped: `local` for `worker` and `fixer`, `standard` for every other role. A role of your own without it has no floor. A
  role that no model of its list or its rules can bring to the floor stops the load.

A role with no model open waits (at its own step or at `stands up` before it), and one notice goes to the inbox. The `waiting` entry of the journal says for what:

- `"waiting_for": "pool"` with `tier_min` and `pools`: the models at or above the floor are closed (limits, budget, an
  endpoint that does not answer, `models.banned`). The core tries again at every pass. A list that model rules left empty
  waits this way too, with no `pools`: a condition that reads live state may clear by itself. So does a role that a
  `replace`, `prepend` or `append` rule not matched now may bring to the floor: the notice names those rules.
- `"waiting_for": "settings"` with `rules`: the list left after those model rules has only models below the floor, and no
  other rule may add one at or above it. A pass
  does not try again; a settings change does. Anything else that steps the task (a change of its facts, the safety pass, a
  restart of the core) evaluates the rules again, under the same floor.

The start entry of a role records the model's tier as `tier`. The workflow facts `tier_min('<node>')` (the floor of the
node's role) and `model_tier('<node>')` (the tier of the latest run started at the node) are `""` when there is none.

## Result checks and `walk`: what the QA role walks

`roles.<r>.check` names the result check of a role: a key of the registry `CHECKS` (`vataga/engine/checks.py`; shipped: `walk`, set on `qa`; `cards`,
set on `splitter`; `question`, set on `worker`, `reviewer` and `fixer`, see "`questions`" below; the other roles have none). The check gives the `{qa}` part of the prompt, reads the report and owns the words `no scenario` (the role is not started)
and `invalid verdict` (the report fails the check); the role's `verdicts` list them. `roles.<r>.tail_lines` (`qa`: 40) is how many last lines of a
check command's output the prompt shows. A name that is no key of `CHECKS` is refused.

`roles.<r>.inputs` lists the input blocks the role is told at its start, after the description of the work, each as `## <name>` and its text: keys of the registry `INPUTS` (`vataga/engine/inputs.py`), in list order; an unknown name stops loading with the key path. Shipped: `[]`, except the `orchestrator` with `["question", "claim", "open_cards", "finding_overlap", "similar_tasks", "epic_labels"]`: `question` is the question the role is run to answer, the asker's text and options (`- <id>: <label>`; of an ask node its name, text and options), and adds nothing for a finding; `claim` says that the asker marked the question with a kind of `questions.claims` ("a claim, not a fact: check it by running the failing command again, and escalate it only with evidence") and adds nothing for any other question; `open_cards` is the open cards of the epic of the task it is about, `#<number> <title> (<status>)`, or `(the task is in no epic)`; the last three are about a finding and add nothing to the prompt of a task: `finding_overlap` says whether the finding's lines are among the lines the origin task's epic branch changes (`git diff -U0`, both numberings), `similar_tasks` lists up to five open tasks of the queue that name the finding's file or share three of its longer words, `epic_labels` names the labels of the origin task's epic. They are facts for the role, no condition reads them. The blocks are read once per role start; when a read fails the role is not started and the step is tried again.

`[walk]` is the table of the check `walk` (shipped values below; every layer may set any key, and `repositories.<r>.walk.<key>` wins for one repository):

- `subject_tags.task` (`"@task-{number}"`), `subject_tags.epic` (`"@epic-{number}"`): the tag of the subject's scenarios; the
  key is the workflow's `works_on`. A workflow that works on neither reads no feature file.
- `live_tag` (`"@live"`): a scenario of a feature file is walked when its tags hold both this and the subject's tag.
- `feature_paths` (`["product/**/*.feature"]`): globs relative to the role's worktree; a path that leaves it is an error.
- `preview_url` (`""`): a template with `{pr}`, `{branch}`, `{head}`. Empty, or a field with no value yet: "no preview".

The `{qa}` part holds the scenarios (every one under `## QA` in the task's or epic's text, and the tagged ones of the
feature files) as Gherkin, the last checks result of the head (for a command check also its command and the last `tail_lines` lines
of its output), the preview address and the shape of the verdict's `data`: the result of every `Then` step with its
evidence, and a finding for each one that is `fail` or `not run`. When there is no scenario, or any source cannot be read or parsed, the role is not
started and its step ends `no scenario`, with the reasons in `data.errors`.

The answer of a listed role is checked against the scenarios it was started with, whatever its verdict but `failed`: a run
that failed keeps that result and its reason. Its step ends
`invalid verdict`, with the reasons in `data.problems`, unless every scenario name appears once, every `Then` step has a
result and non-empty evidence, each `fail` or `not run` one has a finding, and a `pass` has no `fail` or `not run` step.

## `approvals`: which writes wait for the owner's yes

`repositories.<r>.approvals` (also a table of `repository_defaults`; machine layer only, not written from the public listener). One key for each
of `push`, `push target`, `post review`, `reply in threads`, `resolve threads`, quoted where it has a space: `"push target" = "none"`.

- `owner` (shipped): the write waits for the owner's yes, as said in "Gated writes". No role can give it.
- `none`: it does not wait. The ask node of the workflow that approves it passes by itself, and nothing is asked at the write. An ask that approves
  several writes passes only when none of them waits.

A `push` and a `post review` wait only in a workflow that has their ask. `merge_without_owner` and `cards.confirm` are settings of their own.

## `task_filing.parser`: what reads a task

`repositories.<r>.task_filing.parser` (also `repository_defaults.task_filing.parser`, shipped `""`) names the task parser of a repository.
A repository whose tasks carry a plan names `steps`.
Everything that reads a plan asks it: the facts, the step a run is given, `step tests`, the body without its plan and the sizes the hub counts
with. Why a plan cannot be read is said by the parser.

- `steps`: the plan is the section `## Steps` of the task's text. Its fields are `steps` (the items listed, also when one cannot be read),
  `size` (that of the task's one size label, else `""`) and `unread` (why the plan cannot be read, else `""`).
- `""`: no plan and no fields, so a task is worked whole. A run's size is still that of the task's size label.
- any other name: an entry point of the group `vataga.plan.parsers`.

A name that no package or more than one registers, or whose parser cannot be loaded or made, is refused with the settings:
`no parser '<name>'`.

### A parser of a package

A package adds a parser without a change of the engine:

```toml
[project.entry-points."vataga.plan.parsers"]
checklist = "my_package.parser:Checklist"
```

The entry point names a class (or a function) that is called with no arguments and returns a `TaskParser` (`vataga/plan/domain/parser.py`):
`fields` (`{name: type}`), `read(body, labels, size_labels)` returning a `Filed` (the plan or None, one value for each field, the problems) and
`without_plan(body)`. `read` does no I/O and raises no error. A plan's `key` changes when its text does: the passed step tests are recorded
under it.

Install the package on every machine that loads these settings (the hub and each machine of the fleet), into the Python vataga runs on:
a machine without it refuses the settings.

## `task_filing.contract`: what a task has to hold

`repositories.<r>.task_filing.contract.<rule>` (also `repository_defaults.task_filing.contract.<rule>`) is one rule; shipped, there is none.

```toml
[repository_defaults.task_filing.contract."a plan"]
holds = "steps > 0"
says = "the task has no plan"

[repository_defaults.task_filing.contract."a small plan"]
holds = "steps <= 4"
says = "the plan has {steps} steps, and a task has at most 4"
```

- `holds`: a condition a task has to meet, in the language of the schemes' conditions, without its functions.
- `says`: what is missing when `holds` is false; `{name}` stands for the value of `name`.
- `disabled = true`: the rule of a lower layer is not asked. A repository asks the rules of `repository_defaults` and then its own; a key it
  sets for a rule of the defaults wins.

Both read the fields of the repository's parser (`task_filing.parser`) and `labels` (the task's labels, a `list<string>`). The settings are
refused when the repository names no parser, when `holds` or `says` reads any other name, when a rule lacks one of the two, or when `holds` is
no condition or `says` no template.

The shipped workflows `task` and `task local` begin with the wait `filing contract` (`until = "filing_kept"`, interruptible,
`notice = true`): a task that breaks a rule is not started, takes no slot, branch or status, and starts by itself once it is mended.
The facts are `filing_kept` and `filing_problems` (the `says` of each broken rule, in the order of the settings). `notice = false`
on that node tells it in the queue alone.

The reasons can also be written on the task, for whoever filed it. The action `comment` writes one comment on the task of the reference:
`args.text`, then a line for each string of the fact `args.why_from` names (a fact that is a list of strings; any other name is refused with
the settings). Either of the two may be left out; with no reason and no `text` nothing is written and the step passes. It is a write like any other: it goes through the forbidden-words guard, and a recovered step
does not make it twice. To write the reasons of a broken contract on the task and not into the inbox:

```toml
[workflows.task]
start = "filing"
[workflows.task.nodes.filing]
kind = "xor"
next = "filing contract"
[workflows.task.edges."filing: broken"]
from = "filing"
to = "tell the author"
when = "!filing_kept"
[workflows.task.nodes."tell the author"]
kind = "action"
do = "comment"
args = { text = "This task is not started yet:", why_from = "filing_problems" }
passes = ["ok"]
next = "filing contract"
[workflows.task.nodes."filing contract"]
notice = false
```

Or the owner can be asked. An `ask` node with `why_from` (a fact of a text or a list of texts; any other name is refused with the settings)
shows each reason on a line of its own under its `text`. To ask the owner whether a task with a broken contract is started anyway or stopped:

```toml
[repository_defaults.questions.authorities]
"a broken contract" = "approval"
[workflows.task.nodes."filing contract"]
disabled = true
[workflows.task]
start = "filing"
[workflows.task.nodes.filing]
kind = "xor"
next = "taking"
[workflows.task.edges."filing: broken"]
from = "filing"
to = "a broken contract"
when = "!filing_kept"
[workflows.task.nodes."a broken contract"]
kind = "ask"
text = "The task breaks the filing contract."
why_from = "filing_problems"
options = ["start anyway", "stop"]
[workflows.task.edges."a broken contract: start anyway"]
from = "a broken contract"
to = "taking"
when = "result == 'start anyway'"
order = 1
[workflows.task.edges."a broken contract: stop"]
from = "a broken contract"
to = "stopped"
when = "result == 'stop'"
order = 2
```

## `cards`: how the cards a role proposes are filed

`repositories.<r>.cards` (also a table of `repository_defaults`):

- `confirm` (shipped `owner`): `owner` means the owner confirms the cards a role proposes before they are filed; `none` means they are filed
  without asking. Any other value stops the load, naming the key. A scheme reads it as `setting('cards.confirm')`.
- `size_labels` (table `{key: label}`, shipped `{s = "size/s", m = "size/m", l = "size/l"}`; any layer replaces the whole table): the splitter
  gives each card of a `remainder` an optional `size`, a key of this table (the check `cards` checks sizes only for the verdict `split`). The actions `split task`
  and `add tasks` turn a `size` into a label; `add tasks`, which files the cards of the shipped workflow `remainder`, adds it to its own `args.labels`, and a
  `size` other than `s`, `m` or `l`, whatever the table holds, is a problem of the card (nothing is filed), and a size the table does not name gives no
  label. When the repository lacks the size label, `add tasks` makes the card without it, keeps its `args.labels` and notes the label. Where `split task`
  runs (a repository's own workflow) the repository's labels are read once per split and no label is ever created: when
  one is absent the parts that wanted it are made without labels, their titles are in `unlabelled` of the step's result, and one notice says
  `size labels missing in <repo>: <names>`. A part without `size` is made without a label.

### The role `splitter`

No shipped workflow cuts a task: a task is cut by whoever files it, and the worker's verdicts are `done` and `ask_owner`. A worker that
answers `split` anyway gives a result that is none of the role's verdicts; it is no question, so it goes on by the written edge of the worker to the owner, and no task is filed. The role `splitter` (shipped `roles.splitter`: instruction `roles/splitter.md`, verdicts `remainder`, `refuse` and the
check's `invalid result`, `rounds = 3`, `inputs = ["open_cards"]`, `check = "cards"`) only turns a remainder into cards, in the workflow `remainder`
(enabled by default): see below. The action `split task` stays in the engine for a repository's own workflow, which must then add `split` to the
role's `verdicts`.

## The workflow `remainder`: leftover work becomes a card

A role's answer may carry `remainder` in its `data`: a text for work left over outside the task (the orchestrator's rule: "that is a different piece of
work"). The answer reaches the asker at once whatever happens to the remainder; the engine enters the text once (`vataga/engine/remainders.py`), as the
journal `remainder-<marker>` (the marker is the sha256 of the task and the text, spacing ignored: a retry enters none), with the epic of the task read when
it is entered. With no enabled workflow that `works_on = "remainder"` the task's journal holds one note, `a remainder of <role> was not entered: <reason>`,
and nothing else changes. `[workflows.remainder]` is shipped and enabled already: it is in `repository_defaults.enabled_workflows`, so a repository runs it without listing it.

- `splitter` reads the remainder (and `open_cards`, which also lists the remainders still waiting in the same epic) and answers `remainder` with the cards in
  `data.tasks` (no `needs`), or `refuse` with a `reason`.
- With `cards.confirm = "owner"` the owner sees the cards (`owner yes on cards`; `no` ends the remainder `refused`); with `none` they are made at once.
- `add tasks` (`parent = "epic"`, `blocked_by = "source"`) makes each card in the epic of the source task, blocked by it; a source with no epic, or a closed one,
  gives a standalone card. `roles.splitter.verdicts` and `passes` hold `remainder`.

### The former role `architect`

The role `splitter` was named `architect`. A `roles.architect` table in any layer stops the load with the message `roles.architect moved to
roles.splitter`. The core migrates the open journals before it steps their tasks (`vataga/engine/migrations.py`): a round pinned
with the old name gets, appended, the mapping entry `{"role_renamed": {"architect": "splitter"}, "source": "engine"}` and a new pin of its
own scheme with the role renamed (node ids, such as `architect` and `architect: round limit`, stay). Journal 0 marks each migration done, once every
journal is migrated. A journal that is busy or cannot be read is logged with its reference and does not stop the others: its task is not
stepped and the journal is tried again at the next pass of the core. A failure that belongs to no one journal (journal 0 cannot be read)
holds every task of the repository.

The Claude adapter names the session after its role (`--name`). A role on a provider whose adapter is `claude`, `codex` or `hermes` runs through `agents.<a>.program` (`codex` over `codex app-server`, `hermes` over the Hermes gateway, both with the command gate): its model ends with one JSON object, which the adapter validates, and `command`, `hooks_args`, `write_args` and `read_args` are refused (`agents.<a>.chat`, which opens a session for the owner, stays; `agents.hermes.profiles` names the profile of each provider, the provider's own name by default, and the adapter gets it as `client.profile`).

A model of a Hermes provider is closed, with the reason, and the role takes its next model, when: its run must be isolated (`isolation.required`), because the gateway runs tools outside the isolation boundary (`hermes runs tools outside the isolation boundary`); the repository has hook entries or the role writes code and the vataga plugin is not enabled in the profile at the protocol number the adapter speaks (`the vataga plugin is not enabled in Hermes profile <p>: run vataga engine setup --host hermes`); or, in the same case, `agents.hook_wait` is at or above the profile's `plugins.hook_callback_timeout` (`describe` reports it as `hook_timeout`; a profile that disables the timeout never closes the model). A read-only role of a repository with no hooks runs without the plugin.

## `findings`: how the findings of a repository are found and decided

`repositories.<r>.findings` (also a table of `repository_defaults`):

- `sources` (shipped `["command"]`): where findings come from, keys of the registry `SOURCES` that yield `finding`. An unknown
  source, or one that yields something else (`mentions` yields `mention`), stops the load; the error names the path, the key and
  the repository.
- `label` (shipped `finding`): the source `tracker label` takes every open issue of the repository's tracker that carries this label and holds a
  finding: body lines `Location: file:line`, `Seen: ...`, `Why it looks wrong: ...` (the title stands for a missing `Location`). It is entered once, by the
  marker of its record, with the issue's number in its journal entry; an issue that holds no finding is passed over, a closed one is never listed. The workflow
  that takes them has `starts_from = "tracker label"`. The tracker needs `open_labelled(label)`, `comment(number, text)` and `close(number, reason)`
  (GitHub and Forgejo have them; a `process:<name>` adapter or a tracker plugin without `open_labelled` makes the source an error).
- `file` (shipped empty): the Markdown list the source `file` reads, relative to the repository's `path` when not absolute. Each
  item (`- file:line | what was seen | why it looks wrong`) is entered once, by the marker of its record; a re-read enters nothing
  again. Text that is no item, and items that are no finding, are passed over. The workflow that takes them has `starts_from = "file"`.
- `places` (shipped: the regexes of `*.js`, `*.jsx`, `*.ts` and `*.tsx`): `{glob: regex}`. In a file whose path (from the repository's root; `*` matches `/` too, as
  `fnmatch`) matches the glob, the place of a finding is the nearest line at or above it that the regex matches, named by the regex's first group that matched; with
  no entry for the file, or no line matched, the place is the line itself. Python and Markdown files have places of their own and ignore it. A regex that does not
  compile or has no group stops the load, naming the key. A layer that sets it replaces the shipped table.
- `role` (shipped `orchestrator`): informational: the role the first node of `[workflows.finding]` names.
- `outcomes.allowed` (shipped `["standalone", "standalone after epic", "attach to epic", "comment on task", "ask owner"]`): the outcomes a confirmed
  finding may end in. The orchestrator names one; `[workflows.finding]` refuses any other (`outcome refused`: nothing is made, the owner is asked).
- `outcomes.needs_owner` (shipped `["attach to epic"]`): the allowed outcomes that wait for the owner's yes (`owner yes on outcome`; `no` ends the
  finding). One that is not in `allowed` stops the load.
- `not_looked_into` (shipped `"notice"`): what the engine does with a finding nothing looks into: the repository runs no
  workflow for findings, or the item of a role's `noticed` is refused (no `location`, a location that is not `file:line`, an empty `seen` or `why`, or an
  item that is no `{location, seen, why}`). The journal of the task notes it (`a finding of <role> was not entered: <why not>`) and journal 0 of the
  repository records it. With `"notice"` the repository has one open notice, **`findings not looked into`**: its output says how many findings were not
  looked into since it opened and lists each in one line, `- <location> | <seen> | <why> — <why not> (<role> of <reference>)`, the same finding (location,
  seen and why) once. The owner answers `seen`, which closes it; the next finding opens a new one that counts from one. The owner's phone is told once per
  notice, when it opens; a finding added to an open notice changes its output and sends nothing. A finding listed there is not entered later when the
  workflow is enabled: nothing reads the records back. With `"journal"` journal 0 keeps the records and there is no notice.
- `notice_lines` (shipped `30`): the findings the notice lists; the rest is `… and <n> more`.
- `tests` (shipped `tests/bugs/`): the folder a new test of a bug is written in; the action `prove tests` runs it there on the target and it has to fail.
  The load of the settings warns of a repository that runs such a workflow and names no `rerun`: nothing can run the test there.
  That the test passes is seen by the `check` command alone, so the load also warns of a repository that runs the workflow `finding` and
  whose `check` does not name this folder.
- `queue_at_once` is gone: a repository that sets it is refused at load, naming `cards.confirm` (the one setting for every "ask before filing cards" case).

The shipped workflow `finding` (enabled by default; a repository that lists its own `enabled_workflows` without
`finding` does not run it; one workflow takes the findings of one source, so a copy with
`starts_from = "file"` or `"tracker label"` takes those) runs a finding through the role `orchestrator`, which answers `investigate` (with `outcome`
and `reason`), `drop` (with `reason`: a duplicate of an open task or a known limit, or no defect) or `escalate`. `investigate` runs the role `triage`:
`confirmed` goes to the action `prove tests` (the `test` of each task has to fail on the target: `unproven` runs `triage` again within its rounds, told why, and `not run` asks the owner); `add tasks` files the proven tasks as the outcome says, their text ending with the section `## Test`, and the finding is closed with a link; `disproved` closes it with its reason,
`escalate` asks the owner. With `cards.confirm = "owner"` the tasks to be filed wait for the owner's yes first (`owner yes on tasks`: one line `- <title>` per task; `no` ends the finding); with `none` they are filed at once, the finding ends, and the owner gets the notice `filed`: a row of the inbox, one for each finding, that closes when it was sent to the phone (in the digest, or by itself) or by `seen`. A place the owner chose (`owner decides place`) is not asked twice and gets no notice; the steps that count as asked are `args.unless_asked` of the `close finding` node. `telegram.digest` (default `["filed"]`) lists the notices that go into the digest, by the name of the notice (what its text starts with); `[]` sends each by itself. `telegram.digest_at` (default `["09:00"]`) lists the local times the digest is sent; `"Mon 09:00"` is one weekday; with nothing to tell nothing is sent; a question is always sent at once. A digest, or a notice `filed` sent by itself, that the phone refused is tried again no sooner than `daemon.poll_interval` later. The outcomes are carried out as data, by the args of `add tasks` (`field = "tasks"`, `placed_by` = the orchestrator, whose
`outcome` and `reason` end the text of each new task):

| outcome | made by |
| --- | --- |
| `standalone` | `parent = "none"` |
| `standalone after epic` | `parent = "none"`, `blocked_by = "epic"` |
| `attach to epic` | `parent = "epic"` |
| `comment on task` | the action `comment on task`: the open task `data.task` of the orchestrator gets the finding and triage's cause, reproduction and the test of each of its tasks; no task is made |
| `ask owner` | an owner item (`owner decides place`: `file standalone` or `stop`) |

The epic of a finding is the epic of the task it was seen in (`origin`); a finding entered by the command, the file or a label has no origin, and `attach to
epic` or `standalone after epic` for it is an owner item. A closed finding that came as a tracker issue gets a comment with the reason and the tasks and is closed
(`close finding`); for any other source the journal holds them. A refactoring epic (by its labels) takes no behaviour fix: the instruction of the orchestrator says so.

A role's `noticed` item that restates a test that failed in the checks of the role's own reference is not entered: the engine has that failure already, as the task's, or as the finding of a flaky test or a base
failure (`checks`, below). The failed tests are those of every `checks` result of the reference's journal, every round (the task's, flaky and base ones), and the
ids `checks.failures_from` finds in the whole output of each command run the step `checks` started. An item restates a test when its **place** is the test's place, or
when its `seen` or `why` names the test's id or its name (the last part of the place's name) as a whole word. The place of `file:line` is read from the file as the
role saw it (the commit the run ended on, else the commit of the reference's worktree, else the target): in a Python file the innermost `def`, `async def` or `class`
that holds the line, named by its qualified name (`file::Outer.inner`); in a Markdown file the paragraph that holds the line (the block between blank lines, a heading
line a block of its own), named by the nearest heading above it and its first line (`file::## Decision / 1. **A failed test`); in another file what `places` says; else
the line itself (`file:line`). A name that occurs again in a file is numbered from its second occurrence on (`name#2`). The place of a test id is `checks.test_place_from` over it.
The journal of the reference notes `a finding of <role> was not entered: it restates the failed test <id> of the checks of this task`. A reference with no `checks` step
(a finding, `pr review`, `mention`), checks that come from the code host, the command `vataga engine finding add` and the findings the engine enters for a test are checked against no task's tests. The roles `worker`, `reviewer`, `fixer` and `qa` are told that a test that failed in the checks is not `noticed`.

A finding is entered once per place. One at a place that another finding of the repository covers is not entered: no journal is made, no role runs, and the covering
journal gets a `covered` line (once per finding and day). A finding covers its place while it is open (no `ended` after its last restart) and when it ended with an open
task filed or named. A finding the owner stopped (`Known.stopped`) covers its place too, until the digest of its place on the target
differs from the digest it recorded (its code changed on the target); one with no recorded digest does not cover by a stop. The stop-cover does not apply to a
finding the engine entered for a test (`for_engine_test`). The entry that holds a finding's record keeps its place's key (`place`) and the digest of the place's text on the target when it was entered
(`digest`: 12 hex digits, or none when the target does not hold the place); a finding the engine entered for a test also has `engine_test`, and the place
of its test, not of its location `<file>:1`. A journal entered before places were recorded gets them the first time it is read as a cover, in one entry
`{"place", "digest", "backfilled": true}`: its place from its location (the place of the test for a finding of a test), its digest from the target of the day. A finding
the owner adds himself (`vataga engine finding add`) is entered whatever covers its place.

## `checks` and `rerun`: a test that fails on the base is not the task's

With `repositories.<r>.rerun` set, a failed check command (`checks_from` `command` or `both`) is looked at test by test; without it nothing changes. Set `rerun` only for a `check` that is one
test command: a check with more steps fails in ways no test id names.

- `rerun` (a machine setting, as `check`): the command that runs the failed tests again; `{tests}` is their ids, each quoted for the shell. It runs as
  the check does (`sh -c`, the same isolation), so repeat the environment assignments of `check` in its text. Its output reports one outcome per test.
- `checks.failures_from` (regex, one group): the id of a failed test, matched per line of the whole output of the check. `checks.failed_count_from`
  (list of regexes, one group each): every match is summed to the count of failed tests. When no id is found, fewer ids than the count, or more
  than `checks.rerun_max`, the check is `failed` as before.
- `checks.test_place_from` (regex, groups `file` and `name`; shipped for pytest, `tests/a.py::C::test_x[1]` is the place `tests/a.py::C.test_x`): the place of a
  test id, as the place of a finding is compared with it (see `findings`). `::` in `name` is read as `.`; a value that does not compile or lacks a group stops the load.
- `checks.outcome_from` (regex, groups outcome and id): the outcome one test reports in a rerun's output; a skipped test is reported with no id, so it stays the task's.
- `checks.rerun_max` (shipped 20; 0 turns it off) and `checks.rerun_timeout` (seconds, shipped 900, for each rerun and the setup of the base).

The failed tests are run again on the head and on the base (the last commit of the task's base branch that the head holds, set up with the
repository's `setup` in a worktree of its own). A test is **flaky** when it passes on the head and is in no file the task changed, a **base failure**
when it fails on the head and on the base, and otherwise the task's. Only the task's tests send the task back to the worker; with none the checks
pass and `{check_notes}` of `pr_body` names the others. On the target a flaky test or a base failure is entered once as a finding; a stacked
task whose blocker's branch fails the test waits (`checks: base moved` ends the wait when the base or the head moves).

## `steps.tries`: a task worked step by step

A task whose body has a section `## Steps` is worked one step per run of the worker.
After each run the step `step tests` runs the step's `Green:` ids with `repositories.<r>.rerun`, under `checks.outcome_from` and
`checks.rerun_timeout`; without `rerun` the step is done by its commit. An id without brackets stands for every reported test of that name
(a parametrized test, a scenario outline): it passed when at least one was reported and all of them passed.

- `steps.tries` (repository, shipped 2): the runs a step is given before a failed check of its tests spends a round of the worker. A step run within
  them spends none.

## `rules`: a task does not change the rules

`repositories.<r>.rules` (also a table of `repository_defaults`) says which files are the repository's rules: the examples of its
designs (`.feature` files), their glossary, the ADRs. They change only through a design pull request the owner merges.

- `paths` (shipped `[]`): the folders (an entry ending in `/`), files and globs of the rules (a glob is matched with `fnmatchcase`,
  as the fact `touched` does: `*` crosses `/`). `[]` means the repository has no rules: nothing of them is checked and the roles are
  told nothing of them (the given test of a task, below, is still held). A path that is listed is guarded also while it does not exist: a task does not create the rules either.
- `task_tag` (shipped `"@task-{number}"`): the tag that names a task's examples; `{number}` is the task's number (the engine's
  reference, never the branch name).
- `target_tag` (shipped `"@target"`): the tag that keeps an example that is not built yet out of the run.
- `question_kind` (shipped `"product"`): the kind a role marks a question about a wrong rule with. For a repository with
  `paths` set and `questions.answered_by` other than `owner`, the load stops when it is not in `questions.always_owner`
  (the question would not reach the owner).
- `wait_notice_after` (shipped `600`, at least 60): the seconds a role or the action `rules` waits for the tracker before the
  inbox shows one notice, `<reference> waits for the tracker`, with the only option `seen`. `seen` dismisses it: the task keeps
  waiting and is tried again, and no other notice opens for that wait. A wait that ends closes its notice.

A task whose text gives a test (the section `## Test`) is held to it, with or without `paths`: the first step of a round journals the
path and the text, and `rules` lets a head add that file, also among the rules, as it was given. A head without the file or with another
text is the problem `<path>: it is not the test the task gives`, and a section that cannot be read is a problem too. The prompts of the
worker and the reviewer name the file. Once merged it is a rule like any other when it is among `paths`.

The action `rules` is a node of `task` and `task local` right after the `reviewer`, and of `epic` and `epic local` right after
their `merge gate`, with `args = { merge = "merge" }` or `"merge locally"`. For each head it fetches the head and the branch its
merge goes into (`merge`: the base; `merge locally`: the wanted branch or the target) and compares them with
`git diff <branch>...<head>` (renames off: a moved file is its old path removed and its new path added). In the files of the rules a
head may only take `target_tag` out of the tags of an example that carries a tag of its task or of the task it is a part of
(`parent_of` of the tracker, walked up). Every other change is a problem: a new or removed example, a changed step, title, description
or table row, a changed `Background` or description of a `Feature` or `Rule`, a tag added or taken out, `target_tag` added, `target_tag`
taken out of an example of another task, a `.feature` that does not parse or holds two examples with one key, and any change of a
file of the rules that is no `.feature` (compared whole). Each problem names its path and line.

A head must also leave none of its own examples off. Every `.feature` under `paths` at the head is read, also one the head did not
change, and each example that carries both a tag of an own number and `target_tag` is the problem
`<path>:<line>: this example of the task is still off`. A task's own number is its own. The examples of a split task are asked of its
last open part: the part whose every other sibling (`epic_members` of the parent in the tracker) is closed or has its work merged (its
journal holds the merge and no new round began after it), so on up the parents. For an epic the own numbers are those of `epic_tasks`.

The action `merge` or `merge locally` of a task whose workflow passed this check asks the same again under the lock of the merge, since
another part may have been merged meanwhile. A problem makes its result `still off`, which leads back to `rules`; nothing is merged.
After a merge it journals `{work_merged: <head>}` before the lock is released, for the next part to read.

- `ok`: the node passes. `changed` in `task` and `task local`: the task goes back to its worker with the problems (the edge
  `rules: changed`, counted as a round of the worker); in `epic` and `epic local` the owner is asked (`rules: changed`, options
  `retry` and `stop`; an approval, never sent to a role). A tracker that cannot read a parent, the parts of a parent or the tasks of an
  epic holds the step, and the merge (`Pending`).
- For an epic the tags it may turn on are its own (when its id is a number), those of every member of `epic_tasks`, and their parents.
- The scheme check warns, for a repository with `paths` set, of every workflow in which a `merge` or `merge locally` node is
  reachable without passing a `rules` node that has `per = ["head"]` and the same merge in `args.merge`.

## `questions`: who answers the questions of a task

`repositories.<r>.questions` (also a table of `repository_defaults`) says who answers a question raised inside the work of a
delivery workflow (`task`, `task local`, `pr comments`, `remainder`, `epic`, `epic local`, `epic close`): a role's `ask_owner` or
`escalate`, or a decision ask such as a round limit.

- `answered_by` (shipped `owner`): `owner` keeps every question the owner's (the inbox and the notifications show it).
  The name of a role of `roles.*` (say `orchestrator`; any other name stops the load) sends role questions and decision asks to the
  role first (shipped `roles.orchestrator`, instruction `roles/orchestrator.md`; the node `orchestrator` runs the role the setting
  names, which needs the verdicts `answer` and `escalate`). Nothing changes until it is switched.
- `always_owner` (shipped `["money", "keys", "product"]`): the kinds a role marks on its question (`data.kind`)
  that go to the owner whatever `answered_by` says. For a decision ask the kind is that of the latest result on the path, the one that led to it (at a round limit,
  the one that used the last round).
- `claims` (shipped `["infrastructure"]`): the kinds a role marks on its question (`data.kind`) that are a claim of fact, not a decision. Such a question goes
  to the answering role (it is not the owner's), which is told the kind as the asker's claim (the input `claim`), checks it by running the failing command
  again in the task's worktree, and escalates it only with `evidence`: `{"command", "exit", "tail"}`, which the owner is shown beside the question. An
  escalation of a claim without `evidence` is refused (`invalid answer`) and the role is run again. No kind (`""`) is never a claim; a kind that is in
  neither list is answered as any other question.
- `continue_ids` (shipped `["continue", "resume", "proceed", "retry", "reassign"]`): the option ids that mean going on with the
  task. An id is one of them, or one of them followed by `-` and more (`continue-worker`).
- `history_answer_max` (shipped `1000`, at least `100`): the characters of one answer of the owner a role's history shows. A longer answer is
  cut there and names the index of its entry in the task's journal.
- `no_progress_roles` (shipped `["worker"]`): the roles (a name that is not a role of `roles.*` stops the load) whose question is no
  progress when the run made no commit, the question has no `kind`, and it offers fewer than two options or one that goes on
  (`continue_ids`). That is a result of its own, `no progress`, tested before the shape of the question: the role is run again
  (the edge `worker: no progress`), nobody is asked, and the run counts toward its rounds; at the round limit the ask goes where
  every ask goes. The prompt of the next run says which facts held.
- A `done` of a role that writes code counts only when everything is in a commit; there is no setting to turn it off. When the run leaves files
  in no commit (changed, deleted, staged or new ones; ignored files and `.vataga/` do not count) or an open merge, its result is `not committed`
  (the edge `worker: not committed`, `fixer: not committed` in `pr comments`): the role is run again once, told the files and what it said, and the run
  spends no round and is no try of a planned step. After that the engine commits what is tracked or staged with `repository_defaults.kept_message`
  (`{step}`, `{handle}`; shipped `"wip: kept work of {step} ({handle})"`) and puts the other new files into the local ref `refs/vataga/left/<handle>`,
  which is never pushed, and out of the worktree; the review and the next run are told the commit, the files and the ref. A run for a conflict, and a
  workflow with no such edge, take the work at once. When the engine cannot commit (a hook refuses, a conflict marker is left, the worktree is on another
  branch), the run is `failed` and the files stay. In `pr comments` and the epics the interrupt `redo` merges a moved target only after a run that handed its work over; `task` and `task local` take the target in once, after the review (`docs/engine-trackers.md`, "The target is taken in once").
- `authorities` (shipped `"owner yes on cards" = "approval"` and `"rules: changed" = "approval"`): a table `<ask node> = "approval" | "decision"`, read by the ask's
  name in every workflow. An `approval` is the owner's alone; a `decision` goes to `answered_by`. An ask that an action's
  `requires` or `approved_by` names is an approval without a line here, and saying `decision` for it stops the load. Every other ask
  is a decision. `engine settings show <repository>` lists each ask with its authority and who is asked first.

The routes are edges that read the settings through the facts `role_answers(node)` and `came_from(node, previous)`; the node
`orchestrator` is a role node. In a workflow that has such an edge, every decision ask needs one of its own
(`from = "<ask>"`, `to = "orchestrator"`, `when = "role_answers('<ask>') && visits('<ask>') < 2"`), and an ask of your own added to a shipped workflow
needs it too; without it the load stops. The exception is an ask a failing step leads to (see "A repository that wants to be asked"):
it needs no route.

Every route reads `visits`, which bounds how often the role is asked; past the bound the owner is asked. The load stops on a route
that reads none. The shipped routes of an ask hold while `visits('<ask>') < 2`, those of a role's question while
`visits('orchestrator') < 12`.

A role's question is a verdict of `roles.<r>.asks` (shipped: `ask_owner` of `worker` and `fixer`, `escalate` of `reviewer`). The check
`question` holds its `data` to one rule, with the limits of `inbox.*`: a text `question`, one to `options_max` options with different ids that
match `option_id` and are none of `inbox.actions`, at most one of them recommended. A question that breaks it ends the step
`invalid question`, with what is wrong in `data.problems`, and the role is run again with the problems in its prompt, up to its `rounds`.
Only a question reaches the answering role: the load stops on an edge into its node that is not a route (other than the node's own edges back
to itself), and on a route from a role node whose condition can hold for a result that is not in the role's `asks`.

- To a role's question, the role's `answer` goes back to the step that asked, which reads the answer's `data` ("Recorded since you
  last handed over").
- To an ask, the role's `answer` must name one of the ask's options in `data.option`: it is recorded as the ask's result, with the
  role's name as its `source`, and the run goes on by that option's edge.
- The answering role is given the open question with the ids of its options, and its result is checked by `check = "answer"` (shipped on
  `orchestrator`; a repository whose `questions.answered_by` names another role sets it there, with `answers` and `escalates`). The verdicts
  of `roles.<r>.answers` answer: an option that is named must be one offered, and the answer carries a `data.text` (an answer to an ask
  names one of its options). The verdicts of `roles.<r>.escalates` pass the question to the owner and carry a `data.reason`. A result that
  breaks this ends the step `invalid answer`, with what is wrong in `data.problems`, and the role is run again on the same question, up to
  its `rounds`. A run that answers no question (the orchestrator of a finding) is not checked.
- `escalate` (its analysis in `data.reason`), a failed run, an `invalid answer` the role keeps repeating, or a role that cannot start (no open
  model, a missing skill) puts the same question with the same options in the owner's inbox, shown with the reason, the problems or the
  error of the last result of the role. While the role has not answered, the first
  answer counts: the owner's discards the role's run, the role's makes the owner's stale (`already answered`).

`roles.orchestrator.rounds` bounds the runs on one question that gave no answer and no escalation; a valid answer always reaches the
asker, however many the role has given. Its results are journalled with `source` set to the role's name; the
report counts its `answer`s to role questions and asks as `orchestrator_answers`. Approvals (the yes on a merge, a push, a split, a
published review or reply) are never sent to a role.

### The role `qa` in the schemes `task` and `task local`

`[roles.qa]` is shipped (`writes_code = false`, verdicts `pass` and `fail`, `passes = ["pass"]`, `rounds = 3`; its prompt is
`roles/qa.md`). A task that carries the label `qa.label` is walked once the review and the checks passed: in `task` after `open PR` (also
when the pull request exists already), in `task local` after `checks`; the node `qa gate` sends any other task straight to
`yes gate`, which leads to `owner yes on merge` unless the owner's yes stands for the change (the owner's yes counts for the change and its resolutions, `per = ["change", "resolution"]`, not for the head). `qa` and `qa again` count for the head (`per = ["head"]`): a new head is walked again. The walk runs between the
stand nodes (below), and the results of `qa` route after `stands down`.

- `fail` goes back to the `worker` (the findings are in the journal's entry of the step).
- `no scenario` asks (`qa: no scenario`): one more round, accept (the owner's yes follows) or stop.
- `invalid verdict` runs the node `qa again` once; a second one asks (`qa: invalid verdict`).
- The third visit of `qa` asks (`qa: round limit`): one more round, accept or stop. Accepting goes to `yes gate` and `owner yes on merge` with the
  failures kept in the journal.

`qa.label` (shipped `"qa"`; `repository_defaults.qa`, or `repositories.<r>.qa` for one repository; not empty) is that
label. The gates of both schemes read it as `setting('qa.label')`.

### The stand nodes around the walk

The shipped schemes `task`, `task local`, `epic`, `epic local` and `epic close` enter the walk (`qa`, `qa again`) only through a stand
node and leave it only through `stands down`. Each stand node has the arg `role = "qa"`; see "`stands` and `live_check.surfaces`".

- `stands up` stands where the walk was entered (after `qa gate`; in `epic close` after `checkout target` or `checks`), and every way
  back into the walk (`one more round`, `retry qa`) leads to it. It counts for what `qa` counts for (the head; in `epic close` the member
  set, so a target that moved by other work does not run it again). `ok` and `none` (nothing to start) go on to `qa`; `no scenario` asks
  `qa: no scenario`; `failed` asks `stands up: failed` (`retry` takes the failed stands again; `QA without it` runs `stands up again`,
  which keeps the stands that came up and goes on to `qa`; `stop`); `no tool` asks `stands up: no tool` (`retry`, `stop`).
- `stands down` runs when the walk is left: after a pass, a failure, `no scenario`, a second `invalid verdict` or the round limit, before
  the worker, the owner's yes or the question. Its edges read `result('qa')` and `result('qa again')`; the default edge is
  `stands down: done`. It leads the same way when its result is `failed` (the notice of a slot left dirty is the owner's). An edge of your
  own that answers a result of the walk has `from = "stands down"`; overriding only its `to` keeps working. The node has the tag
  `releases`: once reached, it runs before any interrupt or stale `per` fact.
- An interrupt or a moved head can still take the run away between `stands up` and the end of the walk, with the stand held. The next
  `stands up` of the round takes a stand of another head down and brings it up again.
- A run of `qa` that itself failed (`failed`) stays at its node, with the stand held, for the owner's `retry`; a Stop or the end of the
  round frees it.

In a repository with no surface the journal reads `stands up: none`, `qa`, `stands down: ok`.

### The workflow `epic close`

For an epic whose tasks merge one by one into the target (no epic branch). It is not enabled: list `epic close` in the repository's
`enabled_workflows` (instead of `epic` / `epic local`; one epic workflow per repository). It waits at `members gate` until the epic has a task and
none is open (`members_open == 0 && members != ''`). `qa gate` then sends an epic whose text has a `## QA` section (condition
`'QA' in sections`, an edge setting) to `checkout target`, then `qa`; any other epic goes straight to `epic status: done` and `close task`.

- `checkout target` makes a detached worktree at the head of the target and journals it; `qa` walks that head. There is no epic branch,
  so `{branch}` has no value here and a `walk.preview_url` naming it gives `no preview`; `{head}` is the target head. The worktree is removed at the end by `cleanup`.
- `checks` (the repository's `check` command on that checkout) is off. Set `disabled = false` on the node `checks` and the edges
  `checkout target: checks` and `checks: not passed` to turn it on; a check that did not pass is what `qa` is told, not a stop.
- `checkout target`, `checks`, `qa`, `qa again`, `epic status: done` and every ask count for the member set (`per = ["members"]`: each
  member's number and state, read when the node starts). A task added, removed or reopened since sends the run back to `members gate`
  while a task is open, then to `checkout target`, so `qa` walks the new head. A target that moved by other work alone does not.
  An answer is refused when the set changed since the question.
- `fail` asks (`qa: fail`): `create tasks` (node `add tasks`: one queued sub-task per finding; the epic stays open, waits until they are
  closed and is walked again), `close anyway` (closes the epic; the failure stays in the journal for that member set) or `stop` (the
  epic stays open). To skip the question set the edge: `[workflows."epic close".edges."qa: fail"]` `to = "add tasks"`.
- The args of `add tasks`: `from` (the role), `status` (the event, default `queue`), `body_fields` (the fields of a finding that make the body, default
  `["body"]`; the shipped nodes list `scenario` and `step` too), `field` (the key of the verdict's data that holds the list, default `findings`), `parent` (`subject`, default: the task is a sub-task of the epic and holds its gate;
  `none`: it stands alone; `epic`: the epic of the origin task, standalone when it has none or it is closed; a reference with no task needs `epic` or `none`), `blocked_by` (`none`, default; `source`: the origin task blocks each new card; `epic`: the origin task's epic does; no origin aborts), `placed_by` (a role whose `outcome` and `reason` end the text of each new task, default none) and `labels` (names put on each new task, default none; Forgejo takes only labels that exist among the repository's labels, not the organisation's).
- `add tasks` with no finding asks (`add tasks: none`: `retry qa`, `close anyway`, `stop`); a write that failed for some findings
  (`partial`) is a question for the owner, whose retry writes the rest.
- The third failed visit of `qa` asks (`qa: round limit`: one more round, close anyway, stop), as do `no scenario` (`qa: no scenario`)
  and a second `invalid verdict` (`qa: invalid verdict`, after `qa again` ran once).
- Known limit: the tracker has no conditional write, so a task added between the last read and the close is not covered by the walk.

## `repository_defaults.languages`: the language each kind of writing is in

`repository_defaults.languages` (also a table of `repositories.<r>`) says the language each kind of writing the engine does
is in. Each key is `""` or a tag of the shipped list `vataga/shipped/language_names.toml` (`en`, `ru`, `de`, `fr`, `es`,
`it`, `pt`, `uk`, `pl`, `nl`, `tr`, `zh`, `ja`, `ko`); any other value stops the load, naming the key. Read it with
`loaded.repository_value(repository, "languages.<key>")`.

- `code`: the language the code the worker writes is in — its comments and docstrings.
- `commits`: the language of the commit messages.
- `tracker`: the language of the text the engine writes on the tracker — task and issue bodies and comments.
- `pull_requests`: the language of the pull requests the engine writes — title and body.
- `owner`: the language of the messages the engine sends the owner.

`""` drops the clause: a role is told nothing about that kind of writing, and every key `""` gives no line at all. The
shipped value of each key is `en`; a repository overrides one or more keys under `[repositories.<r>.languages]`, and the
others keep the default.

## `live_check`: instructions and environment for the roles that make the live check

`repositories.<r>.live_check` (machine layer; also a table of `repository_defaults`) says what the roles get for the project's
live check:

- `instructions` (shipped `""`): a file, absolute or relative to the settings repository, else to the machine folder. A path
  that resolves outside both is refused. Its text is the `{live_check}` of the prompt of each role in `roles`.
- `env.<NAME>`: only `{file:PATH}`. A literal or `{env:X}` is refused: `400` from `PUT /api/settings` naming the key, a
  settings error naming the key in `engine.toml`. The settings view shows the reference, never the file's text.
- `roles` (shipped `[]`): the roles that get the instructions and the variables. A role not listed (the reviewer
  unless named), the steps `setup` and `checks`, chat and process adapters get neither.

The files named by `env` are read when the role starts: one trailing newline is stripped; a value that still holds a newline,
or a file that cannot be read, fails the step with a reason naming the key, and the role is not started. The values go into the
environment of the agent process only (`Agent.start(..., env)`); the prompt, the journal and `agent.json` never hold them. An
adapter that cannot add variables raises `AgentError("env not supported")` and the step fails. The public listener shows these
keys and does not write them.

The values reach the adapter program in its stdin payload, never on its command line or in a file of the run; the adapter gives
them to its client and replaces every one (raw and JSON-escaped) by `***` in what it writes (`events.jsonl`, `outcome.json`).
The adapter is the leader of the run, under its token, so launch, ownership, Stop and recovery are those of any run, and it
writes `exit` itself. A run is finished when its leader is gone and `exit` exists, or no process of its token is left. A leader
gone without `exit` while processes of the run remain: the run is lost (see "A lost run"). The processes get SIGTERM, then
SIGKILL at the next pass of the step's recover, which may come before `agents.stop_grace`; the loss is recorded and the step runs
again only when none is left.

## `stands` and `live_check.surfaces`: what the live check runs against

All keys here are machine-layer keys and the machine's own: a settings-repository file that holds one is refused.

- `stands.<s>`: `up` and `down` (commands, may be empty), `outputs.<name>` (fixed outputs; `<name>` matches `[a-z][a-z0-9_]*`),
  `slots` (shipped `[stand_defaults] slots = 1`) and `timeout` (seconds one `up` or `down` may take, shipped
  `[stand_defaults] timeout = 900`). No stand is shipped.
- `repositories.<r>.live_check.surfaces.<f>` (also of `repository_defaults`): `stand` (empty or a key of `stands`; checked on the
  merge, the error names `surfaces.<f>.stand` and `stands`), `when` (a condition over live facts only, single quotes, e.g.
  `touched('web/**') || 'web' in scenario_tags`; an unknown name, a wrong number of arguments or a journal fact is refused, naming
  the key and the name; unset: always), `tools` (keys of `tools.TOOLS`, shipped `[]`), `instructions` (`worktree:<relative path>`
  without `..`, or a path in the settings repository or the machine folder, as `live_check.instructions`) and `env.<NAME>` (only
  `{file:PATH}`, as `live_check.env`).
- `roles.<r>.tools` (shipped `[]`): keys of `tools.TOOLS`. `agents.<a>.tools.<t>` (`server`, `check`, `install`) says how an adapter
  gives a tool to a run and checks it. `server` (machine layer; a list) is the argv of the tool's MCP server (shipped for `browser` on `claude`, `codex` and `hermes`: `npx --yes @playwright/mcp@0.0.87 --browser chromium --headless --isolated --output-dir {run_dir}/browser --secrets {secrets_file} --image-responses omit`: a fresh in-memory profile per run, no image answers, the live-check values masked as `<secret>NAME</secret>` in the page snapshots; `server = []` removes it for a client); a role given
  the tool gets the server as `vataga_<t>` for that run only, through the client's own API (Claude `--mcp-config`, Codex
  `config.mcp_servers` of `thread/start` and `thread/resume`), never through a profile or configuration file. The words `{folder}`,
  `{run_dir}` and `{secrets_file}` are replaced as plain text; `{secrets_file}` is replaced by the adapter program, not the engine: it is a path under `/proc` to `NAME=value` lines of the live-check
  values held in the adapter's memory, never written to disk, readable while the adapter runs. `agents.<a>.tools.<t>.args` is refused at load
  naming `.server`. An adapter whose `describe` reports `mcp: false` (Hermes: its gateway accepts `editor_mcp` only on `acp` sessions)
  is refused a run with tools: `tools not supported`; the shipped `check` of `browser` is `{python} -P -m vataga.engine.browser_check` (`{python}` is the engine's interpreter), which starts the cached pinned server with `npx --no-install`, opens `about:blank` in its browser and fails when the browser is missing, never downloading anything, and the shipped `install` (`vataga engine tools install`) is `npx --yes @playwright/mcp@0.0.87 install-browser chrome-for-testing`, which fetches the browser the pinned server uses; only a role that lists `browser` in `roles.<r>.tools` (or a live-check surface that does) is given the server; `tools.check_ttl` (shipped `600`) and `tools.check_timeout` (shipped `60`) bound the readiness check.

`stands up` starts each claimed stand's `up`, one at a time in name order, in the worktree, without a shell; the words `{folder}`,
`{head}`, `{branch}`, `{ref}`, `{stand}`, `{slot}`, `{file:PATH}` and `{env:NAME}` are replaced, the process gets only `RUN_DIR`, and
it runs inside the isolation boundary where the repository's other commands do. A line `name=value` it prints is an output. An
`up` that fails or outlives `timeout` fails the stand: the other stands still come up, the step waits until the failed one is
taken down, then ends `failed`. Secrets are `***` in outputs and tails; they are withheld whole when the values the run was given
can no longer be verified.

`stands down` moves every claim of the round to `stopping` and waits until each is released (result `ok`) or `dirty` (`failed`); for a
role not in `live_check.roles` it does nothing. The `down`s are run by the core's reconcile, every `core.watch_interval` seconds. It also takes down
the claims of a round that is over or whose journal is gone, so a stop, a crash or a restart frees the slot too. For each claim it
first stops whatever of `up` still runs, then starts `down` as recorded when the slot was taken, in the worktree, or in the
repository's main checkout when the worktree is gone. `down` runs inside the isolation boundary where the repository's settings,
its own layer included, require it; while they cannot be read or the boundary may not be used, it waits. A `down` that exits 0
frees the slot and wakes the tasks waiting for the stand. A `down` that fails, outlives `timeout` or cannot be started leaves the
claim `dirty`: the slot stays taken and the reconcile does not touch it again. While it cannot be confirmed that the processes of
`up` or `down` stopped, the slot stays taken as well.

## `chat`: a message to a task's agent is a turn of its adapter

A message the owner sends to a task's role (`POST /api/chat`) resumes the session of that role through the role's adapter program, as a run of its own:
`RunSpec.kind = "chat"`, `resume` = the session, the repository's hooks, a handle the outbox records (the owner's Stop of the task reads it there and interrupts the client) and its own temporary folder. It holds a slot of
`queue.parallel` (and of the repository's `parallel`) while it runs, and no result schema is sent: the reply is the last message the client said. A client that cannot
run the turn (its `describe` fails, it cannot run a hook of the repository, it cannot be isolated where the repository requires it, the Hermes gate is not
installed) fails the message with the reason, as it would close a model for a role. Inside the core (the API, the hub's relay to another machine) the call only
admits the message and answers `202` `queued`; the core sends it while a slot is free and `GET /api/chat` shows `replied` or `failed`. A message that finds every slot busy stays
`queued` until one frees. An update of the core waits, at most `daemon.update_wait` seconds, for a send that is starting (recording
the turn's handle, starting a managed provider's model, which may take up to its `start_timeout`, and starting its agent), not
for the turn itself. The outbox line that marks a message `sending` records the handle of its turn: a core that restarts reads that run's outcome (or waits for the run) and never sends the message again. Such a turn goes on after a restart without asking for a slot (it holds one already), so chat runs can briefly exceed `queue.parallel` right after it.

| Key | Shipped | Meaning |
|---|---|---|
| `chat.permission` | `read` | What the agent may do in a chat turn: `read` or `write` (the adapter's `read_mode` or `write_mode` of its client table). |
| `chat.poll_interval` | `1` | Seconds between the engine's looks at a turn's run while it waits for the reply (0 or more). |

`agents.<a>.chat_send` is gone: a load that finds it fails naming the key, and says to name the adapter in `agents.<a>.program`. `agents.<a>.chat` stays: it is the command that opens the session for the owner at the terminal.

## Stopping a task: what the engine can see

A Stop finds the processes of a run by a token, `VATAGA_RUN=<run_token>`, that every launch puts in its environment and
every descendant inherits (also one that called `setsid`); a process is the run's when its `/proc/<pid>/environ` holds the
token, and is signalled through a pidfd, never by number or group. Limits: a descendant that replaces its whole
environment drops the token, which the engine cannot see without OS isolation; a process of the user whose environment
cannot be read leaves the ownership `unknown` (nothing is signalled, the task shows «can't confirm the process stopped»).

A run started before this version has no token. It is not signalled: the Stop waits for its leader to end, then keeps it
`unknown` until the service cgroup (`/sys/fs/cgroup/<ControlGroup>/cgroup.procs`, the core runs as a systemd user service
with `KillMode=process`) holds only the core and processes carrying a token. Without a readable service cgroup (not under
systemd) such a run stays `unknown` until the owner restarts the machine or stops its processes by hand.

## The runs of a core that is gone

The unit runs with `KillMode=process`, so a restart finds its agents and checks and recovers them. Nothing stops them while no core
runs. `daemon.orphan_grace` does nothing and can be removed.

## `provider_defaults` and the runtime of a `local` provider

A `local` provider's model server is kept by a runtime (`vataga/engine/runtimes/`); `providers.<p>.runtime` names it, else
`provider_defaults.runtime` (shipped `"external"`: somebody else runs the server, the engine only checks `providers.<p>.url`).
Every key below is read as `providers.<p>.<key>`, else `provider_defaults.<key>` (`Settings.provider_value`); the
`provider_defaults.*` keys are the machine's own, so a runner's machine file may set them.

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `provider_defaults.runtime` / `providers.<p>.runtime` | a runtime name | `"external"` | The runtime of the provider; an unknown name is refused at load. |
| `providers.<p>.model_path` | str | – | The model file a managed runtime loads. |
| `providers.<p>.model_id` | str | – | The model name a managed runtime serves. |
| `providers.<p>.window` | int ≥ 1 | – | The context window a managed runtime starts the model with. |
| `provider_defaults.slots` / `providers.<p>.slots` | int ≥ 1 | `1` | Runs that may use the server at once. |
| `provider_defaults.port` / `providers.<p>.port` | int 0..65535 | `0` | The port a managed runtime serves on; 0: a free one. |
| `provider_defaults.idle_unload` / `providers.<p>.idle_unload` | int ≥ 0 | `900` | Seconds without a run, a start or a chat, counted from the later of the unit's `ready_at` and `last_use`, before the core unloads the model (checked once per `daemon.poll_interval`); 0: never. A clean stop of the core unloads a model nothing uses, whatever this says. |
| `provider_defaults.start_timeout` / `providers.<p>.start_timeout` | int ≥ 1 | `300` | Seconds a start may take; also how long a `starting` entry without a pid lives. |
| `provider_defaults.retry_after` / `providers.<p>.retry_after` | int ≥ 1 | `600` | Seconds after a failed start before the next try. |
| `provider_defaults.orphan_after` / `providers.<p>.orphan_after` | int ≥ 1 | `900` | Seconds after which a server whose engine process is gone is stopped. |
| `provider_defaults.check_timeout` / `providers.<p>.check_timeout` | int ≥ 1 | `5` | Seconds a runtime's check may take. |
| `providers.<p>.paused_until` | str | – | The owner's pause: `"always"`, or an ISO 8601 time with an offset. A paused provider is closed for new choices (`paused by the owner[ until <t>]`) and its model is unloaded as soon as no run, start or chat uses it (checked once per `daemon.poll_interval`, whatever `idle_unload` says). A time that has passed is no pause: the provider loads open, and a write of a past time (`PUT /api/settings`, or relayed by the hub) is refused with 400 naming the key. Only a runtime that can pause takes it (`system`). `GET /api/providers` shows the pause and, for a managed provider, its runtime (`state`, `url`, `reason`, `at`). |

Load refuses a `local` provider whose keys do not fit its runtime, naming the key and the runtime: a key the runtime `needs`
that is unset (`external` needs `url`), a key it `refuses` (`external`: `model_path`, `model_id`), and `window`, `slots`,
`port` or `idle_unload` written under `providers.<p>` for a runtime that cannot use it (`external` can use none). Only keys
written under `providers.<p>` count, never the `provider_defaults` fallback.

`hermes` is a known runtime name that load always refuses: `hermes cannot be used: the stock router sets its own window and
retries failed loads until GPU memory runs out` (recorded in `tests/engine/data/hermes_runtime_recorded.txt`). Use `external`
(or a managed runtime) instead.

The runtime's state of a provider is `<state>/runtimes/<p>.json` (`runtimes.read`, `runtimes.update` under
`runtimes.locked`, an exclusive `flock` of `<state>/runtimes/<p>.lock`). A missing file reads as `stopped`; an update first
drops `starting` entries without a pid when older than `start_timeout`, and `starting` and `using` entries with a pid when their process is gone.

A chat turn with a session that ran on a managed provider takes an entry in `starting`, whatever `slots` says, starts the model
(`ensure`) and gives the agent its address and `key_file`. Once the agent runs, the entry becomes one in `using` with the pid of the
run's leader, removed when the turn ends; the end is the provider's `last_use`. While it is held, the model is not unloaded and the chat
counts against `slots`. The message fails, and no agent is started, with `<p> is paused by the owner` for a paused provider, with
`a keyed local model cannot be reached inside the isolation boundary` for a keyed one when the run must be isolated, and with
`model start failed: <reason>` when the model does not start.

A role that chooses a managed provider takes a place in `starting` (under the model-choice lock, refused when the runs and the
places taken reach `slots`), starts the model outside that lock (`ensure`, within `start_timeout`), then starts the agent and gives the
place back. A start that did work leaves a `{"runtime": "start", ...}` entry in the task's journal; a failed one closes the provider
(`start failed: <reason>`) for `retry_after` seconds and the role takes its next model.

### The `system` runtime

`runtime = "system"` runs the model server as a transient user unit (`systemd-run --user --unit=vataga-model-<machine.name or local>-<p>
--property=Type=exec --collect --setenv=PYTHONPATH=… --setenv=PATH=… -- python -m vataga.engine.runtimes.watch <state> <p> -- <server argv>`; the two variables are the daemon's own)
and stops it with `systemctl --user stop`. It needs `providers.<p>.models`, `model_path` and `window`, and refuses `url`. The server
command is split into arguments, never run by a shell; `{port}`, `{model_path}`, `{model_id}` (`model_id`, else the first of `models`),
`{context}` (`window` × `slots`) and `{slots}` are replaced. `--api-key-file <key_file>` is added only when `providers.<p>.key_file`
is set. The server answers at `http://127.0.0.1:<port>`; `ensure` polls `GET <url>/health` every `runtimes.health_interval` until the
deadline. A start that did not answer in time stops the unit it started; a second `ensure` while a start is in progress joins it.

`ensure` records the calling process (pid and start ticks) as `engine` in the state file, on a start and when joining one. The orphan
wrapper (`runtimes/watch.py`) runs the server as its child and looks every `runtimes.watch_interval` seconds at that process; when it
is gone, its pid reused by another process, or `engine` null for `providers.<p>.orphan_after` seconds, it stops the server. The values are passed on the wrapper's argv by `ensure`, so every settings layer counts. The count
uses the monotonic clock and a living engine resets it, so a suspended laptop keeps its model. The server's exit code is the wrapper's.

Before `systemd-run`, under the provider's runtime lock, `ensure` refuses a start (`Failed`, no unit) when another process of a
`runtimes.system.guard.programs` name runs that is not this provider's unit (`another model server runs: pid <n>`), when
`MemAvailable` is below `min_memory` (`<x> GiB available, <p> needs <y> GiB`), or when a GPU's GTT memory is at or above
`gtt_max` (`GPU memory <z>% used`; unreadable telemetry refuses when `gtt_max` is set). By hand: `vataga engine runtime
check|ensure|unload <provider>`.

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `providers.<p>.command` | str | – | The server command of this provider; unset: `runtimes.system.command`. |
| `runtimes.system.command` | str | `llama-server --host 127.0.0.1 --port {port} --model {model_path} --alias {model_id} --ctx-size {context} --parallel {slots}` | The server command (no idle sleep, no model autoload: the engine decides both). |
| `runtimes.watch_interval` | int ≥ 1 | `30` | Seconds between two looks of the core at the servers its runtimes keep, and of the orphan wrapper at the engine that owns its server. |
| `runtimes.health_interval` | number > 0 | `1` | Seconds between two `/health` polls while waiting for a server. |
| `runtimes.system.guard.programs` | list of str | `["llama-server"]` | Process names whose running refuses a start. |
| `runtimes.system.guard.gtt_max` | number 0..1 | unset | GTT share at which a start is refused; unset: not checked. |
| `provider_defaults.min_memory` / `providers.<p>.min_memory` | int ≥ 0 (bytes) | `0` | Available memory a start needs; 0: not checked. |

All are the machine's own keys, so a runner's machine file may set them.

### How the agent reaches the model

A provider is an *endpoint provider* when its runtime is managed, or when it is `external` with `endpoint = true`. A role on its model
reaches it through its adapter's own API, with the provider's address and key: the run's `RunSpec.endpoint` holds `url` (a managed
provider's server URL; an `external` provider's `url`) and `key_file` (`providers.<p>.key_file`, `~` expanded; none when it is unset).
The adapter reads the key from that file at each start, so a changed key is used from the next start on, and masks it in everything it
writes. The key is never on a command line, in `run.json`, the events, the outcome or the journal:

- Hermes: the session is created with `base_url` and `api_key` (a resume gives the key again). Its profile is `agents.hermes.profiles.<p>`
  when set, else Hermes's default profile; no profile is made for a provider and no key is written into a profile.
- Codex: `thread/start` and `thread/resume` carry `modelProvider = "vataga"` and `config.model_providers.vataga` (`base_url`,
  `wire_api`, and `env_key = "VATAGA_MODEL_KEY"` for a keyed provider); the key is in the app-server's environment only.
- Claude cannot reach a model by address: the choice closes such a model with `claude cannot reach a model by address`, and the role takes
  its next model.

A run that must be inside the isolation boundary never sees a key: the choice closes a keyed endpoint model, managed or `external`, with
`a keyed local model cannot be reached inside the isolation boundary`, and the role takes its next model. An endpoint model without
`key_file` is open to it. The content of `key_file` is among the protected credential values the boundary checks launches against.

| Key | Type | Shipped | Meaning |
|---|---|---|---|
| `provider_defaults.endpoint` / `providers.<p>.endpoint` | bool | `false` | `external` runtime: the agent reaches the model at `url` and `key_file` through its adapter's own API. A managed provider always does. |
## `providers.<p>.deny_terms`

Bool, shipped `true` (`provider_defaults.deny_terms`, which is the machine's own). A role run for a repository with
`public = true` by this provider is given the words of the deny list with its task, the reviewer too; `false` leaves them out.
The check of every outside write stays either way. A session is resumed only on a provider that is told the same. While the
list cannot be read, a role that is to be told does not start: the task waits and names the reason.

The answer of a role of a `public` repository, and the messages of its commits, are checked when its run ends, before anything is
recorded, whatever this setting says. A run that holds a word ends as `forbidden word`: the journal names the places, never the
word, and the role is run again and told them (and the words, when its provider is told). Twice it spends no round; then the shipped
workflows ask `<node>: forbidden word` (`retry`, `stop`), of the answering role first where there is one. The answering role's own
question is then the owner's. A workflow with no edge on `result == 'forbidden word'` records the answer as it is, and the check of
the writes is what remains.

## `provider_groups` and `model_rules`: edit a role's models by a condition

Shipped: no groups, no rules, so every choice is as without them. Both are refused at load, naming the path and the key.

- `provider_groups.<name>`: a list of providers; every member is a key of `providers`.
- `model_rules.<name>`: `when` (a condition, default `"true"`), `roles` (role names or `["*"]`, default every role), `action` (required: `replace`, `prepend`, `append` or `remove`), `models` (required: `provider:model` entries) and `order` (default `0`; rules apply in `order`, ties by name).

`when` is the engine's CEL (single-quoted strings) over the `choice` scope and must be bool; a workflow fact such as `checks` is refused. The facts read only recorded readings, never a reader: `role`, `hour`, `weekday` (UTC), `local_hour`, `local_weekday` (the machine's time zone, as `queue.schedule`; `local_weekday` is one of `mon`..`sun`, checked at load), `has_reading(p)`, `used(p, w)`, `used_min(g, w)`, `used_avg(g, w)`, `used_max(g, w)`, `open(p)`, `on_credits(p)`, `credits_allowed(p)`, `started(p, h)` (starts of provider `p` in the last `h` hours), `running(p)` (its running models); Facts of the task the choice is made for: `has_task` (false when the choice is for no task, as the poll of the settings view), `repository` (the task's repository; null without a task, and a literal compared with it must name a `repositories` entry, checked at load), `labels` (the task's tracker labels, `[]` without a task; `'small' in labels`), `size` (`'s'`, `'m'`, `'l'` or `''`: of the step a worker run is given, its `Size:`, else the task's size label by `cards.size_labels`; `''` for other roles and without a task; a literal compared with it is checked at load), `tries(p)` (runs of the `report.models.producers` roles on this task that ran on a model of provider `p`) and `failures(p)` (those of them that a review step judged rejected, by `roles.<r>.rejects`; a reviewer's own `no_go` or crash is no failure). The engine hands the task to a role's choice only when a model rule for the role names one of these facts in `when` or sorts `by` one (`tries`, `failures`). `tries` and `failures` are 0 without a task, and `repository != 'x'` is true without one. `p` is a provider, `g` a group, `w` is `'five_hour'` or `'week'`. `used*` is null when no member has a reading: `<`, `>`, `<=`, `>=` and `== n` are then false, so guard with `has_reading('p') && ...` when that matters.

For a task with a plan, placement (and a move) takes only a machine that offers a model for the worker at the whole task's size at every stage, because answers and excursions are given no step. With no passed step of the plan recorded in the journal, the machine also needs a model at the size of the first step. Once any passed step is recorded, it needs one at the size of every step of the plan, since the hub may hold no branch of the task and cannot tell whether that step is still in it.

```toml
[provider_groups]
team = ["claude-personal", "codex"]

[model_rules.spare-codex]
when = "used_max('team', 'week') > 80"
action = "remove"
models = ["codex:terra"]

[model_rules.night-only-local]
when = "local_hour < 8 || local_hour >= 22 || local_weekday == 'sun'"   # allowed hours of the machine's own zone
action = "prepend"
models = ["local:big"]
```

## `lease`: who holds a task

`lease.ttl` (any layer; at least 10, shipped 120) is the seconds a lease of a task lasts without a renewal; its executor renews
it every third of that while it holds the task. Two executors never hold one task: a grant is one transaction of the core's store.

## `core`: the process that serves the repositories

The core, `vataga engine core` (the unit `vataga-core.service`, written by `vataga engine install`), steps and reads every repository
that is handed over (`engine = "new"`), and serves the API, the bot and the chats. `repositories.<r>.core` does nothing and can be
removed: the core's log says so once per start.

| Key | Shipped | Meaning |
|---|---|---|
| `core.step_timeout` | 1800 | Seconds after which a step in flight is hung (at least 60): its slot is freed, its lease kept and renewed, and one inbox notice `step <node> of <reference> hung for <m> min` tells the owner until the step ends. A thread is never killed. |
| `core.spare_threads` | 4 | Threads of the core's pool beyond `queue.parallel` (at least 1), for the discovery passes and for hung steps. |
| `core.watch_interval` | 1 | Seconds between the core's looks at the settings files, at the `exit` files of the runs of the tasks it holds and at their leaders (at least 1). |
| `core.run_check_interval` | 30 | Seconds between the core's looks at the leaders of the runs of the tasks it holds (at least 5): a run whose leader is gone with no `exit` file has ended, and its task is stepped to record it lost. |
| `core.events_keep` | 10000 | The events the core's store keeps (at least 100); the oldest go first. |

The core's store (`<state>/core/core.db`) holds no truth: a store that is gone is made again from the journals, and a restart of the core
stops no run.

## `writes`: open write operations

A write whose outcome is unknown (a crash or a lost answer during the call) holds the writes that overlap it until a read proves
that it can change nothing any more (`vataga/engine/writes/verify.py`). The core reads for the operations open longer than
`writes.recheck_after` seconds (fleet; at least 60, shipped 600), once per that interval. `vataga engine writes` lists the open
ones; `vataga engine writes recheck [--id ID] [--evidence OBJ]` reads now (`OBJ`: the id of the review, comment, PR or issue the
write made). What no read proves stays open: a read that finds nothing never closes an operation.

An operation open longer than `writes.notice_after` seconds (fleet; at least 60, shipped 900) is told to the owner once, as an
inbox notice ([fleet.md](fleet.md), "Protected writes").

## `repositories.<r>.writer`: the machine that admits a repository's writes

A machine name (fleet; unset as shipped). The hub reads it when it first needs the repository's writer, and keeps the answer; after a
later change the writer moves once the old one has no open write ([fleet.md](fleet.md), "Changing the writer"). Unset: the repository's only allowed machine, else the hub ([fleet.md](fleet.md), "One
writer per repository"). A single machine without `hub.port` and `hub.url` does not read it.

## Check by hand

A second core on a temporary machine folder, free ports and `telegram.via = "none"` (no repositories) answers the
whole screen: `GET /api/settings` and its `?section=` reads, a `PUT` of `queue.parallel`, a new provider of kind `local` whose `url` answers
`GET <url>/models`, `models.banned` and `roles.worker.models`; `vataga --config <folder>/machine.toml engine
providers --role worker` probes that provider and prints its pick without storing the check, while `?section=roles`
runs no probe and shows the `local` one as `not read yet`. On the public listener a session from
`initData` signed with the test bot token in that folder writes `roles.worker.rounds` (200) and is refused
`api.port` (403).

## Fleet

A machine joins a hub by setting `hub.url` in its own `engine.toml`. The URL is HTTPS, or HTTP on `localhost` or `127.0.0.1` with a port. An empty URL keeps the standalone settings layers. `machine.name` is a lowercase name of at most 32 letters, digits or hyphens, starting with a letter or digit; empty uses the local host name. `hub.port = 0` disables the hub listener. `hub.token_file` is relative to the machine folder unless absolute; `~` is expanded. `hub.listen_url` (machine's own file, empty by default) is the URL runners reach this hub at; `vataga hub promote` needs it with `hub.port`.

The runner loads shipped defaults, then the hub's `fleet/<repository>.toml`, then the hub's `fleet.toml`, then its own `engine.toml`. Missing hub files are empty until received. Its own settings repository is ignored. Machine-specific keys belong in its own file; fleet keys belong in the hub files. The loader rejects a misplaced key and identifies its file and key. A standalone machine keeps the existing settings repository layers.

With the fleet on, a role, a model rule or a choice fact may name a provider that another machine of the fleet reported. The hub writes the map of those providers (`{provider: {kind, models, machines}}`) to `fleet-providers.json` beside `machine.toml` and sends it in every poll answer; a runner writes it before the hub's keys. Settings load reads that file (no network); a change of it reloads the settings. A provider no machine reported is refused as before. A model of such a provider is closed on a machine that does not declare it (`provider <p> is not on this machine`).

`hub.poll_wait` and `hub.retry_wait` set runner polling and retry delays in seconds; `hub.request_timeout` limits a runner’s network wait and must exceed the hub’s `hub.poll_wait` plus network latency; `lease.ttl` sets the lease lifetime (`hub.lease_ttl`, its old name, is read as it while it is set). `hub.follow` controls following a hub. `hub.join_code_ttl` sets the join-code lifetime, `hub.update_requires_checks` requires checks for updates, and `hub.result_keep` sets retained results. A runner keeps each command result in `<state>/fleet/results.json` until a poll delivers it, and remembers the last `hub.result_keep` delivered ones: a command delivered again is answered with the stored result and not run. `hub.replica_batch` limits journal bytes per poll (minimum 4096); one longer line is sent alone. `hub.relay_wait` (machine's own file, at least 1) is how many seconds the hub waits for another machine's result of an owner action, and of a writer's `admit`, `settle` and `fence`. Their shipped values are in `defaults.toml`.

Stop, restart and repin of a task leased to another machine go to that machine, and the answer is what it answers. An offline machine gives 409 and nothing is sent. With no result within `hub.relay_wait` the answer is 202 `{"command": id, "state": "sent"}`; `GET /api/commands/{id}` then gives `{"state": "sent"}` or `{"state": "done", "status", "body"}`.

A repository can set `machines`, `prefer`, and `on`; a repository workflow or role can set `machines`. These are lists of machine names, including names that have yet to join. When repository `machines` or `on` is unset, the hub machine is the default. `placement.rank` (any layer; shipped `["prefer", "slots"]`) is a non-empty list of unique keys; the machines that fit a task are sorted by the keys in order: `models` (for each role in workflow node order, the index in that role's model list of the first model the machine offers; none ranks last), `prefer` (position in the repository's `prefer`; unnamed machines last), `slots` (more free slots first, among machines `prefer` does not name). An unknown key is refused. `providers.<name>.account` identifies an account; when unset it is the provider name.

### Joining and revoking

`hub.port` is not 0: the core also listens on `127.0.0.1:<hub.port>` for runners (put a tunnel or proxy in front of it). That listener serves only `/api/hub/*`; the owner's local and public listeners answer 404 to `/api/hub/*` (except `POST /api/hub/promote` on the local one). At start the hub creates its own row, with a token in `hub.token_file` (mode 0600) when the file is missing; only the token's sha256 is stored. A runner's requests carry `Authorization: Machine <token>`.

The owner makes a code with `POST /api/machines/join-code` (local listener only; the answer holds the command to run). It is valid `hub.join_code_ttl` seconds and works once. On the machine that joins, `vataga machine join <hub_url> <code> [--name N]` asks the hub for a token, writes it (mode 0600) to `hub.token_file`, and sets `hub.url` and `machine.name` in `engine.toml`, leaving the rest of the file as it is. It refuses before asking when `hub.token_file` already holds a token, or when `hub.url` is already set. A name that is taken is refused with 409 (the code is spent).

`GET /api/machines` (or `vataga machine list` on the hub) lists the hub's own row and every joined machine. `DELETE /api/machines/{name}` revokes a machine: its token stops working at once; the hub's own row cannot be deleted (409).

### Switching a repository on a machine

`PUT /api/machines/{m}/repositories/{r} {"on": bool, "version": str}` (both names URL-encoded; `version` is that of `GET /api/settings`) puts the machine into `repositories.<r>.on` in the hub's `engine.toml`, or takes it out, and answers the machine's row of `GET /api/machines`. It is a settings edit, so `web.settings_edit` and `web.public_readonly` apply. It is refused with 409 when `repositories.<r>.machines` does not permit the machine (an unknown machine is not permitted either) or the file has changed since `version`, and with 404 for an unknown repository or for a permitted machine that has no row yet. Turning a machine off places no new task there; a task it already holds goes on. On the hub, `vataga machine switch <m> <repository> on|off` does the same.

`POST /api/machines/{m}/update` queues `update <commit>` for the machine, the commit being the hub's own. It answers 202 `{"command": id}`; 409 when the machine is offline or, with `hub.update_requires_checks`, when the checks of that commit on the code host of `daemon.code_repository` do not read `passed` (`{"error": "checks of <commit> are <state>"}`; a read that fails is refused too); 404 for an unknown machine. On the hub, `vataga machine update <m>` calls it.

## `run_failures`: what a refused run holds

A run that ended without a valid result says why (its failure kind). `[run_failures.<kind>]` says what each kind
does; the kinds are `limit`, `unavailable`, `auth`, `"too large"`, `"no result"`, `client` and `lost`, and another name stops
the load. `closes` (`provider`, `model` or `nothing`) is what the run holds when its adapter named no scope; `lasts` is `time`
(until the reset time the client gave, else `pause` seconds, `backoff` times longer for each further hold of one key in a row,
at most `pause_max`), `released` (until `vataga engine providers release <provider>[:<model>]`) or `step`. `again`, `resume`
say whether the step runs again and resumes the session. `notice` is not read any more (a held provider is a problem, above);
it is still accepted only for a kind whose hold is kept (`closes` not `nothing`, `lasts` not `step`). `continue_prompt` is the prompt
of a resumed run (`{kind}`, `{detail}`).

A hold is kept in `<state>/holds.json`. `providers.status` closes a held model as `held: <kind>: <reason>` until it
reopens, and `vataga engine providers` lists each hold with its reopening.
