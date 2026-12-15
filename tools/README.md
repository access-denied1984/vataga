# Repository tools

## test-affected

Runs the tests of what changed: a table (`tools/test-affected.json`) says which suites a path selects, the suites run
in a fresh copy of the checked commit, and their results are reused for the same inputs.

    tools/test-affected --range master...HEAD    # the changes since the merge base
    tools/test-affected --dry-run --range A..B   # the plan only
    tools/test-affected --status                 # the last run of this working tree

Further options: `--all`, `--merge`, `--rerun`, `--retry-red`, `--config`. The module docstring at the top of
`tools/test-affected` is the reference for the options and the config format.

The environment variable `TEST_AFFECTED_CONFIG=<absolute path>` names the suites config when `--config` is not given
(`--config` wins; set and empty = unset). A relative path or an unreadable file is refused with exit 2.

The identity of the tool in a saved result is the git blob id of the running file (`git hash-object tools/test-affected`),
not a file of the checked repository: a changed tool does not take results recorded by another version.

The suites and rules are in `tools/test-affected.json`. The suites run `python3` of the caller's `PATH`: it needs the
`test` extra of `pyproject.toml`.

- `tools/unittest-files <folder> [file ...]` runs the named test files of a folder (all `test_*.py` without names).
- `tools/coverage/python/` collects the per-file coverage map of Python suites, run by unittest or pytest
  (`--dist loadfile` with workers).
- A test file that another test imports, or loads by file name, is listed twice in its suite: in `partial.except` and
  in `partial.cmd`.
- A test that scans the tree or runs another test file (`test_public_surface.py`, `test_without_extras.py`,
  `engine/test_extracted.py`, `test_deny_terms_module.py`, `test_test_affected_config.py`) is not rerun for every file
  it reads: `--all --rerun` checks them all.
- A green `deny-terms` result is reused although the list of names on the machine, or
  `VATAGA_DENY_TERMS_REQUIRED`, changed since: use `--rerun` after such a change.
- The tool has no TypeScript parser here (`tools/coverage/units.mjs`): a change of a TypeScript source runs every test
  file of its suite, and the two tests of that map are skipped. For a language the tool does not parse, a suite field
  `related: {"cmd": [...], "output": "lines" | "json"}` names the test files of a change: the command runs in the suite's
  own run, after its queue seats are taken, with `{paths}` (changed paths that selected the suite, relative to
  `partial.cwd`, else `cwd`) and `{base}` (sha of the range start) filled in; its files, united with those of rules with
  `files`, narrow the suite. No related file means the suite does not run; a failed command fails the suite, unrecorded.
  It needs `partial` and refuses `split` and `container_modules`; `--all` and `--rerun` do not run it.
- Queue capacity is the machine's memory minus a reserve; `TEST_AFFECTED_RESERVE_MIB` (an integer) replaces
  `queue.reserve_mib` of the config, so that configs of several repositories under one `TEST_AFFECTED_QUEUE` count the
  same capacity (`TEST_AFFECTED_CAPACITY` still wins).
- A suite field `cores: {"env": "NAME", "share": 0.25}` takes CPU seats `ceil(share × capacity)` and runs with `NAME`
  set to the cores of the seats it holds (`{NAME}` in its command is filled too); changing it does not discard results.
- A suite field `linked: ["deps"]` lists paths inside the tree (files or directories) outside git: the copy gets a symlink
  to each, to the same path in the working tree of the run, else in the main worktree, before `prepare`. A path found in
  neither fails the suite, unrecorded. Removing the copy leaves the linked folders alone. The list is part of the suite
  definition and so of the fingerprint; what a linked folder holds is not hashed. Environments have no `linked`.
- `--dry-run` prints limits for `tools/run-until`, which is not part of this repository.

The tool's own tests are a separate suite (Linux; a few minutes):

    python3 -m unittest discover -s tools/test-affected-tests
