# vataga

An orchestrator for AI coding agents. vataga takes a task from the tracker to the merge: one agent writes, another reviews,
the checks run, and the owner is asked for what only the owner decides. It keeps the work inside the limits of your
subscriptions.

It is a deterministic program: it does not run a model itself. The writing and the review are runs of the agents you
already use, each started by its adapter (see [Agents](#agents)).

## What it does

- Takes tasks from the queue in your order: makes the branch and its worktree, runs the agents, pushes, opens the pull
  request and reads its checks.
- Splits the work by role. One agent writes, another reviews; each role has its own instructions, models and effort.
- Runs a role on the first of its models that is within its limits, so work goes on when one subscription is used up.
- Stops review loops with a round limit that lives in settings, not in a prompt.
- Asks before the merge. A repository can give a standing yes (`merge_without_owner`).
- Keeps a journal of every task (runs, reviews, checks, answers, merge) and shows it on a local page.

The process itself is settings: its steps, the conditions between them, the roles and what waits for the owner.

## Roles

| Role | Does |
| --- | --- |
| Worker | Does the task on its own branch |
| Reviewer | Reviews the change and answers with a verdict |
| QA | Checks the result on a running copy of the project, where the repository asks for it |
| Orchestrator | Answers the questions of a task before the owner, where the repository asks for it |
| Fixer | Works through the comments on a pull request |
| PR reviewer | Drafts a review of somebody else's pull request |
| Triage, splitter | Look into a finding; turn leftover work into tasks |

## Requirements

- Python 3.11 or newer
- An agent from the list below, signed in
- A repository whose tasks are GitHub or Forgejo issues, or a [tracker plugin](docs/engine-trackers.md)

## Agents

An agent works through its adapter. Adapters today: Claude Code, Codex, [Hermes Agent](https://hermes-agent.nousresearch.com/docs).

## Usage

```bash
vataga --help                      # every command
vataga engine core                 # keep the queue and move the tasks on
vataga engine queue                # the queue: mode, parallel and the tasks in the owner's order
vataga engine tasks                # each task: its step, since when, its PR
vataga engine inbox                # what the engine asks of the owner
```

The engine's settings are described in [`docs/engine-settings.md`](docs/engine-settings.md).

## Documentation

[`docs/engine-operations.md`](docs/engine-operations.md), [`docs/engine-settings.md`](docs/engine-settings.md), [`docs/engine-trackers.md`](docs/engine-trackers.md),
[`docs/adapters/`](docs/adapters), [`product/glossary.md`](product/glossary.md).

## License

MIT, see [`LICENSE`](LICENSE).
