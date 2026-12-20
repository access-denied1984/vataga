"""How the runs of a journal ended: the pairing of a start with its end, and the judging of a producer run by its review.

`pairs` is the engine's own pairing by `(step, token)` (`run.unfinished` reads it); `runs` lists the agent runs of one journal.
"""
from dataclasses import dataclass
from datetime import datetime

from . import entries as entries_module


@dataclass(frozen=True)
class Run:
    ref: str
    machine: str
    role: str
    step: str
    model: str                          # "<provider>:<name>"
    started: datetime | None
    ended: datetime | None
    end: str                            # "result" | "stopped" | "aborted" | "going"
    result: str | None                  # the role's own verdict or "failed"
    judged: str | None                  # "accepted" | "rejected" | None; producer runs only


def pairs(entries):
    """`[(start index, end index or None, end kind)]` of every `started` entry, in the order they began. An entry of the step and the token ends
    every start open under that key: a `step` entry is a `result`, an `aborted` entry an `aborted`. The stop of the owner
    (`{action: stop, aborted: [step, ...]}`) ends every start of each step it lists, whatever its token: `stopped` with `source` `owner`,
    else `aborted`. A `released` entry (`{released: step, handle, ...}`) ends the start of its step, token and handle: `released`."""
    open_ = {}                          # (step, token) -> indices of its open starts
    found = []
    for index, entry in enumerate(entries):
        token = entries_module.token_of(entry)
        if "started" in entry:
            found.append([index, None, "going"])
            open_.setdefault((entry["started"], token), []).append(len(found) - 1)
            continue
        if isinstance(entry.get("aborted"), list):
            kind = "stopped" if entry.get("source") == "owner" else "aborted"
            keys = [key for key in open_ if key[0] in entry["aborted"]]
        elif entry.get("step"):
            kind, keys = "result", [(entry["step"], token)]
        elif isinstance(entry.get("released"), str):        # the run was given back after the owner paused its provider (L8)
            kind, keys = "released", [(entry["released"], token)]
        elif entry.get("aborted"):
            kind, keys = "aborted", [(entry["aborted"], token)]
        else:
            continue
        for key in keys:
            slots = open_.pop(key, [])
            for slot in slots:
                if kind == "released" and entries[found[slot][0]].get("handle") != entry.get("handle"):
                    open_.setdefault(key, []).append(slot)
                else:
                    found[slot][1:] = [index, kind]
    return [tuple(item) for item in found]


def _at(entry):
    try:
        return datetime.fromisoformat(entry["at"])
    except (KeyError, ValueError, TypeError):
        return None


def _judge(entries, after, commit, loaded):
    """`accepted` / `rejected` by the first result after `after` of a review step on `commit` that is a verdict on the work; None when none."""
    steps = loaded.value("report.review_steps", [])
    for entry in entries[after + 1:]:
        step = entry.get("step")
        if step not in steps or "result" not in entry or entry.get("head") != commit:
            continue
        if entry["result"] in loaded.value(f"roles.{step}.passes", []):
            return "accepted"
        if entry["result"] in loaded.value(f"roles.{step}.rejects", []):
            return "rejected"
    return None


def runs(entries, loaded, ref, machine=""):
    """The agent runs of one journal: a `started` entry with `runs == "agent"` and a `handle`."""
    producers = loaded.value("report.models.producers", [])
    found = []
    for first, last, kind in pairs(entries):
        entry = entries[first]
        if entry.get("runs") != "agent" or not entry.get("handle"):
            continue
        closing = entries[last] if last is not None else {}
        role = entry.get("role") or entry["started"]
        result = closing.get("result") if kind == "result" else None
        judged = None
        if result is not None and role in producers:
            data = closing.get("data")
            commit = (data.get("commit") if isinstance(data, dict) else None) or closing.get("head")
            if commit:
                judged = _judge(entries, last, commit, loaded)
        found.append(Run(ref, machine, role, entry["started"], entry.get("model", ""), _at(entry), _at(closing) if closing else None,
                         kind, result, judged))
    return found
