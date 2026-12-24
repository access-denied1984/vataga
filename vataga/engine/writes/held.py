"""A held write as the owner sees it (#836): the rows of `GET /api/writes`, and one notice per old open operation.

A notice is an `asked` entry of the repository's journal 0 under the token of its operation, marked `write`, so several stand
beside each other and beside the daemon's own notices. A `rechecked` entry adds what a recheck found; a `step` entry marked the same
closes it (`seen` by the owner, or `settled`). An operation gets one notice, ever.
"""
import threading
from datetime import datetime

from ..journal import NOTICES, Journal
from . import ledger, verify

RECHECK = "recheck"
ASKED = "write held"
SCOPE_NOTE = "Outside writes of people and integrations vataga does not run are not covered."
SYNCING = threading.Lock()      # the tick and the API thread both sync: without it each would write the same notice


def rows(state, repository) -> list[dict]:
    """The open operations of `repository`; no argument of a write is among them."""
    return [{"id": one.op.id, "method": one.op.method, "reference": one.reference, "scopes": list(one.op.scopes), "since": one.at,
             "legacy": one.legacy, "verifiable": verify.verifiable(one.op)} for one in ledger.open_ops(state, repository)]


def _reason(found) -> str:
    if found.legacy:
        return "a legacy run is under way"
    return "outcome unknown" if verify.verifiable(found.op) else "no read can prove it"


def _notices(entries):
    """`(every operation that got a notice, {id: its asked entry} of the open ones)`."""
    told, open_ = set(), {}
    for entry in entries:
        if "write" not in entry:
            continue
        if "asked" in entry:
            told.add(entry["write"])
            open_[entry["write"]] = entry
        elif "step" in entry:
            open_.pop(entry["write"], None)
    return told, open_


def _close(journal, asked, result, source):
    journal.append({"step": asked["asked"], "token": asked["write"], "write": asked["write"], "result": result, "source": source})


def seen(journal, asked):
    _close(journal, asked, "seen", "owner")


def written_at(found):
    return datetime.fromisoformat(found.at)


def sync(state, repository, after, now, counts_from=written_at) -> bool:
    """Close the notices of the operations no longer open, and write one for each open longer than `after` seconds that never had one.
    Whether journal 0 changed. `counts_from(found)` is the time an operation is counted as open from, None: it gets no notice now."""
    with SYNCING:
        journal = Journal(repository, NOTICES, state)
        told, open_notices = _notices(journal.listed())
        found = ledger.open_ops(state, repository)
        open_ids = {one.op.id for one in found}
        changed = False
        for id, asked in open_notices.items():
            if id not in open_ids:
                _close(journal, asked, "settled", "daemon")
                changed = True
        for one in found:
            if one.op.id in told or (since := counts_from(one)) is None or now - since.timestamp() <= after:
                continue
            journal.append({"asked": f"{ASKED}: {one.op.method} of {one.reference or 'no task'} waits for {one.op.id} ({_reason(one)})",
                            "token": one.op.id, "write": one.op.id, "options": {}, "head": None, "reason": SCOPE_NOTE, "source": "daemon"})
            changed = True
        return changed



def output(entries, asked) -> str:
    """What a notice shows: its scope note, and what the last recheck of its operation found."""
    last = next((e for e in reversed(entries) if "rechecked" in e and e["write"] == asked["write"]), None)
    return asked["reason"] + (f"\nRechecked at {last['at']}: {last['rechecked']}." if last else "")


def recheck(engine, journal, asked, evidence) -> bool:
    """The owner's `recheck` of a notice, `evidence` their text: run the read, add what it found to the notice and close the notice
    of a settled operation. Whether it is settled."""
    id, failed = asked["write"], []
    verify.recheck(engine, engine.state, engine.repository, [id], (evidence or "").strip() or None, log=failed.append)
    settled = all(one.op.id != id for one in ledger.open_ops(engine.state, engine.repository))
    # the log's text is not kept: it may quote what the owner typed
    outcome = "settled" if settled else "still open, the read failed" if failed else "still open"
    journal.append({"rechecked": outcome, "write": id, "source": "owner"})
    if settled:
        _close(journal, asked, "settled", "owner")
    return settled
