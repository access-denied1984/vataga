"""The name of a task's branch: made once by the round's step `branch`, journalled in its result (`data.name`), read from the journal after.

A title renamed in the tracker never moves a branch. The step is found by its tag `target_journal` (as the target is), not by the node's name;
`flow` is the task's workflow. Pure: nothing here reads a port.
"""
import re

from typing import Callable

from .flow import tagged
from .rounds import begun, last_ended, restart_cut, restarts

TAG = "target_journal"
PLAIN = re.compile(r"[A-Za-z]")


def slug(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:limit].strip("-")


def name_of(number: int | str, title: str, template: str, fallback: str) -> str:
    """The branch name of `number` titled `title`: `template` with the slug of the title when the title has at least one letter and every
    letter in it is one of a-z and A-Z, else `fallback`. An epic's id may be text (`id_pattern`)."""
    letters = [char for char in title or "" if char.isalpha()]
    if letters and all(PLAIN.fullmatch(char) for char in letters) and (found := slug(title)):
        return template.format(number=number, slug=found)
    return fallback.format(number=number)


def kept(entry) -> bool:
    """Whether `entry` is an owner's restart that keeps the branch."""
    return restarts(entry) and entry.get("keep_branch") is True


def cut_of(entries: list[dict]) -> int | None:
    """The index after the last restart that did not keep the branch; None when there is none."""
    found = max((i for i, e in enumerate(entries) if restarts(e) and not kept(e)), default=None)
    return None if found is None else found + 1


def _named(flow, entries: list[dict], key: str) -> list[dict]:
    return [e for e in tagged(flow, entries, TAG, "ok") if (e.get("data") or {}).get(key)]


def _read_from(flow, entries: list[dict]) -> list[dict]:
    """The entries the round's name is read from. A restart that keeps the branch, after fresh rounds that stopped before they named one, keeps
    the last name the journal holds: those restarts and what follows them are dropped."""
    cut = cut_of(entries)
    if cut is None or not any(kept(e) for e in entries[cut:]):
        return entries
    while cut is not None and not _named(flow, entries[cut:], "name"):
        entries = entries[:cut - 1]
        cut = cut_of(entries)
    return entries


def branch_of(flow, entries: list[dict]) -> str | None:
    """The round's journalled name: the last `data.name` since the last restart that did not keep the branch; with no such restart, the last
    `data.name`, else the `branch` of the first entry that names one (a task begun before the names were journalled); None when there is none.
    See `_read_from` for a kept branch after a fresh round that named none."""
    entries = _read_from(flow, entries)
    cut = cut_of(entries)
    if cut is not None:
        found = _named(flow, entries[cut:], "name")
        return found[-1]["data"]["name"] if found else None
    found = _named(flow, entries, "name")
    if found:
        return found[-1]["data"]["name"]
    return next((e["branch"] for e in entries if isinstance(e.get("branch"), str) and e["branch"]), None)


def base_of(flow, entries: list[dict]) -> str | None:
    """`data.base` of the round's step `branch` (the branch it started on), else None."""
    found = _named(flow, entries[last_ended(entries) + 1:], "base")
    return found[-1]["data"]["base"] if found else None


def n_of(flow, entries: list[dict]) -> int:
    """`data.n` of the step `branch`, kept across a restart that keeps the branch; 1 when the step says none."""
    entries = _read_from(flow, entries)
    cut = cut_of(entries)
    found = tagged(flow, entries[cut or 0:], TAG, "ok")
    n = (found[-1].get("data") or {}).get("n") if found else None
    return n if isinstance(n, int) and n > 0 else 1


def _first_name(flow, entries: list[dict]) -> str | None:
    """The first `data.name` the step `branch` journalled, else the `branch` of the first entry that names one."""
    named = _named(flow, entries, "name")
    if named:
        return named[0]["data"]["name"]
    return next((e["branch"] for e in entries if isinstance(e.get("branch"), str) and e["branch"]), None)


def fresh_name(flow, entries: list[dict], template: str, number: int, exists: Callable[[str], bool]) -> tuple[str, int] | None:
    """`(name, n)` of a fresh round: `template` over the task's first name (`{name}`) and the round's number `{n}`, one more than the last fresh
    round's (2 for the first); a name `exists` (on the remote) is skipped. The first name is read (`_first_name`) from the entries
    before the first restart that did not keep the branch, else from the whole journal (a later round's name is not the task's first); None when the task never had a branch: there is nothing to be fresh from."""
    steps = tagged(flow, entries, TAG, "ok")
    cut = next((i for i, e in enumerate(entries) if restarts(e) and not kept(e)), len(entries))
    first = _first_name(flow, entries[:cut]) or _first_name(flow, entries)
    if first is None:
        return None
    n = max([1, *((e.get("data") or {}).get("n") or 1 for e in steps)]) + 1
    if "{n}" not in template and exists(template.format(name=first, number=number)):
        template += "-r{n}"         # a template without the number names one branch only: the search for a free name must end
    while exists(name := template.format(name=first, n=n, number=number)):
        n += 1
    return name, n


def replaced_of(flow, entries: list[dict]) -> list[str]:
    """The branches the fresh round replaces: every distinct name the journal holds before the last restart that did not keep the branch,
    oldest first. A round that stopped after it named its branch and before `close replaced PR` leaves its name here too, with its PR to close.
    Empty with no such restart, after a later restart that kept the branch (that round replaces nothing), or when the task never had a branch."""
    cut = cut_of(entries)
    if cut is None or any(kept(e) for e in entries[cut:]):
        return []
    before = entries[:cut - 1]
    names = [e["data"]["name"] for e in _named(flow, before, "name")]
    if not names and (legacy := _first_name(flow, before)):
        names = [legacy]
    return list(dict.fromkeys(names))


def begun_since_restart(entries: list[dict], on_end: str | None) -> bool:
    """Whether the current round has begun since the last owner restart."""
    return begun(entries[restart_cut(entries):], on_end)
