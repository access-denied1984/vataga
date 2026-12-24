"""The finding of a failure of the engine itself: where it is, what it says and when a cause is a new one."""
from fnmatch import fnmatchcase


def raised_at(frames: list[tuple[str, int]], helpers: list[str]) -> str | None:
    """`file:line` of the innermost of `frames` (outermost first) whose file no glob of `helpers` matches, else None. A helper is passed over:
    else every failed git command would be one place."""
    return next((f"{path}:{line}" for path, line in reversed(frames) if not any(fnmatchcase(path, glob) for glob in helpers)), None)


def finding_of(key: str) -> tuple[str, str]:
    """`(seen, why)` of the finding of the cause `key`. Both depend on the key alone: the same cause coming back is the same finding."""
    return (f"a step of the engine raised and its tasks wait for repair ({key})",
            "the step raises again on every try until the code of the engine is repaired")


def is_new(waits: list[str], filed: list[str]) -> bool:
    """Whether the cause of `waits` has no finding yet: none of them is a wait (`filed`) a finding was already entered for. A task that
    joins a cause, and a repair that does not cure it, file nothing more; a failure that comes back after every wait ended does."""
    return not set(waits) & set(filed)


def settle(recorded: dict[str, list[str]], waits: list[str], looked: set[str], served: set[str]) -> tuple[bool, dict[str, list[str]]]:
    """`(new, changed)` for a cause whose waits are `recorded` by repository, after a reader found `waits` (`repository#task@entry`) in the
    repositories `looked`: whether the cause needs a finding, and the repositories whose record changes, with their waits. A reader ends only
    the waits of the repositories it looked at: those of another one it did not look at stand while it is `served`."""
    found = {}
    for wait in waits:
        found.setdefault(wait.rpartition("#")[0], []).append(wait)
    elsewhere = [wait for repository, kept in recorded.items() if repository in served - looked for wait in kept]
    filed = [wait for kept in recorded.values() for wait in kept]
    changed = {repository: sorted(found.get(repository, [])) for repository in sorted({*recorded, *found})
               if (repository in looked or repository not in served) and set(recorded.get(repository, [])) != set(found.get(repository, []))}
    return bool(waits) and is_new([*waits, *elsewhere], filed), changed
