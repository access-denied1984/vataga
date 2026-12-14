# Superpowers by role: inventory

Which superpowers skill (7.0.2) each shipped role keeps. `roles.<r>.skills` in `vataga/shipped/defaults.toml` follows this note.

## Method and limits

- Transcripts: the engine's run logs (`<state>/agents/*/out.jsonl`), taken 2026-12-14 for the 14 days before. The oldest is from 2026-12-08, when the
  engine moved to this machine; no role transcript of the earlier days was found here.
- Runs: `worker` 646 (522 claude, 103 codex, 21 hermes), `reviewer` 688, `orchestrator` 112, `qa` 2; `fixer`, `pr reviewer`, `triage` and `splitter` 0.
  Eight runs of an `architect` role are not counted: no such role is shipped.
- A cell `L/C`: `C` runs asked for the skill (the Skill tool, `skill_view`, or reading its `SKILL.md`), in `L` of them its text arrived. `0`: no run asked.
- The calls of the kept skills were ordered by the role's prompt, so they show what loads, not what a role would choose.

## Calls and verdicts

| Skill | worker | fixer | reviewer | pr reviewer | qa | triage | orchestrator | splitter |
|---|---|---|---|---|---|---|---|---|
| test-driven-development | keep 114/389 | keep 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| systematic-debugging | keep 112/327 | keep 0 | drop 0 | drop 0 | drop 0 | keep 0 | drop 0 | drop 0 |
| verification-before-completion | keep 96/336 | keep 0 | drop 92/613 | drop 0 | keep 0/2 | keep 0 | drop 0 | drop 0 |
| receiving-code-review | drop 0 | keep 0 | drop 91/617 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| brainstorming | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| writing-plans | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| executing-plans | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| subagent-driven-development | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| dispatching-parallel-agents | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| using-git-worktrees | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| finishing-a-development-branch | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| requesting-code-review | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| writing-skills | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| diagnosing-superpowers | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |
| using-superpowers | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 | drop 0 |

## Kept

| Skill | Roles, reason | Conflicts that stay (the role's rule must win) |
|---|---|---|
| test-driven-development | worker, fixer: they change behaviour and their rules ask for a test first | worker, fixer: "Run the tests of the files you changed and of what uses them"; the skill: "run the project's test command ... even when your task named only one test file" |
| systematic-debugging | worker, fixer fix failures; triage: "Find the cause: the line or the rule that makes it happen" | triage: "You do not fix anything: no edits to the code, no commit, no push" and "the failing test is written by the task that fixes it"; the skill's phase 4 creates the test and fixes. Kept for phases 1-3 |
| verification-before-completion | worker, fixer, triage, qa: each reports a result that a command or a walk must show (qa: "A `Then` step passes only on evidence you saw") | worker, fixer: "Execute the FULL command" is the command that proves the claim, not the whole suite |
| receiving-code-review | fixer: its whole work is answering review threads. New for it: no run yet | fixer: "do not push it, do not touch the code host or the tracker"; the skill replies with `gh api`. "Ask before assuming" goes through the verdict `ask_owner` |

## Dropped

| Skill | Reason | Role rules it conflicts with |
|---|---|---|
| test-driven-development | the other roles write no code | reviewer: "Read-only: no edits"; pr reviewer: "Change nothing"; qa: "You write no code"; triage: "You do not fix anything"; orchestrator, splitter: "Read-only" |
| systematic-debugging | reviewer and pr reviewer judge a diff; qa reports failures; orchestrator and splitter decide | reviewer: "Findings come from reading, not running"; qa: "Do not repair a failure"; orchestrator, splitter: "Read-only" |
| verification-before-completion | reviewer, pr reviewer report findings, not finished work; orchestrator, splitter decide by reading | reviewer: "Findings come from reading, not running"; the skill: "If you haven't run the verification command in this message, you cannot claim it passes" |
| receiving-code-review | for the one who gets a review. reviewer and pr reviewer give it; worker's own rule covers findings ("state the root cause of each, reread the module") and the skill would load on every first run too | pr reviewer: "no posting"; qa: "Do not ask the owner a question" |
| brainstorming | asks a person to choose and approve; a role runs alone and its task is the approved design | qa, splitter: "Do not ask the owner a question"; orchestrator: "the owner is asked only what only the owner can decide"; the skill: "Get their approval of that doc" |
| writing-plans, executing-plans | the card is the plan; a worker that finds it too big answers `split` | worker: "write no code and complete the task with ... `split`"; splitter, orchestrator, reviewer: "Read-only" |
| subagent-driven-development, dispatching-parallel-agents | one agent per step; the engine runs the parallel work and the review | worker: "You implement one card"; reviewer: "you read code and Git history" |
| using-git-worktrees | the engine makes the worktree | worker, fixer: "Write only in your worktree" |
| finishing-a-development-branch | the engine pushes, opens and merges the PR | worker: "No tracker, no other branches, no merges"; fixer: "do not push it"; the skill: "Run the project's full test suite" |
| requesting-code-review | the workflow has a `reviewer` step | worker: "request the review again" means the workflow's next step, not a subagent |
| writing-skills, diagnosing-superpowers | no role writes skills or debugs superpowers | none beyond the read-only rules above |
| using-superpowers | the bootstrap; the role's list is in its prompt | every role: "IF A SKILL APPLIES TO YOUR TASK, YOU DO NOT HAVE A CHOICE" widens the set the settings chose |

## Bootstrap, per client

Live probes on 2026-12-14 (claude 2.1.346, codex-cli 0.177.4, Hermes 1.0.2), each asked to load the worker's three skills and `receiving-code-review`.

| Client | Without the bootstrap, do the role's skills load? | Verdict |
|---|---|---|
| claude, the plugin as this machine has it (disabled) | No: none listed, four times `Unknown skill`. 1251 role runs listed no superpowers skill; a part of them read the file instead | no bootstrap runs, and the skills do not load natively |
| claude, plugin enabled | Yes, with the bootstrap (one `SessionStart` hook) | - |
| claude, a copy of the plugin without `hooks/`, given by `--plugin-dir` | Yes, all four, no bootstrap | the bootstrap can be dropped this way; nothing in the engine sets it up yet |
| codex | Yes, by reading `~/.codex/.tmp/plugins/plugins/superpowers/skills/*/SKILL.md`; no bootstrap text. A first probe at low effort searched other folders only and found none; a second at medium effort found all four. Role runs: every run that asked got the text | dropped already |
| hermes (profile `claude-personal`) | Partly: `test-driven-development` and `systematic-debugging` load (Hermes's own copies); `verification-before-completion` and `receiving-code-review` are `not found`. No superpowers plugin in the role profiles, no bootstrap text | no bootstrap to drop; two skills are missing |

So on claude most role runs never got their skills (worker TDD: 53 of 328 runs that asked), and on hermes `verification-before-completion` never arrived.
The check `skills_missing` passes in both cases: it looks for the files on disk, not for what the client can load.
