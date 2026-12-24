"""The facts a result counts only for (`per`), and the digest of the work an entry recorded."""
import hashlib
from dataclasses import dataclass
from typing import Callable


def work_digest(triples):
    """A short digest of the (thread id, comment id, updated) triples, order-free; "" when there are none."""
    if not triples:
        return ""
    return hashlib.sha256("\n".join("\0".join(map(str, t)) for t in sorted(triples)).encode()).hexdigest()[:16]


def new_work(needs_work, journal):
    """The triples of `needs_work` the snapshot of the round's last entry that has one does not hold (all when none has)."""
    snapshot = next((e["snapshot"] for e in reversed(journal) if "snapshot" in e), {})
    return tuple(t for t in needs_work if (snapshot.get(t[0]) or {}).get(t[1]) != t[2])


@dataclass(frozen=True)
class Per:
    """A fact a result may count only for: its `value` now (from the facts and the round's entries), what an entry `recorded` instead (None: the value
    itself) and whether an owner's answer to a question is refused when it changed (`answers_stale`; `setup` is not: the step runs again after the answer)."""
    value: Callable
    recorded: Callable | None = None
    answers_stale: bool = True
    applies: Callable = lambda facts: True       # (facts) -> whether an entry records the fact at all (`setup`: only where the repository has a command)
    at_end: bool = False                         # a role changes it by its work (`commit`): its result records the value at its end, not at its start

    def __call__(self, facts, journal):
        return self.value(facts, journal)

    def recorded_value(self, facts, journal):
        return (self.recorded or self.value)(facts, journal)


def clean_merges(journal):
    """`{commit: data}` of the merges of the base the engine itself made and found clean: its own entries carry `clean_of`, `base_commit`
    and `fork` besides the merge `commit`. What a role wrote does not count."""
    found = {}
    for entry in journal:
        data = entry.get("data") if isinstance(entry, dict) and entry.get("source") == "engine" and entry.get("result") == "ok" else None
        if isinstance(data, dict) and all(data.get(key) for key in ("commit", "clean_of", "base_commit", "fork")):
            found[data["commit"]] = data
    return found


def resolutions(journal):
    """`{commit: resolution}` of the resolutions of a conflict with the base the engine recorded in `data.resolution`: `{of, base_commit, fork, commit}`, the head
    before the merge, the commit of the base taken in, where `of` had left the base and the head the resolution ended at. The engine takes the key out of what a role
    wrote."""
    found = {}
    for entry in journal:
        data = entry.get("data") if isinstance(entry, dict) else None
        made = data.get("resolution") if isinstance(data, dict) else None
        if isinstance(made, dict) and all(made.get(key) for key in ("commit", "of", "base_commit", "fork")):
            found[made["commit"]] = made
    return found


def stepped_back(fork, head, journal):
    """`(fork, head, resolved)` with the merges of the base the head is made of stepped over: while the head is a clean merge or a resolution whose base commit is
    the fork, both go back to where that merge found them. `resolved`: the resolutions stepped over, the oldest first."""
    merges, resolved_at, seen, resolved = clean_merges(journal), resolutions(journal), set(), []
    while head not in seen:
        seen.add(head)
        if head in merges and merges[head]["base_commit"] == fork:
            fork, head = merges[head]["fork"], merges[head]["clean_of"]
        elif head in resolved_at and resolved_at[head]["base_commit"] == fork:
            made = resolved_at[head]
            resolved.insert(0, made)
            fork, head = made["fork"], made["of"]
        else:
            break
    return fork, head, resolved


def _recorded_last(journal, fact):
    return next((e["per"][fact] for e in reversed(journal) if isinstance(e, dict) and fact in (e.get("per") or {})), None)


def resolution_name(made):
    return f"{made['of']}..{made['commit']}"


def change_value(facts, journal):
    """`<fork>..<head>`: where the task left its base and the last commit of its own work. A head the base holds already (nothing of its own to name) keeps the change recorded last."""
    fork, head, _ = stepped_back(facts.fork, facts.head, journal)
    if head and fork == head:
        kept = _recorded_last(journal, "change")
        if kept:
            return kept
    return f"{fork or ''}..{head or ''}"


def resolution_value(facts, journal):
    """`<of>..<commit>` of each resolution the head is made of, "" with none. A head the base holds already keeps the value recorded last, as `change` does."""
    fork, head, resolved = stepped_back(facts.fork, facts.head, journal)
    if head and fork == head:
        kept = _recorded_last(journal, "resolution")
        if kept is not None:
            return kept
    return " ".join(map(resolution_name, resolved))


def own_commit_value(facts, journal):
    """The local commit without the clean merges on top of it."""
    commit, merges, seen = facts.commit, clean_merges(journal), set()
    while commit in merges and commit not in seen:
        seen.add(commit)
        commit = merges[commit]["clean_of"]
    return commit


PER = {      # fact -> its registry entry
    "head": Per(lambda facts, journal: facts.head),
    "commit": Per(lambda facts, journal: facts.commit, at_end=True),
    "remote_head": Per(lambda facts, journal: facts.remote_head),
    "change": Per(change_value),
    "resolution": Per(resolution_value),
    "own_commit": Per(own_commit_value, at_end=True),
    "threads": Per(lambda facts, journal: work_digest(new_work(facts.needs_work, journal)), lambda facts, journal: ""),      # an entry records "": its generation's work is its snapshot
    "setup": Per(lambda facts, journal: facts.setup_mark, answers_stale=False, applies=lambda facts: not facts.no_setup),
    "members": Per(lambda facts, journal: facts.members_set),
}


def entry_value(entry, fact):
    """The value of `fact` an entry recorded (`head` has its own key). An entry without `resolution` was written before resolutions were recorded: it had none."""
    return entry.get("head") if fact == "head" else (entry.get("per") or {}).get(fact, "" if fact == "resolution" else None)


def recorded_value(fact, facts, journal):
    return PER[fact].recorded_value(facts, journal)
