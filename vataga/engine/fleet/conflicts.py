"""The hub's references that more than one machine has begun or holds.

`<state>/fleet/conflicts.json` keeps, per reference, the machines seen and when the conflict was first noted. It is
read and written under `store.locked`. A file that cannot be read, or has another version, raises `ValueError` or
`OSError`: it is never read as empty.
"""
from . import store

NAME = "conflicts.json"
VERSION = 1


def load(root):
    data = store.read(root, NAME, None)
    if data is None:
        return {}
    if data["version"] != VERSION:
        raise ValueError(f"{NAME} has another version")
    return data["conflicts"]


def save(root, found):
    store.write(root, NAME, {"version": VERSION, "conflicts": found})


def note(state, reference: str, machines: list[str]) -> bool:
    """Record that `machines` contend for `reference`; True when the reference had no conflict. A later note adds the
    machines not yet named and keeps `first`."""
    with store.locked(state) as root:
        found = load(root)
        row = found.get(reference)
        known = [] if row is None else row["machines"]
        merged = sorted({*known, *machines})
        if merged != known:
            found[reference] = {"machines": merged, "first": store.now_text() if row is None else row["first"]}
            save(root, found)
        return row is None


def all(state) -> dict[str, dict]:
    with store.locked(state) as root:
        return load(root)


def clear(state, reference: str) -> None:
    with store.locked(state) as root:
        found = load(root)
        if found.pop(reference, None) is not None:
            save(root, found)
