# 14. A finding is entered once per place

Status: accepted when the owner merges the pull request that adds this file. It narrows ADR 0008 (a role's `noticed`
item is entered as a finding) and its consequence "reports of one problem in different words are different findings",
and adds to ADR 0012 (a failed test of the checks is the engine's to enter, not a role's).

## Context

- **A finding is named by its words.** `findings.marker` is the sha256 of the location, what was seen and why
  (`vataga/engine/findings.py:60-62`), so the same problem told in other words is another finding, with its own journal
  and its own runs of the orchestrator and `triage`.
- **What a location covers today.** Since #1260 (`findings.covering`, `findings.py:146-174`, called by `enter` through
  `link_if_covered`, `:177-187`, `:200-201`) a finding is not entered when another finding of the repository has the
  **same `location` string** and is not ended, or ended with an open task filed or named (the tracker is asked only for
  journals of that location, `:160-173`). A finding the owner stopped covers nothing, and `tests/a.py:199` does not cover
  `tests/a.py:168` in the same test.
- **Most findings restate a red check.** On the owner's machine, of the 329 findings of `access-denied1984/vataga` that a
  role of a task noticed (18 to 21 December), 178 name a test that had failed in a check run of that same task before the
  finding was entered: 114 by the test's name and file, 31 by its name only (the location is a step file or the line of
  the test's subject, e.g. `tests/product/steps/fleet_steps.py:199` for `test_the_former_hub_returns`), 33 by the test's
  file only. The output of each command check is kept whole in `<state>/checks/<handle>/out.txt`
  (`adapters/command_check.py:71`, `:83`); the `started` entry of the step `checks` names the handle
  (`run.py:1107-1109`).
- **The same places come back.** Of the 68 findings in the owner's queue on 21 December, 57 were stopped by the owner; 14
  were at `fleet_steps.py:199` or two other lines of the same test, 9 at two lines of one paragraph of an ADR, 9 at two
  tests of `tests/engine/test_isolation_launch.py`, 5 at one line of `tests/engine/test_settings_sections.py`. Each was
  entered, each ran the orchestrator, and the owner stopped each.
- **ADR 0012 enters a red test itself.** With a rerun command, each flaky test and base failure of a check is entered
  once as a finding of the engine (location `<the test's file>:1`, the marker the same for every task); a finding of that
  marker the owner stopped stays stopped. A test that stays the task's goes back to the task's worker.
- **Where a role's finding is read.** `run.role_recover` calls `enter_noticed` when the run's verdict is not `failed`,
  with the task's number, else the reference's origin (`run.py:2155-2158`). The commit the role ended on is
  `data["commit"]` for a role that writes code (`changed`, `run.py:710-713`, merged at `:2145`); the started entry
  holds only the facts' `head` and the remote head when the run started (`run.py:2019-2023`). `findings.enter_all` enters each item
  (`findings.py:271-286`); `vataga engine finding add` (`cli.py:315`) and the sources `file` and `tracker label`
  (`findings.py:239`, `:267`) call `enter`. `Git.text_at(rev, path)` reads a file at a commit (`ports.py:314`);
  `targets.of_settings` gives a repository's target (`targets.py:66-79`); `rounds.stopped_round` says whether a journal's
  last round ended by the owner's stop (`rounds.py:28-32`).

## Decision

1. **A failed test of the task's checks is not a role's finding** (the owner's decision). An item of `noticed` from a
   role run is dropped, before any journal is made, when it restates a test that failed in a check of the role's own
   reference (a task, or the pull request `pr comments` works on, which runs the check command too,
   `shipped/defaults.toml:4287-4315`): its place (decision 2) is that test's place, or its `seen` or `why` names
   the test's id or the test's name (the last part of the place's name) as a whole word (the owner's decision: the place
   or the text).
   - **The failed tests of a task** are read from the journal of the role's reference, every round: the `tests` of each
     `checks` result (ADR 0012: `task`, `flaky` and `base`, so a test that passed only when run again counts), and the
     ids `checks.failures_from` (ADR 0012) finds in the whole output (`out.txt`) of each command run the step `checks`
     started (the check and its reruns). The step `step tests` of ADR 0013 runs a step's own tests and does not count.
   - **What remains of it.** The reference's journal notes `a finding of <role> was not entered: it restates the failed
     test <id> of the checks of this task`. It is not one of the findings not looked into (ADR 0008 decision 6): it reaches
     neither journal 0 nor the owner. The texts of the roles that run where a check runs (`worker`, `reviewer`, `fixer`, `qa`) say a failed test of the checks
     is not `noticed`.
   - **What is not checked.** A role whose reference's journal holds no check (the roles of a finding, `pr review`,
     `mention`) has no failed tests to restate, nor has one whose checks come from the code host
     (`checks_from = "codehost"`: no test ids, as ADR 0012 says); the command `vataga engine finding add`, the sources `file` and `tracker label` and the findings ADR 0012 enters are
     checked against no task's tests.
   - Why: a test the task broke goes back to its worker through the check; one it did not break is the engine's
     finding by ADR 0012, or with no rerun command the task's. Either way someone already looks into it.
2. **A finding's place is the code it points at, not its line** (the owner's decision). The place of `file:line`:
   - in a Python file (`.py`), the innermost `def`, `async def` or `class` whose lines, decorators included, hold the
     line, named by its qualified name (`Outer.inner`); a line outside any of them is its own place;
   - in a Markdown file (`.md`), the paragraph that holds the line: the block between blank lines, a heading line being a
     block of its own (the owner's decision), named by the nearest heading above it and the first line of the block,
     spacing collapsed and cut at 60 characters: `## Decision / 1. **A failed test of the task's checks`;
   - in another file, the nearest line at or above `line` that a regex of `findings.places` for that file matches, named
     by the first group of the regex that matched; with no entry for the file, or no line matched, the line itself;
   - when the file cannot be read or a Python file cannot be parsed, the line itself.

   The place's key is `file::name`, or `file:line` for a line. A name that occurs more than once in the file is
   numbered from its second occurrence on (`name#2`). The place is read from the file as the role saw it: for a role
   that writes code the commit its run ended on (`data["commit"]`), else the commit of the task's worktree
   (`Git.commit(branch)`), else the target. A test id has the place `checks.test_place_from` gives it (shipped for
   pytest: `tests/a.py::C::test_x[1]` → `tests/a.py::C.test_x`). A finding ADR 0012 enters has the place of its test,
   not of its location `<file>:1`.

   Where #1260 compares locations, the place is compared: a finding at a place another finding covers is not entered,
   and the covering journal gets its `covered` line as today. A finding the owner adds himself (`vataga engine finding
   add`) is entered whatever covers its place (the owner's decision): adding it is his choice to look at the place
   again.
3. **A finding the owner stopped covers its place until the code there changes on the target** (the owner's decision).
   The entry that holds a finding's record keeps, beside `marker`, its place's key and the digest of the place's text
   on the target when it was entered. Besides a finding not ended and one that ended with an open task (#1260), a
   finding whose last round the owner stopped covers its place while the digest of that place on the target now is the
   one it keeps. The text changed, the place gone from the target, or a finding whose place was not on the target when
   it was entered (its digest is none): it covers nothing, and the next finding there is entered. A finding that ended
   any other way covers nothing, as today. A finding ADR 0012 entered covers its test's place as any finding does,
   stopped included (its own marker stays stopped, as ADR 0012 says). A finding ADR 0012 enters is covered only by a
   finding that is open or has an open task, never by a stopped one: a failed test is always looked into once.
   A finding is open when no `ended` entry follows its last restart (`rounds.restart_cut`), so one that ADR 0012's
   `again` or the owner restarted is open again.
   A journal entered before places were recorded gets them the first time it is read as a cover: its place from its
   location (for a finding ADR 0012 entered, whose `seen` names its test id, the place of that test) and its digest
   from the target then, one entry `{"place", "digest", "backfilled": true}`. Only the journals whose location is in the
   file of the item being entered are backfilled at a time. A record that ADR 0012's `again` appends carries a fresh place
   and digest; the last record of a journal counts. A place that is a
   line (no name) is read on the target at that line's number, which may have moved since.
4. **The rule of what a finding is lives in a context of its own.** Deciding an item's place, whether it restates a
   failed test and which known finding covers it is new code without I/O: it goes into the context `findings`, module
   `vataga/findings` (ADR 0002), as `domain` and two `application` use cases. The legacy `findings.py` and `run.py` read
   the journals, the files and the target, and call them; the rule is not kept in `findings.py` beside them.

## Contract

### The module `vataga/findings`

```python
# domain/place.py
@dataclass(frozen=True)
class Place:
    file: str
    name: str | None        # None: the place is the line
    line: int               # the line the place was read at (0 for a test id)
    def key(self) -> str: ...       # "file::name", or "file:line" when name is None

def place_of(path: str, text: str | None, line: int, patterns: list[str]) -> Place: ...
    # decision 2; `.py` by `ast`, `.md` by paragraph, else `patterns` (the regexes of `findings.places` whose glob
    # matches `path`); `text` None or unparsable: the line
def place_of_test(test_id: str, test_place_from: str) -> Place | None: ...
    # the regex's groups `file` and `name`, `::` in the name read as `.`; None when it does not match
def digest_of(path: str, text: str | None, place: Place, patterns: list[str]) -> str | None: ...
    # the place found in `text` by its name (by `place.line` only when name is None): a Python def or class from its first
    # decorator to `end_lineno`; a paragraph; a pattern's place from its line to the line before the next line a pattern
    # of the file matches, or the end; a line. The first 12 hex digits of the sha256 of those lines, trailing spaces
    # aside. None when the place is not in `text` or `text` is None.

# domain/cover.py
@dataclass(frozen=True)
class Known:                         # a finding of the repository at the same place, as a cover
    reference: str
    open: bool                       # no `ended` after `rounds.restart_cut`
    open_task: bool                  # ended with an open task filed or named
    stopped: bool                    # its last round ended by the owner's stop
    digest: str | None               # of its place on the target when it was entered

def cover(digest_now: str | None, known: list[Known], for_engine_test: bool = False) -> Known | None: ...
    # the first that is open, or has an open task, or (not `for_engine_test`) was stopped with digest == digest_now,
    # both set

# domain/restated.py
def restated_test(place: Place, seen: str, why: str, failed: dict[str, Place | None]) -> str | None: ...
    # decision 1: the id among `failed` (id -> its place) whose place has the key of `place`, or whose id or name (the
    # last part of its place's name, else of the id after the last "::" without "[...]") is a whole word of `seen` or `why`

# application/intake.py
def restates(path: str, text_seen: str | None, line: int, seen: str, why: str, failed: list[str],
             patterns: list[str], test_place_from: str) -> str | None: ...      # decision 1: the test id, or None
def covered_by(place: Place, text_target: str | None, known: list[Known], patterns: list[str],
               for_engine_test: bool = False) -> Known | None: ...
    # decisions 2 and 3: `digest_of` the place on the target, then `cover`
```

### The legacy callers (`vataga/engine/findings.py`, `run.py`)

- The entry that holds a finding's record gains two keys beside `marker`, outside `finding`:
  `{"finding": {...}, "marker": ..., "place": "<key>", "digest": "<12 hex>" | null, ...}`; an ADR 0012 finding also
  `"engine_test": true`. `record_of` and `make` are unchanged.
- `enter(engine, finding, source=SOURCE, issue=None, task=None, seen_at=None, place=None, workflow=None, engine_test=False,
  by_owner=False) -> (Ref, entered)`: `by_owner` (passed by `cli.py:315`) skips the cover; the place is `place` when given, else `place_of` the file at `seen_at`, else at the target. ADR
  0012's caller passes `place=place_of_test(id)` and `engine_test=True`; the record, and the record its `again` appends,
  carry `"engine_test": true`, and `covered_by` is called with `for_engine_test=True`. The target is
  `targets.of_settings(loaded, repository, workflow or "task", git, host)` (which fetches as it does today for a glob
  `base` and asks the code host with none), read at `targets.ref_of(remote, target, base_from)`; `NoTarget` or a code
  host error leaves no target text (digest none). The place, the target and the cover are read only when the marker's
  journal is empty, as #1260 reads the cover today (`findings.py:200`): a re-read of the sources `file` and
  `tracker label` reads no file for an entered finding (a covered one is read again at each poll, as with #1260), and ADR 0012's `again` (#1231, which lands first) restarts its journal whatever covers
  its place. It
  calls `covered_by` with the known findings, then writes the `covered` line of the cover (`link_if_covered`) or the
  record. `again` of ADR 0012 (#1231) stays a parameter beside these. The callers that unpack two
  values (`cli.py:315`, `findings.py:239`, `:267`) do not change.
- `covering(engine, workflow, ref, place) -> list[Known]` becomes a gatherer with no rule: it reads the journals of the
  finding workflow, keeps those whose `place` (backfilled by decision 3 when missing) has the same key, and only for
  those asks the tracker whether a filed task is open.
- `enter_all(engine, items, task=None, seen_at=None, failed=(), workflow=None) -> (new, problems, restated)`:
  `restated` is `[(location, test id)]`; an item `restates` finds is not passed to `enter`.
- `failed_tests(entries, output, failures_from: str, steps: set[str]) -> list[str]`: decision 1, over the entries of
  the role's reference; `steps` are the nodes of its workflow that run the action `checks`;
  `output(handle) -> str | None` reads the whole output of a command run through the command runner that started it
  (its `state`, `command_check.py:18`, `:44`), not a path under `engine.state`.
- `run.enter_noticed(ctx, data) -> (new, problems, restated)`: `failed = failed_tests(ctx.entries, output)` with
  `output` reading through `command_check(ctx)` (`run.py:1048-1049`); `task` as today, the task's number else the
  reference's origin (`run.py:2156`); `seen_at` as decision 2; `workflow = ctx.flow.name`. `role_recover` writes the note of
  decision 1 for each of `restated`. Whichever of this task and #1154 lands second keeps `restated` out of
  `record_not_entered`.

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# FINDINGS
"places": Leaf("table", description="`{glob: regex}`: in a file whose path (from the repository's root; `*` matches `/` too, as "
                                    "`fnmatch`) matches the glob, the place of a finding is the nearest line at or above it that the regex "
                                    "matches, named by the regex's first group that matched. Python and Markdown files have places of "
                                    "their own and ignore it. A layer that sets it replaces the shipped table."),
# the `checks` table of ADR 0012
"test_place_from": Leaf("str", description="A regex with the groups `file` and `name` over a test id: the place of the test; `::` in "
                                           "`name` is read as `.`."),
```

A regex that does not compile or has no group stops the load naming the key. A `.py` or `.md` file ignores
`findings.places`, whatever glob matches it.

```toml
[repository_defaults.findings.places]
"*.js" = '''^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*['"`](.+?)['"`]'''
"*.jsx" = '''^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*['"`](.+?)['"`]'''
"*.ts" = '''^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*['"`](.+?)['"`]'''
"*.tsx" = '''^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*['"`](.+?)['"`]'''

[repository_defaults.checks]
test_place_from = '''^(?P<file>[^:\s]+)::(?P<name>[^\[\s]+)'''
```

`vataga/engine/settings.schema.json` is written again from `SPEC`.

### Texts

- The texts of the roles that run where a check runs (`worker.md`, `reviewer.md`, `fixer.md`, `qa.md`, the paragraph
  of `noticed`): "A test that failed in the checks of this task is not `noticed`: the engine has its failure already."
  `pr-reviewer` and `splitter` run with no task (`pr review`, `remainder`) and are not told.
- `docs/engine-settings.md`, the `findings` section: the place of a finding, `findings.places`,
  `checks.test_place_from`, what covers a place.

## Consequences

- A red check costs no finding of a role; the engine's own finding of ADR 0012, or the task's worker, looks into it.
- A role that tells a failing test by a symptom only ("the former hub answered 200") and points at a file other than the
  test's is not caught by decision 1; decisions 2 and 3 catch its repeats at the same place.
- A real defect told in words that name a test that failed in the task's checks is dropped with it; the failure of that
  test is looked into, and the defect with it.
- A finding the owner stopped stays quiet while the code it points at is as it was when the finding was entered; once
  that code changes on the target, a new report there is entered. A change between the entering and the stop already
  lets the next report in. A backfilled journal takes the target of the day it is first read.
- A finding about code the target does not hold yet (a task's new test) has no digest; stopped, it covers nothing.
- Each entry reads one or two files at a commit (`git show`) and the records of the repository's findings, as #1260
  already reads the journals; the tracker is asked only about findings at the same place.
