"""Who writes to a repository (T1): the one machine whose write ledger admits every protected outside write of it.

The hub resolves it once, on first use, and keeps it in `<state>/fleet/writers.json` (`{repository: machine}`):
`repositories.<r>.writer` when set, else the repository's only allowed machine, else the hub. A later change of the
setting does not move it. A file that cannot be read raises: it is never resolved anew over what is there.
"""
from . import placement, store

NAME = "writers.json"


def writer_of(state, loaded, repository: str, hub_name: str) -> str:
    """The writer of `repository`; `loaded` are the settings with that repository's layer."""
    with store.locked(state) as root:
        rows = store.read(root, NAME, {})
        if repository not in rows:
            allowed = placement.may(loaded, hub_name, repository)
            rows[repository] = (loaded.value(f"repositories.{repository}.writer")
                                or (allowed[0] if len(allowed) == 1 else hub_name))
            store.write(root, NAME, rows)
        return rows[repository]


def table(state) -> dict[str, str]:
    """The writers resolved so far."""
    with store.locked(state) as root:
        return store.read(root, NAME, {})
