# Contexts

Each context of vataga, its kind and the module that holds its code (`docs/adr/0002-new-code-by-context.md`).
A module has the layers `domain`, `application` and `adapters`; the boundary check reads this file.

| Context | Kind | Module | What it is |
|---|---|---|---|
| plan | supporting | `vataga/plan` | the owner's plan in the tracker: goals, horizons, filing an issue, handing a task to the engine |
| questions | core | `vataga/questions` | a role's question and its answer: which question and which answer are valid, which option ids are the engine's, what a role run is told of the answers of its round (`docs/adr/0003-a-question-reaches-whoever-can-answer-it.md`) |

## Planned

Contexts designed by an accepted ADR whose code is not written yet. A module here may be absent; once its folder exists
it is checked like a module of the table above.

| Context | Kind | Module | What it is |
|---|---|---|---|
| dispatch | core | `vataga/dispatch` | who steps which task when: the events, the ready tasks, the leases and their executors, the ends of runs (`docs/adr/0015-work-is-pulled-under-a-lease.md`) |
| intake | supporting | `vataga/intake` | what the core knows of the outside world: the sources, their budgets and passes, the cache, the webhooks (`docs/adr/0016-a-source-reads-within-its-budget.md`) |
| findings | supporting | `vataga/findings` | what a finding is: its place, whether a role's finding restates a failed test of its task, which known finding covers it (`docs/adr/0014-a-finding-is-entered-once-per-place.md`) |

## Legacy

Code written before the contexts. It is not checked and moves into a module only when it is reworked heavily anyway.

- `vataga/engine`
- `vataga/agents`
- `vataga/accounts`
- `vataga/adapters`
- `vataga/client`
- `vataga/common`
- `vataga/ports`
- `vataga/settings`
- `vataga/shipped`
- `vataga/web`
- `vataga/cli.py`
- `vataga/__init__.py`
- `vataga/__main__.py`
