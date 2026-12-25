# Operating the engine

How a machine's core (`vataga engine core`) is deployed, restarted and read. Settings named here are described in
`docs/engine-settings.md`.

## Deploying a fix: push onto `release`

The core runs the code of the ref `daemon.code_ref` (a machine whose core follows `release` has `daemon.code_ref = "release"`).
To deploy a fix, push it onto that branch. Every `daemon.poll_interval` the core looks at the ref's commit (`git ls-remote`) and,
when it moved:

1. stops starting steps (no new step, in any repository);
2. waits for the steps in flight, at most `daemon.update_wait` seconds (shipped `120`) from the moment it saw the code move; a
   step still in flight then is cut off. Agents and commands of runs are not waited for: they outlive the restart;
3. brings its clone to the ref (a branch is fast-forwarded);
4. exits with code 75.

The unit `vataga-core.service` (`RestartForceExitStatus=75`) makes the service manager start the core again, now on the new code.
Agents run in their own session and outlive the restart; the new core finds them by their handles. If the update cannot be made
(uncommitted changes, a diverged branch, a missing ref), the core keeps running its commit and the inbox of the journal
`<repository>#0` holds `daemon: cannot update`. The running commit is in `GET /api/report` (`commit`).

## After a restart

A restarted core goes on from its store (`<state>/core/core.db`): it takes back its leases, watches the runs an earlier one left
and passes over every repository at once. When the store is gone, it is made again from the journals, and every task whose round
has not ended is ready.

## Reading the core's state

The core's standard output reaches the system journal (`journalctl --user -u vataga-core`) in batches, so the last lines can lag
behind what the core has done. Do not judge progress from them. Read progress from the task journals under the state folder
(`$XDG_STATE_HOME/vataga`, else `~/.local/state/vataga`): each task's entries, with times.

## Running the CLI against a running core

Run `vataga engine tasks|queue|inbox|report` from the runtime the core runs from (`daemon.runtime_path`, else the checkout the
package is in), so the CLI and the core are the same release. With a core running, these commands ask its local API; when it
does not answer they list from the journals and `facts.json`.

To read what the core read last, with the time of each read, look at `<state>/core/facts.json` and the journals. A
`<state>/daemon/facts.json` is what an earlier release left.

## A stacked task waiting on a blocker with an open PR

A single blocker with an open PR is stacked on: the task starts from the blocker's branch. `facts.blocked` holds only blockers
with no open PR, or whose open PR the chosen base does not contain; the task waits on those. It shows as:

- in `vataga engine tasks`, the row's step `blocked by #N` (`#N, #M` for several blockers, as built by `blocked_reason`);
- in the core's log (the system journal, not the task journal), the line `wait blocked by #N`, repeated again and again;
- in `<state>/core/facts.json`, under `references` → the task's reference → `facts` → `blocked`: the list of blocker numbers.

This is not a stuck task: it moves when the blocker's PR merges (or the blocker closes). Look at the blocker `#N` instead: its PR,
its checks and its review.
