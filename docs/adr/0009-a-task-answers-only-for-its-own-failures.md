# 9. A task answers only for its own failures

Status: accepted when the owner merges the pull request that adds this file. It amends decision 3 of
`0003-a-question-reaches-whoever-can-answer-it.md` (which edge from the checks counts the worker's rounds).

## Context

- **A failed check always goes back to the worker.** The edge `checks: failed` leads to `worker` when
  `result == 'failed'`, whatever failed (`vataga/shipped/defaults.toml:790-795` in `task`, `:1564-1569` in
  `task local`). The step `checks` knows only the exit code of the repository's command
  (`vataga/engine/run.py:1079-1098`, `command_recover`) or the code host's one word for the head
  (`run.py:1037-1048`, `host_checks`; `vataga/engine/adapters/github.py:661-678`). No step runs anything on the
  commit of the target a head was built on, and nothing runs a failed test again.
- **What that cost on the owner's machine, 11 to 18 December.**
  - vataga: 142 failed checks. In 40 of them the only failed tests were a live browser test (the machine had no
    browser for it until 18 December) and the forbidden-words test (a forbidden word reached `master` with #1113 and
    left it with #1147). Both were red on `master` itself. In 23 more they failed beside other tests.
  - Flaky tests: `test_the_former_hub_returns` failed 14 times in 6 unrelated tasks; `test_schemas_closed` 9 times,
    all timeouts; `test_signal_never_hits_reused_pid` 9 times.
  - rzd-pak: 9 of 17 failed checks were timeouts in tests the branch did not change. One task got three different
    results on one commit. The repository's check command excludes one test by hand (`--exclude`).
  - 157 of the 159 failed checks went back to the worker. It handed the same work back 34 times with nothing changed
    and asked the owner 6 times.
- **It will get worse.** #1138 (merged, part of ADR 0003 decision 3) set `limit_of = "worker"` on `checks: failed`
  (`defaults.toml:795`, `:1569`). Once the machine runs `master`, a red `master` sends every task to the owner as
  `worker: round limit` after three rounds.
- **What the worker is told.** The history of its round lists each step with its data (`run.py:1511-1527`), so the
  worker gets `checks: failed` with the command's exit code and the last 3000 characters of its output
  (`vataga/engine/adapters/command_check.py:36`, `:125-131`). It is never told which failures are its own.
- **What a failed test looks like.** A test runner names each failed test in one line of its output: pytest `-q` writes
  `FAILED tests/a.py::test_one - AssertionError`, and `ERROR tests/a.py` for a file it could not collect; vitest
  writes ` FAIL  src/a.test.tsx > group > name`. The repository's own runner, its words and the way to run or skip a test
  are the repository's; the engine knows none of them.
- **The owner's decisions (18 December).** A test that is red on the base too does not send the task back: the
  repository gets one notice and a finding about the base. A test that failed and passed when run again on the same
  commit is not the task's fault and is marked flaky.

## Decision

1. **The failed tests of a check are sorted before the worker hears of them** (the owner's decision). A new action,
   **`sort failures`**, stands between a failed check and the worker in `task` and `task local`. It sorts each
   failed test into one of three kinds:
   - **flaky**: it passes when run again on the same commit;
   - **red on the base**: it still fails, and it fails on the base commit too;
   - **the task's**: everything else.

   Flaky tests and tests red on the base are **excused**. When every failed test is excused, the task goes on.
   When one is the task's, the task goes back to the worker as today.
2. **The repository says how its tests are named, run and skipped.** The table `failures` (in `repository_defaults` and
   `repositories.<r>`) holds:
   - `pattern`: a regular expression, matched per line of the output, whose group `test` is a failed test;
   - `run`: the command that runs the given tests, with `{tests}`;
   - `skip`: the words that leave one test out of the check command, with `{test}`.

   The repository's `check` command takes them at `{skip}`. The shipped `pattern` is empty, and an empty pattern turns
   the sorting off: `sort failures` then sends every failed check to the worker, as today. Sorting is a way of working
   a repository chooses, like the rules of ADR 0007. `run` and `skip` are commands, so they are machine settings, like
   `check`. vataga and rzd-pak get theirs on the owner's machine when the first task of this design is released.
3. **A failure that names no test is the task's** (the owner's decision). A failed check whose output matches the
   pattern nowhere goes to the worker: a lint, a type check, a build, or a crash before the tests started. A whole check
   run on the base would excuse the task's own failures hidden behind the same red base.
4. **Run again once, on the same commit** (the owner's decision). `sort failures` runs the failed tests with `run`
   in the task's worktree, on the head that failed. A test is flaky when that run ends with exit 0, or when it names
   failed tests by the pattern and this test is not among them. A run that ends with an error and names nothing
   proves nothing, and no test is flaky by it.
5. **Then on the base commit.** The **base commit** of a head is the commit of its target the head holds:
   `git merge-base <head> <target>`, the target as the round's step `branch` recorded it. The tests that failed
   again are run with `run` on the base commit, in the repository's **base worktree**: one detached worktree per
   repository (`Git.checkout_detached`, the folder `base` under the repository's worktrees), moved to each base commit
   and set up with the repository's `setup` like a task's worktree. A test is red on the base when that run names it
   as failed by the pattern. A test the base commit does not have is never named, so it stays the task's.
   - The base worktree is used by one sort at a time. A sort that finds it in use waits.
   - Each test's result on a base commit is kept, so a base commit runs a test once for every task built on it.
6. **One full run more, without the excused tests** (the owner's decision). When every failed test is excused,
   `sort failures` ends with `excused` and the action `checks` runs again on the same head, with the excused tests
   in `{skip}`. This catches what the failed tests kept from running, such as a build after them. If it fails again,
   the new failures are sorted the same way. A head is excused at most twice. A third failed check of the same head
   goes to the worker with the reason `excused twice already on this head`.
7. **A test known to be red on the base commit is skipped at once.** When a head's base commit has kept results
   (decision 5), the first run of `checks` on that head already has the tests red there in `{skip}`. A flaky test is
   never skipped in advance (the owner's decision). It runs every time and is run again whenever it fails, so a real
   break of it is still caught.
8. **The worker is told only its own failures.** `sort failures` writes `data.failures` with the three lists, the base
   commit and the reason when nothing was sorted. The worker's history shows it after `checks: failed`. The step's
   `data.note` says that only the tests under `task` are the worker's. The body of the PR (`{checks}`) names the excused
   tests of the head and why, so whoever reads the PR sees why a red test did not stop it.
9. **The edge from `sort failures` to the worker counts the worker's rounds** (amends ADR 0003, decision 3). The edge
   `checks: failed` leads to `sort failures` and counts nothing. The edge `sort failures: mine` leads to `worker`
   with `limit_of = "worker"`. Every return of the checks to the worker is still counted, and an excused failure is
   not a round of the worker.
10. **The repository hears of a red base commit** (the owner's decision).
    - The first test found red on the base opens one notice of the repository in its journal 0, **`base red`**. Its
      output lists each target, its base commit and its red tests. A later test red on a base commit of the same
      repository is added to the open notice, which sends nothing new.
    - When a sort runs on a newer base commit of a target the notice lists, it also runs that target's listed tests
      there, and the ones that pass leave the list. The notice closes by itself when the list is empty. The owner's
      `seen` closes it too, and the next red test opens a new one.
11. **A red test and a flaky test become findings** (the owner's decision). Each test red on the base and each
    flaky test is entered as a finding of the repository, with the task as its origin, the way a role's `noticed` item
    is entered (`run.enter_noticed`, `run.py:1869-1874`):
    - location: the test's file and the line of its last name (`def <name>`, `it(` or `test(` with it) at the commit
      it ran on, else `:1`, as decision 7 of ADR 0008 tells a role to write;
    - seen: `<test> fails on the target <target> without the task's changes`, or `<test> failed and then passed on the
      same commit`;
    - why: `a red target fails the checks of every task built on it`, or `a flaky test sends tasks back for nothing`.

    The commit is not in the text, so the same test gives one finding (the marker of ADR 0008) however many base
    commits or tasks it fails on. The workflow `finding` then looks into it. A repository that does not run it gets
    the notice `findings not looked into` of ADR 0008.
12. **A failed check of the code host is run again once** (the owner's decision). When `host_checks` reads `failed`
    from the code host for a head it has not asked again, it asks the code host to run the failed checks of that
    head again (`CodeHost.rerun_failed`) and waits. The result after that is the result. The code host's checks are
    not compared with the base: one of them is a whole test run, and a red base would excuse every failure in it.
    A code host without the method keeps today's behaviour. With `checks_from = "both"`, a host check that passes
    when run again lets the repository's command run, and the command's failures are sorted as above.
13. **The code is a new context, `failures`** (`docs/adr/0002-new-code-by-context.md`, decision 1), in
    `vataga/failures`. Its `domain` reads the failed tests out of an output, sorts them, makes the words of `{skip}`,
    and makes the texts of the findings and of the notice. Its `application` holds the use cases the legacy runner
    calls. The runs themselves (the command runner, the worktrees, the journal) stay in `vataga/engine` and reach the
    module through its use cases.

## Contract

### Settings (`vataga/engine/settings.py`, `vataga/shipped/defaults.toml`)

```python
# SPEC["repository_defaults"] and SPEC["repositories"] (Each): the same table
FAILURES = Table({
    "pattern": Leaf("str", empty=True, description="A regular expression matched per line of a failed check's output; "
                    "its group `test` is a failed test. Empty: the failures are not sorted and a failed check goes to the worker."),
    "run": Leaf("str", machine=True, empty=True, description="The command that runs the given tests in a worktree: "
                "{tests} is the tests, each shell-quoted, separated by spaces."),
    "skip": Leaf("str", machine=True, empty=True, description="The words that leave one test out of the check command: "
                 "{test} is the test, shell-quoted; the check command takes them, joined by spaces, at {skip}."),
})
"failures": FAILURES,
```

```toml
[repository_defaults.failures]
pattern = ""
run = ""
skip = ""
```

- The load refuses a repository whose `failures.pattern` is set and whose `failures.run` or `failures.skip` is empty,
  or whose `check` has no `{skip}`, or a `pattern` that is not a regular expression with the group `test`. The
  message names the key: `SettingsError("repositories.<r>.failures.run is empty while failures.pattern is set")`,
  `SettingsError("repositories.<r>.check has no {skip} while failures.pattern is set")`,
  `SettingsError("repositories.<r>.failures.pattern has no group `test`")`.
- `{skip}` of `check` is replaced by the words of the skipped tests, or by nothing. A `check` without `{skip}` and
  without a pattern runs as today.
- `vataga/engine/settings.schema.json` is written again from `SPEC`.

For the owner's machine, when the first task is released:

```toml
[repositories."access-denied1984/vataga".failures]
pattern = '^(?:FAILED|ERROR) (?P<test>[^ ]+)'
run = "<venv python> -m pytest -q -p no:cacheprovider {tests}"
skip = "--deselect {test}"
# check = "... -m pytest -q -n 6 tests {skip}"
```

### The scheme (`vataga/shipped/defaults.toml`, `task` and `task local`)

```toml
[workflows."task".nodes."sort failures"]
kind = "action"
do = "sort failures"
passes = ["excused"]
per = ["head"]
next = "checks"                              # the same head again, with the excused tests in {skip}

[workflows."task".edges."checks: failed"]    # was: to = "worker", limit_of = "worker"
from = "checks"
to = "sort failures"
when = "result == 'failed'"
order = 1

[workflows."task".edges."sort failures: mine"]
from = "sort failures"
to = "worker"
when = "result == 'mine'"
order = 1
limit_of = "worker"
```

`task local` gets the same node and edges. `checks: changed` of `task local` (`defaults.toml:1571-1576`) does not
change: a changed worktree is no failed test.

### The action (`vataga/engine/run.py`)

```python
"sort failures": action("command", sort_run, "mine", "excused", recover=sort_recover),
```

- `sort_run(ctx, step)` reads the last `checks` result of the head (`failed`; the whole output from the run's
  `out.txt`, not the journal's 3000 characters). With no pattern, no test named, or two `excused` already on this
  head, it ends at once with `mine` and the reason. Else it starts the run on the head
  (`started: "sort failures", "handle", "runs": "command", "phase": "head", "tests": [...]`).
- `sort_recover(ctx, step, started)` follows the phases by the last started entry with a handle:
  - `head` ended: the flaky tests are known. With tests still failing, it starts `phase: "base"` in the base worktree.
    It first takes the kept results of the base commit, and runs only the tests that have none. If none is left to
    run, it decides at once.
  - `base` ended: it keeps the results and decides.
- The base worktree is held by a lock file beside the branch locks (`<state>/locks/<repository>/base.lock`, as
  `run.py:2661`); a sort that cannot take it is `Pending("the base worktree of <repository> is in use")`.
- The output of the failed check is read from its run's folder (`<state>/checks/<handle>/out.txt`, the handle of the
  check's `started` entry), which the runner keeps.
- Both runs go through the same runner as the check command (`command_runner`), with the same isolation, untracked-file
  clean and `unbound` check as the checks (ADR 0003, decision 3).
- `Done("mine" | "excused", data)` with:

```python
data["failures"] = {
    "base": "<sha>" | None,                 # the base commit; None when the sort ended before it
    "task": ["<test>", ...],                # the task's: these go back to the worker
    "flaky": ["<test>", ...],
    "red_on_base": ["<test>", ...],
    "reason": "<why nothing was sorted>" | None,  # no failures.pattern; no failed test named; excused twice already on this head
}
data["note"] = "Only the tests under failures.task are yours. The others fail without your change: do not fix them in this task."
```

- `checks` (`host_checks`, `run.py:1037-1066`): the check command's `{skip}` gets the `red_on_base` and `flaky` tests
  of the last `excused` of this head (decision 6), plus the tests the kept results of the head's base commit hold as
  failed (decision 7). Its `started` entry and its result's data name them: `"skipped": ["<test>", ...]`.
- Kept results: `<state>/failures/<repository>/<base sha>.json`, `{"<test>": "failed" | "passed"}`, written whole
  under the base worktree's lock.

### The module (`vataga/failures`)

```python
# vataga/failures/domain/sorting.py
@dataclass(frozen=True)
class Sorting:
    task: tuple[str, ...]
    flaky: tuple[str, ...]
    red_on_base: tuple[str, ...]

def failed_tests(output: str, pattern: str) -> tuple[str, ...]: ...      # in order of the output, each once
def flaky_of(failed: tuple[str, ...], again_exit: int | None, again_failed: tuple[str, ...]) -> tuple[str, ...]: ...
def sort(failed, flaky, base_failed) -> Sorting: ...
def skip_words(template: str, tests: Iterable[str]) -> str: ...           # each test shell-quoted into {test}
def run_words(template: str, tests: Iterable[str]) -> str: ...            # {tests}
def finding_of(test: str, kind: str, target: str, line: int) -> dict: ... # {location, seen, why} (decision 11)
def notice_text(red: Mapping[str, tuple[str, list[str]]]) -> str: ...    # target -> (base sha, tests)

# vataga/failures/application/sort_failures.py: the use cases the runner calls
def tests_to_run_again(output, settings) -> tuple[str, ...] | Unsorted: ...
def tests_to_run_on_base(failed, again) -> tuple[str, ...]: ...
def decide(failed, again, base, kept) -> Sorting: ...
```

`product/contexts.md` gets the row `failures | core | vataga/failures`.

### The base commit (`vataga/engine/ports.py`, `adapters/git.py`)

```python
class Git(Protocol):
    def common_ancestor(self, first: str, second: str) -> str | None: ...   # `git merge-base first second`; None when they share none
```

`second` is the target's ref as `run.py` reads it (`targets.ref_of(remote, target, base_from)`).

### The notice (`vataga/engine/inbox.py`, `run.py`)

- `BASE_RED = "base red"`: the text and the token of the notice, in journal 0 of the repository:
  `{"asked": "base red", "token": "base red", "options": {}, "head": null, "source": "engine"}`.
- Its records: `{"red_on_base": {"target": str, "base": "<sha>", "tests": [str]}, "source": "engine"}` and
  `{"green_on_base": {"target": str, "base": "<sha>", "tests": [str]}, "source": "engine"}`. The row's output is
  `notice_text` over the records after the notice's `asked` entry. When no test is left, the engine writes the step
  `{"step": "base red", "result": "green", "token": "base red", "source": "engine"}` that closes it.
- It is found the way ADR 0008 finds its notice: by its token, not by `inbox.open_ask`.

### The code host (`vataga/engine/ports.py`, `adapters/github.py`, `bridge.py`)

```python
class CodeHost(Protocol):
    def rerun_failed(self, head: str) -> bool: ...   # run the failed checks of `head` again; False when none failed; optional (`supports`)
```

- GitHub: for each workflow run of `head` (`GET /repos/{r}/actions/runs?head_sha=<head>`) whose conclusion failed,
  `POST /repos/{r}/actions/runs/{id}/rerun-failed-jobs`. A failed check run that belongs to no workflow run (an
  outside app) is not run again.
- Forgejo: not supported (`supports()` leaves it out).
- A plugin host lists it at `hello` if it has it; the bridge forwards it.
- `host_checks` writes `{"rerun": "<head>"}` in the step's `started` entry when it asks, and asks once per head.
  It returns `Pending("the failed checks of the code host run again")` until the host's checks of the head are no
  longer `pending`.

## Consequences

- A red target no longer costs a round of every task built on it. The owner gets one notice and one finding per red
  test instead of `worker: round limit` questions.
- A failed check that is excused costs more time: the failed tests run again, maybe on the base commit too, and the
  whole check runs once more. On vataga a whole check takes about 9 to 15 minutes. Decision 7 saves the whole
  run when the same base commit is met again.
- A task can merge into a target that is red. With `merge_without_owner` it merges by itself, and the PR body says
  which tests were excused.
- A repository whose check is only the code host's gets the run again of decision 12 and no sorting by test.
- The epic's checks, `pr comments` and the other workflows with a step `checks` keep today's routes. A repository
  that wants the sorting there adds the node to its own tables.
- A test that the task's branch changed is sorted like any other. If it fails on the base too, it is excused (the
  owner's rule compares the same test).
