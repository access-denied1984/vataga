# 12. A test that fails on the base is not the task's

Status: accepted when the owner merges the pull request that adds this file. It narrows decision 3 of
`0003-a-question-reaches-whoever-can-answer-it.md` (`checks: failed` goes back to the worker) to the task's own failures.
Decisions 2 and 5 are changed by `0018-the-target-is-taken-in-once.md`: `redo` is gone, and `checks: base moved` leads to
`merge base`.

## Context

Where the checks run the repository's command (`checks_from = "command"`), the step `checks` runs
`repositories.<r>.check` with `sh -c` in the task's worktree (`adapters/command_check.py:64-84`), and its exit decides:
`passed`, or `failed` with the first 500 and the last 3000 characters of the output (`command_check.py:36`).
`checks: failed` goes back to the worker (`limit_of = "worker"`, ADR 0003 decision 3).

The worker runs "the tests of the files you changed and of what uses them" (`vataga/shipped/roles/worker.md:21`), not
the whole suite. A test that fails without the task's change still sends the task back to the worker, which then fixes
code it did not touch or asks the owner. On the owner's machine 191 checks failed from 14 to 20 December; from 18
December 97 of 142 (68%). The tests that failed most were not the tasks': `tests/test_deny_terms.py::DenyTermsTest`
(67), `tests/live/test_browser_secrets.py::test_browser_secret_masked` (61), `test_features.py::test_the_former_hub_returns`
(34, a flake since fixed), `tests/engine/test_api_schema.py::test_schemas_closed` (31, a time limit under `-n 6`).

## Decision

1. **A failed check is looked at test by test** when the repository has a rerun command (`repositories.<r>.rerun`, below);
   without one nothing changes. The owner sets `rerun` only for a check that is one test command: a check with more
   steps (`pytest && lint`, a coverage limit) fails in ways no test id names, and would pass on a flaky test. The engine reads the ids of the failed tests from the **whole** output (`out.txt`, not
   the kept tail) with `checks.failures_from`, and the count of failed tests with `checks.failed_count_from`. When it
   finds no id, when the ids it found are fewer than the count, or when they are more than `checks.rerun_max`, the result
   is `failed` as today.
2. **The failed tests are run again on the head and on the base**, each set in one process, with the rerun command
   (`{tests}`: the ids, each quoted for the shell). The command runs as the check does: `sh -c`, in the same folder kind,
   under the same isolation (ADR on isolation, `isolated(ctx)` and the boundary wait), with the environment assignments of the
   owner's `check` repeated in its own text. Its output reports one outcome per test (`checks.outcome_from`; for pytest the
   rerun command carries `-rA`).
   - **The head**: the task's worktree.
   - **The base**: `git merge-base <head> <base ref>`, computed when the check runs: the last commit of the task's base
     branch that the head holds. The base ref is the live one, the branch `merge base` merges: `facts.base`
     (the PR's base, else the base the stacking rule wants now, `ports.py:358-394`), not the `data.base` the round's
     `branch` journalled, which is stale once a blocker is delivered. It
     never holds a commit of the task. It is checked out detached (`Git.checkout_detached`) at the task's folder for the
     round (`Git.folder(number, n)`) with `-base` after it, the repository's `setup` is run there, and it is removed
     after the reruns.
   Each rerun and the base setup have `checks.rerun_timeout`. A rerun or a base setup that fails to run or times out
   leaves every test it was for as the task's (the result is `failed`, with a note).
3. **A test is the task's unless the reruns show otherwise.** For each failed test:
   - **flaky**: it is reported passed on the head rerun and is in no file the task changed (`git diff --name-only
     <base>..<head>`);
   - **base failure**: it is reported failed (or error) on the head rerun and reported failed (or error) on the base;
   - otherwise **the task's**: reported failed on the head and passed on the base, reported nowhere (a test the task
     added or renamed is not on the base), skipped, or passed on the head in a file the task changed.
4. **Only the task's failures go back to the worker.** With at least one test of the task's the result is `failed`; its
   data lists them first, and names the others as flaky or base failures (the worker's prompt shows both lists). With
   none, the result is `passed` with the flaky tests and base failures in its data; the workflow goes on as after a green
   check (pull request, merge), and the pull request body names them (`{check_notes}` in the shipped `pr_body`).
5. **A failure on the target is a finding; a failure on a blocker's branch is the blocker's.** When the base is the
   target branch or the epic branch (an epic member's base: the integration of members already delivered), each flaky test and base failure is entered once as a finding of the repository (`findings.enter`,
   ADR 0008). When the task is stacked (its base is a blocker's branch, ADR 0005 decision 2) and a test is a base
   failure, no finding is entered: the step waits (`Pending`, note "the base <branch> fails <tests>"). A pending step holds
   every decision (`run.py:2854-2855`), so the wait is ended by the step itself: at each poll `command_recover`
   recomputes the base ref (`facts.base`), the head and `git merge-base <head> <base ref>`. When the base ref differs from the `base` of the
   base rerun's start entry, or that commit from its `base_commit`, or the head moved, the step settles **`base moved`**
   (data: which of the three). Its edge `checks: base moved` leads to `merge base` in `task` and `task local`
   (ADR 0018). The result is routed, so it is no question, and the `before` interrupts run first: `retarget`
   when the blocker was delivered. Then `merge base` takes the moved base in and the check runs again (after the reviewer
   when the new head is no clean merge of the base into the reviewed one). It is not counted against the
   worker. Each return needs a real move of the base or the head, so `checks` keeps no `max_visits`. A `changed` check keeps its edges (`task`: the owner; `task local`: the worker). When the blocker is delivered, `facts.base` is the target, so the
   wait ends the same way and the next check is against the target. A flaky test of a stacked task is entered as on the
   target.

## Contract

### Settings

| Key | Layer | Type | Shipped |
|---|---|---|---|
| `repositories.<r>.rerun` | machine (as `check`) | str, a shell command with `{tests}` | none: decision 1 is off |
| `checks.failures_from` | repository | str, regex, one group: a test id, matched per line | `^(?:FAILED\|ERROR) (\S+?)(?: - .*)?$` |
| `checks.failed_count_from` | repository | list of str, regexes with one group each, every match summed | `["(\\d+) failed", "(\\d+) errors?"]` |
| `checks.outcome_from` | repository | str, regex, groups: outcome, id | `^(PASSED\|FAILED\|ERROR) (\S+?)(?: - .*)?$` (a skipped test is reported with no id, so it stays the task's) |
| `checks.rerun_max` | repository | int ≥ 0 (0 turns the decision off) | 20 |
| `checks.rerun_timeout` | repository | int, seconds | 900 |

The owner's `vataga` sets `rerun` to its `check` with `-n 6 tests` replaced by `-rA -p no:randomly {tests}` (the same
`GIT_AUTHOR_*`, `GIT_COMMITTER_*` and `VATAGA_DENY_TERMS_REQUIRED=1`). A test id with a space (a parametrised id) is not matched; it stays the task's.

### Engine

- `checks.classify(failed: list[str], head: dict[str, str], base: dict[str, str], changed: set[str]) ->
  dict[str, list[str]]` with keys `task`, `flaky`, `base`; `head`/`base` map an id to its reported outcome. Pure,
  in the context of checks.
- The step `checks` keeps its results `passed`, `failed`, `changed`, `none` and gains `base moved` (only from a
  stacked wait). The workflows `task` and `task local` gain the edge `checks: base moved` (`from = "checks"`, `to = "merge
  base"` (ADR 0018; was `"checks gate"` in `task` and `"checks"` in `task local`), `when = "result == 'base moved'"`, `order = 0`, `return = true`; no
  `via`: the engine does not use `via` on an edge). The comparison uses `Git.fork_point(<base ref>, <head>)`
  (`ports.py:314`), with the remote-tracking ref (`origin/<base>`) when `base_from = "remote"`, the branch when `local`; `scheme_check` knows the result for the node `checks`. Its data gains `"tests": {"task": [...],
  "flaky": [...], "base": [...]}` and `"base_commit"`.
- The reruns are further command runs of the step: start entries `{"started": "checks", "runs": "command", "purpose":
  "rerun head" | "rerun base", "tests": [...], "folder": ..., "commit": ..., "handle": ...}`; the `rerun base` entry also carries `"base"` (the
  base ref) and `"base_commit"`. `command_recover` reads
  the last start entry of the round: a check without a result is read as today; after a failed check it starts the
  head rerun, after the head rerun the base rerun (when a test is left to tell apart), after the base rerun it
  classifies. A daemon restart resumes at the start entry without a result.
- A finding: location `<the test's file>:1`, seen "`<test id>` fails without the change of a task" or "`<test id>`
  passed when run again", why "a check that fails without a change sends every task back to its worker". The base commit
  is in the journal of the step, not in the finding, so the marker is the same for every task. A finding whose journal
  has ended (its issue closed) does not hide the test later: `findings.enter(..., again=True)`, for a journal of the marker
  whose last round ended (an `ended` entry after the last `restart`, as `rounds.last_ended` reads it) and was not
  stopped by the owner (`rounds.stopped_round`: a finding the owner stopped stays stopped), appends
  `{"restart": true}` and a new `finding` record (without `only_new`). `restart` is the round boundary
  `rounds.restart_cut` already knows, so the next step starts a new round of the workflow `finding`; `findings.of_command`
  gives the reference the version `str(<count of finding records>)`, so the daemon's "found again with a new version"
  wake (`daemon.py:898-900`) steps it. With no finding workflow
  enabled ADR 0008 applies (journalled, a notice).
- `codehost` checks, and `checks_from = "both"` when the code host's result is red, are out of scope: the code host's
  result has no test ids.

## Consequences

- A red target stops costing worker rounds; it costs one finding, and the task goes on.
- A regression of the task that fails the same test as the target by chance is let through; the finding names the test,
  so it is looked into. A failure that depends on the order of tests and is in a file the task did not change is let
  through as flaky, likewise with a finding.
- A stacked task on a red blocker waits instead of looping through its worker; the blocker's own checks and review
  are where it is fixed.
- A check of more than one step keeps `rerun` unset and works as today.
- One more worktree and one setup per failed check; `checks.rerun_max = 0` or no `rerun` turns it off.
