# Operating the engine

How a machine's daemon is deployed, restarted and read. Settings named here are described in `docs/engine-settings.md`.

## Deploying a fix: push onto `release`

A daemon runs the code of the ref `daemon.code_ref` (a machine whose daemon follows `release` has `daemon.code_ref = "release"`).
To deploy a fix, push it onto that branch. At its next poll the daemon sees the ref's commit moved (`git ls-remote`) and:

1. stops starting steps (no new step, in any repository);
2. waits for the steps in flight, at most `daemon.update_wait` seconds (shipped `120`) from the moment it saw the code move; a
   step still in flight then is cut off. Agents and commands of runs are not waited for: they outlive the restart;
3. brings its clone to the ref (a branch is fast-forwarded);
4. exits with code 75.

The unit (`RestartForceExitStatus=75`) makes the service manager start the daemon again, now on the new code. Agents run in their
own session and outlive the restart; the new daemon finds them by their handles. If the update cannot be made (uncommitted changes,
a diverged branch, a missing ref), the daemon keeps running its commit and the inbox of the journal `<repository>#0` holds
`daemon: cannot update`. The running commit is in the start line of the log and in `GET /api/report` (`commit`).

## After a restart

A restarted daemon wakes every task, but does not step them all at once: it spreads the restored tasks over
`daemon.quiet_poll_interval` (shipped `300` seconds), so a task late in `queue.order` is stepped later than it was before the
restart. Observed, the tasks of a repository are stepped roughly a minute apart; the order itself does not change.

## Reading the daemon's state

The daemon's standard output reaches the system journal (`journalctl --user -u <unit>`) in batches, so the last lines can lag
behind what the daemon has done. Do not judge progress from them. Read progress from:

- the task journals under the state folder (`$XDG_STATE_HOME/vataga`, else `~/.local/state/vataga`): each task's entries, with times;
- the mtime of `<state>/daemon/facts.json`, which the daemon rewrites (atomically) after each poll. A file that stopped changing
  while the daemon is up means the daemon is stuck or between polls longer than expected.

## Running the CLI against a running daemon

Run `vataga engine tasks|queue|inbox|report` from the runtime the daemon runs from (`daemon.runtime_path`, else the checkout the
package is in), so the CLI and the daemon are the same release. With a daemon running, these commands ask its local API; when it
does not answer they list from the journals and `facts.json`.

Do not write a script that builds a `Daemon` object while the daemon runs: it hangs. Read `<state>/daemon/facts.json` (and the
journals) instead; they hold what the daemon read last, with the time of each read.

## A stacked task waiting on a blocker with an open PR

A single blocker with an open PR is stacked on: the task starts from the blocker's branch. `facts.blocked` holds only blockers
with no open PR, or whose open PR the chosen base does not contain; the task waits on those. It shows as:

- in `vataga engine tasks`, the row's step `blocked by #N` (`#N, #M` for several blockers, as built by `blocked_reason`);
- in the daemon's log (the system journal, not the task journal), the line `wait blocked by #N`, repeated again and again;
- in `<state>/daemon/facts.json`, under `references` → the task's reference → `facts` → `blocked`: the list of blocker numbers.

This is not a stuck task: it moves when the blocker's PR merges (or the blocker closes). Look at the blocker `#N` instead: its PR,
its checks and its review.
