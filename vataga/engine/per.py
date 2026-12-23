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
    """`{commit: data}` of the merges of the base the engine itself made and found clean (ADR 0018, decision 4): its own entries carry `clean_of`, `base_commit`
    and `fork` besides the merge `commit`. What a role wrote does not count."""
    found = {}
    for entry in journal:
        data = entry.get("data") if isinstance(entry, dict) and entry.get("source") == "engine" and entry.get("result") == "ok" else None
        if isinstance(data, dict) and all(data.get(key) for key in ("commit", "clean_of", "base_commit", "fork")):
            found[data["commit"]] = data
    return found


def stepped_back(fork, head, journal):
    """`(fork, head)` with the clean merges of the base the head is made of stepped over: while the head is a clean merge whose base commit is the fork, both go back
    to where that merge found them."""
    merges, seen = clean_merges(journal), set()
    while head in merges and head not in seen and merges[head]["base_commit"] == fork:
        seen.add(head)
        fork, head = merges[head]["fork"], merges[head]["clean_of"]
    return fork, head


def change_value(facts, journal):
    """`<fork>..<head>`: where the task left its base and the last commit of its own work. A head the base holds already (nothing of its own to name) keeps the change recorded last."""
    fork, head = stepped_back(facts.fork, facts.head, journal)
    if head and fork == head:
        kept = next((e["per"]["change"] for e in reversed(journal) if isinstance(e, dict) and (e.get("per") or {}).get("change")), None)
        if kept:
            return kept
    return f"{fork or ''}..{head or ''}"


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
    "own_commit": Per(own_commit_value, at_end=True),
    "threads": Per(lambda facts, journal: work_digest(new_work(facts.needs_work, journal)), lambda facts, journal: ""),      # an entry records "": its generation's work is its snapshot
    "setup": Per(lambda facts, journal: facts.setup_mark, answers_stale=False, applies=lambda facts: not facts.no_setup),
    "members": Per(lambda facts, journal: facts.members_set),
}


def entry_value(entry, fact):
    """The value of `fact` an entry recorded (`head` has its own key)."""
    return entry.get("head") if fact == "head" else (entry.get("per") or {}).get(fact)


def recorded_value(fact, facts, journal):
    return PER[fact].recorded_value(facts, journal)
