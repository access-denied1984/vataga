# 14. A finding is entered once per place

Status: accepted when the owner merges the pull request that adds this file. It narrows ADR 0008 (a role's `noticed`
item is entered as a finding) and its consequence "reports of one problem in different words are different findings",
and adds to ADR 0012 (a failed test of the checks is the engine's to enter, not a role's).

## Context

- **A finding is named by its words.** `findings.marker` is the sha256 of the location, what was seen and why
  (`vataga/engine/findings.py:60-62`), so the same problem told in other words is another finding, with its own journal
  and its own runs of the orchestrator and `triage`.
- **What a location covers today.** Since #1260 (`findings.covering`, `findings.py:146-174`) a finding is not entered
  when another finding of the repository has the **same `location` string** and is not ended, or ended with an open task
  filed or named. A finding the owner stopped covers nothing, and `tests/a.py:199` does not cover `tests/a.py:168` in the
  same test.
- **Most findings restate a red check.** On the owner's machine, of the 329 findings of `access-denied1984/vataga` that a
  role of a task noticed (18 to 21 December), 178 name a test that had failed in a check run of that same task before the
  finding was entered: 114 by the test's name and file, 31 by its name only (the location is a step file or the line of
  the test's subject, e.g. `tests/product/steps/fleet_steps.py:199` for `test_the_former_hub_returns`), 33 by the test's
  file only. The output of each command check is kept whole in `<state>/checks/<handle>/out.txt`; the `started` entry of
  the step `checks` names the handle (`run.py:1107-1109`).
- **The same places come back.** Of the 68 findings in the owner's queue on 21 December, 57 were stopped by the owner; 14
  were at `fleet_steps.py:199` or two lines of the same test, 9 at two lines of one paragraph of an ADR, 9 at two tests of
  `tests/engine/test_isolation_launch.py`, 5 at one line of `tests/engine/test_settings_sections.py`. Each was entered,
  each ran the orchestrator, and the owner stopped each.
- **ADR 0012 enters a red test itself.** With a rerun command, each flaky test and base failure of a check is entered
  once as a finding of the engine (location `<the test's file>:1`, the marker the same for every task). A test that
  stays the task's goes back to the task's worker.
- **Where a role's finding is read.** `run.role_recover` calls `enter_noticed` with the task's number
  (`run.py:2155-2158`) for every role run that has a result; it knows the run's folder and the commit the role ended on.
  `findings.enter_all` enters each item (`findings.py:271-286`). `Git.text_at(rev, path)` reads a file at a commit
  (`ports.py:314`); `targets.of_settings` gives a repository's target (`targets.py:66-79`); `rounds.stopped_round` says
  whether a journal's last round ended by the owner's stop (`rounds.py:28-32`).

## Decision

1. **A failed test of the task's checks is not a role's finding** (the owner's decision). An item of `noticed` from a
   role run of a task is dropped, before any journal is made, when it restates a test that failed in a check of that
   task: its place (decision 2) is that test, or its `seen` or `why` names the test's id or the test's name (the part of
   the id after the last `::`, without parameters, as a whole word). The failed tests of a task are those of every check
   result in the task's journal, every round: the `tests` of ADR 0012 (all three lists) and the ids
   `checks.failures_from` (ADR 0012) finds in the whole output of each command check the journal started. The task's
   journal notes it, `a finding of <role> was not entered: it restates the failed test <id> of the checks of this task`;
   it is not one of the findings not looked into (ADR 0008 decision 6), so it reaches neither journal 0 nor the owner.
   The six role texts say so too, so a role does not spend words on it. A finding entered another way (`vataga engine
   finding add`, the sources `file` and `tracker label`) is not checked against any task's tests.
   - Why: a test the task broke goes back to its worker through the check; one it did not break is the engine's
     finding by ADR 0012, or with no rerun command the task's. Either way someone already looks into it.
2. **A finding's place is the code it points at, not its line** (the owner's decision). The place of `file:line`:
   - in a Python file, the innermost `def`, `async def` or `class` that holds the line, as `file::Outer.inner`;
   - in another file, the nearest line at or above `line` that a pattern of `findings.places` for that file matches,
     as `file::<the pattern's first group that matched>` (shipped: the heading of a Markdown section; a `function`, `it(`,
     `test(` or `describe(` of JavaScript and TypeScript);
   - else, and when the file cannot be read or parsed, the location itself.

   The place is read from the file as the role saw it (the commit its run ended on), else from the target. The test id
   `tests/a.py::C::test_x[1]` has the place `tests/a.py::C.test_x`. The finding's record keeps its place and the digest of
   the place's text on the target when it was entered (`{"place", "digest"}`); neither is part of the marker. Where
   #1260 compares locations, the place is compared: a finding at a place covered by another one is not entered and the
   covering journal gets its `covered` line as today.
3. **A finding the owner stopped covers its place until the code there changes on the target** (the owner's decision).
   Besides a finding not ended and one that ended with an open task (#1260), a finding whose last round the owner
   stopped covers its place while the digest of the place's text on the target is the digest its record keeps. When
   the text changed, or the place is gone from the target, it covers nothing and the next finding there is entered. A
   finding that ended any other way covers nothing, as today. A journal entered before places were recorded gets them
   the first time it is read as a cover: its place from its location, its digest from the target then, appended as one
   entry `{"place", "digest", "backfilled": true}`.
4. **The rule of what a finding is lives in a context of its own.** Deciding an item's place, whether it restates a
   failed test and whether a known finding covers it is new code and has no I/O: it goes into the context `findings`,
   module `vataga/findings` (ADR 0002), `domain` and one `application` use case. The legacy `findings.py` and `run.py`
   read the journals, the files and the target and call it.

## Contract

### The module `vataga/findings`

```python
# domain/place.py
@dataclass(frozen=True)
class Place:
    file: str
    name: str | None        # the def, class or pattern match; None: the place is the line
    line: int
    def key(self) -> str: ...       # "file::name", or "file:line" when name is None

def place_of(path: str, text: str | None, line: int, patterns: list[str]) -> Place: ...
    # decision 2; `patterns`: the regexes of `findings.places` whose glob matches `path` (`.py` uses `ast`, no pattern)
def place_of_test(test_id: str) -> Place: ...
    # "tests/a.py::C::test_x[1]" -> Place("tests/a.py", "C.test_x", 0)
def digest_of(path: str, text: str | None, place: Place, patterns: list[str]) -> str | None: ...
    # the first 12 hex digits of the sha256 of the place's text in `text` (a Python def or class: its lines from
    # `lineno` to `end_lineno`; a pattern's place: from its line to the line before the next line a pattern of the file
    # matches, or the end; a line: that line), spacing at the ends of lines aside; None when the place is not in `text`

# domain/intake.py
@dataclass(frozen=True)
class Known:                         # a finding of the repository, as a cover
    reference: str
    place: str                       # Place.key()
    open: bool                       # not ended
    open_task: bool                  # ended with an open task filed or named
    stopped: bool                    # its last round ended by the owner's stop
    digest: str | None               # of the place on the target when it was entered

def restated_test(place: Place, seen: str, why: str, failed: list[str]) -> str | None: ...
    # decision 1: the id among `failed` the item restates, else None
def cover(place: Place, digest_now: str | None, known: list[Known]) -> Known | None: ...
    # decisions 2 and 3: the first of `known` at the same place that is open, or has an open task, or was stopped by
    # the owner with `digest == digest_now` (both set)

# application/intake.py
@dataclass(frozen=True)
class Decided:
    kind: str                        # "enter" | "restated" | "covered"
    place: Place
    test: str | None = None          # "restated": the test id
    cover: str | None = None         # "covered": the reference of the cover

def decide(item_place: Place, seen: str, why: str, failed: list[str], digest_now: str | None, known: list[Known]) -> Decided: ...
```

`product/contexts.md` gains the row `| findings | supporting | vataga/findings | what a finding is: its place, whether
a role's finding restates a failed test of its task, which known finding covers it (docs/adr/0014-a-finding-is-entered-once-per-place.md) |`.

### The legacy callers

- `findings.enter(engine, finding, source=SOURCE, issue=None, task=None, seen_at=None, failed=())` returns
  `(Ref, entered, decided)`: it reads the item's file at `seen_at` (else at the target), the target's text through
  `Git.text_at(<remote-tracking ref of targets.of_settings(..., "task", ...)>, path)`, the known findings of the
  repository (the journals `covering` reads today, each with its place and digest, backfilled by decision 3), and
  calls `decide`. `enter` with `decided.kind == "enter"` writes the record with `place` and `digest`.
  `covering` and `link_if_covered` keep their journal lines and read the place instead of the location.
- `findings.enter_all(engine, items, task=None, seen_at=None, failed=())` returns `(new, problems, restated)`;
  `restated` is `[(location, test id)]`. `run.enter_noticed` passes the role run's end commit (`info["head"]`, else
  the folder's `HEAD`) as `seen_at` and `failed_tests(engine, task)`; `role_recover` writes the note of decision 1 for
  each of `restated`. Whichever of this task and #1154 lands second keeps `restated` out of `record_not_entered`.
- `findings.failed_tests(engine, task: int) -> list[str]`: decision 1, from the journal of `task`.

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# FINDINGS
"places": Leaf("table", description="`{glob: regex}`: in a file whose path matches the glob, the place of a finding is the nearest line at "
                                    "or above it that the regex matches, named by its first group that matched; a Python file uses its "
                                    "`def` and `class` and needs no entry."),
```

```toml
[repository_defaults.findings.places]
"*.md" = '^#{1,6}\s+(.+?)\s*$'
"*.js" = '^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)|^\s*(?:it|test|describe)\(\s*[''"`](.+?)[''"`]'
"*.jsx" = '<the same>'
"*.ts" = '<the same>'
"*.tsx" = '<the same>'
```

`vataga/engine/settings.schema.json` is written again from `SPEC`.

### Texts

- The six role texts (`worker.md`, `reviewer.md`, `fixer.md`, `qa.md`, `pr-reviewer.md`, `splitter.md`, the paragraph of
  `noticed`): "A test that failed in the checks of this task is not `noticed`: the engine has its failure already."
- `docs/engine-settings.md`, the `findings` section: the place of a finding, `findings.places`, what covers a place.

## Consequences

- A red check costs no finding of a role; the engine's own finding of ADR 0012, or the task's worker, looks into it.
- A role that tells a failing test by a symptom only ("the former hub answered 200") and points at a file other than the
  test's is not caught by decision 1; decisions 2 and 3 catch its repeats at the same place.
- A real defect found in a test that also failed in the task's checks is dropped with it; the failure of that test is
  looked into, and the defect with it.
- A finding the owner stopped stays quiet while the code it points at is the same; once that code changes on the target,
  a new report there is entered. A backfilled journal takes the target of the day it is first read, so a change made
  between its stop and that day does not reopen it.
- Each entry reads one or two files at a commit (`git show`) and the records of the repository's findings, as #1260
  already reads the journals.
