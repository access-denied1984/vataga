"""Who writes to a repository (T1): the one machine whose write ledger admits every protected outside write of it.

The hub resolves it once, on first use, and keeps it in `<state>/fleet/writers.json` (`{repository: machine}`):
`repositories.<r>.writer` when set, else the repository's only allowed machine, else the hub. When that rule later names
another machine, the table changes only once the old writer's ledger is handed over (`Hub.hand_over_writers`). A file that
cannot be read raises: it is never resolved anew over what is there.

`<state>/fleet/handoffs.json` holds the handoffs under way: `{repository: {to, sent, command, reason}}`. `sent`: the old
writer may have handed over to `to`, so the handoff is finished before the setting can name another one. `command`: the
`handoff` command whose answer is awaited.
"""
from . import placement, store

NAME = "writers.json"
HANDOFFS = "handoffs.json"


def resolved(loaded, repository: str, hub_name: str) -> str:
    """The machine the settings name as the writer of `repository`; `loaded` are the settings with its layer."""
    allowed = placement.may(loaded, hub_name, repository)
    return loaded.value(f"repositories.{repository}.writer") or (allowed[0] if len(allowed) == 1 else hub_name)


def writer_of(state, loaded, repository: str, hub_name: str) -> str:
    """The writer of `repository`; `loaded` are the settings with that repository's layer."""
    with store.locked(state) as root:
        rows = store.read(root, NAME, {})
        if repository not in rows:
            rows[repository] = resolved(loaded, repository, hub_name)
            store.write(root, NAME, rows)
        return rows[repository]


def table(state) -> dict[str, str]:
    """The writers resolved so far."""
    with store.locked(state) as root:
        return store.read(root, NAME, {})


def handoffs(state) -> dict[str, dict]:
    with store.locked(state) as root:
        return store.read(root, HANDOFFS, {})


def set_handoff(state, repository: str, row: dict | None) -> None:
    """Keep the handoff of `repository`; None drops it."""
    with store.locked(state) as root:
        rows = store.read(root, HANDOFFS, {})
        if rows.get(repository) == row:
            return
        if row is None:
            del rows[repository]
        else:
            rows[repository] = row
        store.write(root, HANDOFFS, rows)


def move(state, repository: str, to: str) -> None:
    """`to` is the writer of `repository` from now on; its handoff is over."""
    with store.locked(state) as root:
        rows = store.read(root, NAME, {})
        rows[repository] = to
        store.write(root, NAME, rows)
    set_handoff(state, repository, None)


def waiting(state) -> dict[str, str]:
    """`{repository: "handoff waiting: <reason>"}` of the handoffs under way."""
    return {repository: f"handoff waiting: {row['reason']}" for repository, row in handoffs(state).items()}
