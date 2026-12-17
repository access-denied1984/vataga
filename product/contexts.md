# Contexts

Each context of vataga, its kind and the module that holds its code (`docs/adr/0002-new-code-by-context.md`).
A module has the layers `domain`, `application` and `adapters`; the boundary check reads this file.

| Context | Kind | Module | What it is |
|---|---|---|---|
| plan | supporting | `vataga/plan` | the owner's plan in the tracker: goals, horizons, filing an issue, handing a task to the engine |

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
