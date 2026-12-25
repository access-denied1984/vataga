<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/readme-night.png">
  <img src="docs/brand/readme-day.png" alt="Kochet, a pixel rooster, stands on the edge of a task window: one agent wrote the code, another reviewed it, and the merge waits for you">
</picture>

# kochet

kochet is an orchestrator for coding agents. It runs on your machine and takes a task from issue to merge: one agent writes the
code, another reviews it, the checks run, and you are asked when a decision is yours.

It uses [the agents you already have](#agents) and runs no model itself.

*Kochet (ко́чет) is a Russian dialect word for a rooster. The picture shows the app we are building, with invented data; today's
page has the same tasks and questions and looks plainer.*

## How a task goes

1. **You queue it.** Put a label on an issue on GitHub or Forgejo.
2. **An agent writes it** on its own branch, in its own worktree.
3. **Another agent reviews it.** It can be the same agent in a fresh run or a different one. What it finds goes back to the writer, for a limited number of rounds.
4. **The checks run:** your CI on the pushed branch, your own command, or both.
5. **You say yes,** and it is merged. A repository can also be set to merge without asking.

## Your rules

You configure the process in TOML, for all repositories or for one:

- **The steps** and what leads from one to the next. A check on a running copy of your project can be one of them.
- **Who does what:** the instructions, the models and the effort of each role. When the first model is at its limit, the next
  one takes over.
- **What waits for you:** every merge, or only the decisions agents aren't allowed to make.
- **How much runs at once,** and at what hours.

Every key is described in [the settings](docs/engine-settings.md).

## What the agents can touch

Read this before the first run. By default the agent that writes code runs as your user with full access. A worktree keeps branches apart; it is not a sandbox. The client's mode is a
setting (`agents.<agent>.client.write_mode`). The [isolation](docs/engine-settings.md#isolation-the-boundary-a-role-runs-in) of
whole runs is not ready for work in git yet. Until it is, use a machine or an account where that access is fine.

## Start

For now kochet runs on Linux only. You need systemd, Python 3.11 or newer, git and one agent, signed in. For a repository on GitHub, also the
[GitHub CLI](https://cli.github.com), signed in.

**1. Install kochet**

```bash
git clone https://github.com/kochet-dev/kochet
python3 -m venv ~/.venvs/kochet
~/.venvs/kochet/bin/pip install ./kochet
export PATH="$HOME/.venvs/kochet/bin:$PATH"
```

**2. Add the skills.** The writer's instructions use Superpowers: run the line of your agent from [Agents](#agents).

**3. Name your repository** in `~/.config/kochet/engine.toml`:

```toml
[repositories.app]
path = "~/code/app"
tracker = "github:you/app"
engine = "new"              # hands the repository over to kochet

[repositories.app.statuses]
queue = "ready"             # the label status/ready puts an issue into the queue
taken = "in-progress"       # the label status/in-progress says it is being worked on
```

Create the labels `status/ready` and `status/in-progress` in the repository. kochet waits for your CI on the branches it pushes (`feat/**`). If none runs there, add
`checks_from = "command"` and `check = "pytest -q"`, or whatever checks your project, under `[repositories.app]`.

**4. Start it**

```bash
kochet engine providers     # which models are available now
kochet engine install       # writes the systemd unit
systemctl --user daemon-reload && systemctl --user enable --now kochet-core.service
kochet engine open          # the page with your tasks
```

Put `status/ready` on a small issue. It shows up on the page with its current step, and stops there when it needs you. Nothing is
merged without your yes unless you change that setting.

## Agents

An agent works through its adapter. These have one today:

| Agent | Its skills |
|---|---|
| [Claude Code](https://claude.com/claude-code) | `claude plugin install superpowers@claude-plugins-official` |
| [Codex](https://openai.com/codex) | `codex plugin add superpowers@openai-curated-remote` |
| [Hermes Agent](https://hermes-agent.nousresearch.com/docs) | `hermes plugins install obra/superpowers` |

## Documentation

[Settings](docs/engine-settings.md) · [Operating](docs/engine-operations.md) · [Tracker plugins](docs/engine-trackers.md) ·
[Agent adapters](docs/adapters/protocol.md) · [Glossary](product/glossary.md) · [Brand](docs/brand/README.md)

## License

[MIT](LICENSE)
