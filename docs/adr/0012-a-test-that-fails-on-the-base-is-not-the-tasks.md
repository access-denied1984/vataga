# 12. A test that fails on the base is not the task's

Status: accepted when the owner merges the pull request that adds this file.

## Context

Where the checks run the repository's command (`checks_from = "command"` or `"both"`), the step `checks` runs it in the
task's worktree and its exit decides: `passed`, or `failed` with the tail of the output (`run.host_checks`,
`run.command_recover`). `checks: failed` goes back to the worker (`limit_of = "worker"`, ADR 0003 decision 3).

The worker is told not to run the whole suite and not to fix a test that fails in a file it did not change
(`roles/worker.md`, "Work" 3). So a test that fails without the task's change sends the task back to a worker that may
not fix it. On the owner's machine 191 checks failed from 14 to 20 December; from 18 December 97 of 142 runs (68%)
failed. The tests that failed most were not the tasks': `tests/test_deny_terms.py::DenyTermsTest` (67),
`tests/live/test_browser_secrets.py::test_browser_secret_masked` (61), `test_features.py::test_the_former_hub_returns`
(34, a flake since fixed), `tests/engine/test_api_schema.py::test_schemas_closed` (31, a time limit under `-n 6`). Each
cost a worker round and often a question to the owner.

## Decision

1. **A failed command is looked at test by test.** When the check command exits non-zero, the engine reads the ids of
   the failed tests from its output (`checks.failures_from`, a regular expression with one group; shipped for pytest:
   `^(?:FAILED|ERROR) (\S+)`). When it finds none, the result is `failed` as today.
2. **Each failed test is run once more on the head and once on the base**, alone, with `checks.rerun` (a template with
   `{tests}`, shipped `"{python} -m pytest -q -p no:randomly {tests}"`, `{python}` as in `check`):
   - on the head, in the task's worktree;
   - on the base, `git merge-base <head> <the task's base>` (the commit of the base the head holds last), in a worktree of
     its own that the engine makes and removes (`checks.base_folder`, under the state root).

   A test that passes on the head the second time is **flaky**. A test that fails on the head again and fails on the
   base is a **base failure**. A test that fails on the head again and passes on the base is the task's.
3. **Only the task's failures go back to the worker.** When at least one failed test is the task's, the result is
   `failed`, its data lists the task's tests first and names the others as flaky or base failures. When none is the
   task's, the result is `passed` with `data.base_failures` and `data.flaky`; the workflow goes on as for a green check
   (pull request, review, merge), and the pull request body lists both (`pr_body` template field `{check_notes}`).
4. **A flaky test and a base failure are findings.** Each one is entered once as a finding of the repository
   (`findings.enter`, ADR 0008): location the test id, seen "fails on <base> without this task" or "passed when run
   again", why "a test that fails without a change sends every task back". The workflow `finding` looks into it as any
   other finding; a second task that meets the same test does not enter it again (the finding's marker).
5. **The reruns are bounded.** At most `checks.rerun_max` tests (shipped 20) are run again; with more failed tests the
   result is `failed` as today, with a note in its data. The reruns share `daemon.setup_timeout` per run.

## Contract

- Settings, repository layer, declared in `settings.SPEC`, `settings.schema.json`, `shipped/defaults.toml`:
  `checks.failures_from` (str, regex), `checks.rerun` (str, template, `{tests}` required), `checks.rerun_max` (int, ≥ 0;
  0 turns this ADR off), `checks.base_folder` (str, path under the state root).
- The step `checks` keeps its results `passed`, `failed`, `changed`, `none`. Its data gains `tests` (`{"task": [...],
  "flaky": [...], "base": [...]}`) and, on `passed`, `base_failures` and `flaky`.
- The command runner runs the reruns as further command runs of the same step (`runs: "command"`, `purpose: "rerun
  head"` / `"rerun base"`); `command_recover` reads them in order. A daemon restart in the middle resumes at the first
  rerun without a result.
- `codehost` checks are out of scope: the host's result has no test ids.

## Consequences

- A red base stops costing worker rounds; it costs one finding, and the task that met it goes on.
- A real regression of the task that also breaks on the base by chance (the same test, two causes) is let through. The
  finding of that test names the base commit, so it is looked into.
- The base worktree costs disk and one setup per check run; `checks.rerun_max = 0` turns the whole decision off.
