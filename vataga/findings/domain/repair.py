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
