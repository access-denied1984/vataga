# 25. The machine is kept ready

Status: accepted when the owner merges the pull request that adds this file. It extends the check of the machine
(`vataga/engine/machine_check.py`), shows its problems as `0024-a-service-that-does-not-answer-is-one-problem.md` says, and
takes missing skills out of decision 6 of `0021-the-scheme-says-what-a-failure-does.md`.

## Context

- Before it takes a task the engine checks four things: the limits of the accounts, the tracker's token, the disk and the
  program of the checks. The list is code. The first two are failures of a service and go to ADR 0024. All else is found by a task that fails on it.
- Skills that were not installed asked the owner five times, once for each task, for one cause.
- The checks run in one Python environment. When a dependency was added and that environment was not brought up to date, the
  checks of three tasks failed for a missing package (`websockets`, `importlinter`, 16 and 17 December).
- A Python installed by `uv` is reached through links. The isolation of a run did not show all of them, so Python did not
  start inside. Several repairs since 17 December, and #1211, #1212 and #1329 are open.

## Decision

1. **What the machine needs is a list in the settings:** how each need is checked, how it is mended, and who needs it.
2. **It is checked before a task fails on it:** at the start of the engine, after its update, regularly, and before a task that
   needs it is taken.
3. **The engine mends what is missing or does not fit, by the command of the settings,** and checks again. It updates nothing
   that passes its check.
4. **What it cannot mend is one problem of the machine.** Only the tasks that need it wait, nothing is counted against them, and
   they go on when the check passes.
5. **A need is checked where it is used.** For a run in isolation the check runs in the same isolation, so a Python that starts
   outside and not inside is found.

## Contract

```toml
[machine.needs."claude skills"]
check = "<command>"      # exit 0: the need is met
fix = "<command>"        # "": only told
for = "agent == 'claude'"    # a condition over repository, workflow, role and agent; left out: every task
inside = false           # true: the check runs in the isolation of the runs it is for
every = 3600             # seconds between two checks
timeout = 600            # of either command
show = { queue = 0, inbox = 0, telegram = 0 }     # as in ADR 0024
```

- The keys belong to the machine. A repository, a hub and the public listener of the settings cannot write them: they are commands
  the engine runs. That is a rule in the code, not a pattern of `web.public_readonly`, which the owner can replace.
- `check` is a command, or the name of a check of the engine: `skills` (the names come from `roles.<r>.skills`), `isolation` (the agent's
  interpreter starts inside), `disk`, `check program` and `deny list`. These five are the shipped needs, each with a `show` of its own. The packages of a repository's checks are a need the owner writes, since
  only its `check` command says which environment it uses.
- An unmet need is a problem of the kind `machine`, key `need:<name>`. `ENOSPC` raised in a step is the need `disk`.
- One `fix` runs at a time, and only while no run uses the need. It is tried once, and again after `every` or on another commit
  of the engine. Its output is kept with the problem.
- The ask `<step>: missing skills` goes. A step that still meets a missing need waits, and the need is checked at once.

## Consequences

- The engine installs programs on the owner's machine, by commands the owner wrote or the engine shipped.
- A need nobody wrote down is still found by a task that fails.
- The faults of the isolation itself are repaired by their tasks, not by a command.
