"""A pass reads its lists whole and fills what they answer, then what is wanted and stale, each once
(`docs/adr/0016-a-source-reads-within-its-budget.md` decision 4)."""
from typing import Callable

from vataga.intake.domain.cache import Key, lifetime, stale


def apply_read(store, source: str, key: Key, value, etag: str | None, now: float, answered: dict[Key, object]) -> list[tuple[str, str]]:
    """The entry of `key` read now, and the entries the read answers (a list's single reads), all fresh. Returns `(reference, "changed" | "read")`:
    `changed` for each task that read an entry whose value differs from the cached one, `read` for each task that waited for one that did not;
    a task that is both is `changed`."""
    made: dict[str, str] = {}
    for entry_key, entry_value, entry_etag, listed in [(key, value, etag, False), *((k, v, None, True) for k, v in answered.items())]:
        before = store.entry(entry_key)
        store.put(entry_key, source, entry_value, entry_etag, now, listed=listed)
        if before is not None and before.value != entry_value:
            for reference in store.readers(entry_key):
                made[reference] = "changed"
        for reference in store.drop_wanted(entry_key):
            made.setdefault(reference, "changed" if before is None or before.value != entry_value else "read")
    return sorted(made.items())


def is_stale(store, key: Key, now: float, max_age: int, poll_interval: int | None = None) -> bool:
    entry = store.entry(key)
    if entry is None:
        return True
    age = lifetime(key, entry.value, max_age, max_age if poll_interval is None else poll_interval)
    return stale(entry.read_at, entry.listed_at, entry.stale, now, age)


def plan_pass(store, source: str, lists: list[Key], now: float, max_age: int = 900, poll_interval: int | None = None,
              belongs: Callable[[Key, str], bool] | None = None) -> list[Key]:
    """The lists, then the wanted keys that are missing or stale, each once. `belongs(key, reference)`: whether the source serves what the
    task waits for (default: the entry is the source's, or there is none)."""
    planned = list(dict.fromkeys(lists))
    for key, reference in store.wanted():
        if key in planned:
            continue
        if belongs is not None:
            if not belongs(key, reference):
                continue
        elif (entry := store.entry(key)) is not None and entry.source != source:
            continue
        if is_stale(store, key, now, max_age, poll_interval):
            planned.append(key)
    return planned


def marked(store, lists: list[Key]) -> bool:
    """Whether an event marked one of the lists a pass reads stale: the pass comes before its interval."""
    return any((entry := store.entry(key)) is not None and entry.stale for key in lists)
