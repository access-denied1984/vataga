# Contexts

Each context of vataga, its kind and the module that holds its code (`docs/adr/0002-new-code-by-context.md`).
A module has the layers `domain`, `application` and `adapters`; the boundary check reads this file.

| Context | Kind | Module | What it is |
|---|---|---|---|
| plan | supporting | `vataga/plan` | the owner's plan in the tracker: goals, horizons, filing an issue, handing a task to the engine |
| questions | core | `vataga/questions` | a role's question and its answer: which question and which answer are valid, which option ids are the engine's, what a role run is told of the answers of its round (`docs/adr/0003-a-question-reaches-whoever-can-answer-it.md`) |
| failures | core | `vataga/failures` | a failed check of a head: which failed tests are the task's, which are flaky and which are red on the base; the words that skip a test and the texts of the findings and of the notice `base red` (`docs/adr/0009-a-task-answers-only-for-its-own-failures.md`) |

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
