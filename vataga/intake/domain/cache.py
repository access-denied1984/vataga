"""What the core knows of the outside world: the key of a read, when an entry is stale, and the wait of a step for a fact. Nothing here reads or writes."""
import json
from dataclasses import dataclass

NO_CHECKS = "none"
NOT_FINAL = ("pending", "unknown")      # the checks of a head, a PR whose mergeable state is not known yet


@dataclass(frozen=True)
class Key:
    """A read: the port (`tracker`, `host` or `git`), the method and its arguments (`tracker.task(12)`), and the repository whose port it is:
    two repositories ask the same of different places, so they share no entry."""
    port: str
    method: str
    args: tuple = ()
    repository: str = ""

    def text(self) -> str:
        return json.dumps([self.port, self.method, list(self.args), self.repository], separators=(",", ":"))

    @classmethod
    def of(cls, text: str) -> "Key":
        port, method, args, repository = json.loads(text)
        return cls(port, method, tuple(args), repository)


class NeedsFacts(BaseException):
    """A cached read of a missing or stale entry: the step waits for `source` to read `keys`. A `BaseException`, so that no
    `except Exception` around a port call swallows it."""

    def __init__(self, source: str, keys: list[Key]):
        super().__init__(source, list(keys))
        self.source, self.keys = source, list(keys)


def stale(read_at: float, listed_at: float | None, marked: bool, now: float, max_age: int) -> bool:
    """An entry is stale when an event or a write marked it, or when it is older than `max_age` and no list read since answered it."""
    return marked or now - max(read_at, listed_at or 0.0) > max_age


def lifetime(key: Key, value, max_age: int, poll_interval: int) -> int:
    """How long an entry of `key` holding `value` is fresh: `max_age`, or `poll_interval` for a value that says it is not final (the checks
    `pending`, or `none` for no checks yet; a PR whose mergeable state is unknown) for the head of a branch, which moves while work goes on, and for what the git remote had fetched."""
    if key.port == "git" or (key.method == "branch_head" and key.port == "host"):
        return poll_interval
    if isinstance(value, str) and value in NOT_FINAL:
        return poll_interval
    if key.method == "checks" and value == NO_CHECKS:       # a head the host shows no checks of yet: they may appear
        return poll_interval
    if getattr(value, "mergeable", True) is None:
        return poll_interval
    return max_age
