"""The owner's stop and release of a round, carried on until its processes are gone (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 3).

The daemon's loop calls these for the tasks it serves, the core for those of the repositories it pulls. A stop is first the entry `stopping` the route
writes; here its processes are signalled (SIGKILL after `daemon.stop_grace` from the entry's time) and, once every one is gone and its folder scrubbed,
the one entry that ends the round is written. A release is the same for a run whose provider the owner paused.
Each function says which tasks it settled, so that the caller wakes them; one task's failure is logged and stops no other.
"""
import time
from datetime import datetime

from . import chat, inbox, run


def forced(engine, entry, clock) -> bool:
    """Whether `daemon.stop_grace` seconds have passed since the entry was written."""
    return clock() - datetime.fromisoformat(entry["at"]).timestamp() > engine.loaded.value("daemon.stop_grace")


def stop_round(engine, reference, ref, log, clock=time.time) -> bool:
    """Carry on the stop of `ref`; whether its stop entry was written now."""
    journal = inbox.journal_of(engine, ref)
    entries = journal.read()
    stopping = run.stopping_of(entries)
    if stopping is None:
        return False
    found = run.stop_handles(engine, entries, stopping, forced(engine, stopping, clock)) + chat.stop_turns(engine, ref, forced(engine, stopping, clock))
    if any(state != "gone" for state in found):
        if "unknown" in found:
            log(f"engine: {reference}: cannot confirm that its processes stopped")
        return False
    if not run.scrub_stopped(engine, entries, stopping):
        return False            # the terminal entry (and the cleanup after it) wait for every folder to be scrubbed
    with run.locked(journal.path.with_suffix(".lock")) as free:
        if not free or run.stopping_of(journal.read()) is None:
            return False
        journal.append({"action": "stop", "aborted": [item["step"] for item in stopping["stopping"]], "reason": "stopped by the owner", "source": "owner"})
    return True


def release_round(engine, reference, ref, log, clock=time.time) -> bool:
    """Carry on the release of the runs of `ref`; whether an entry that gives a run back was written now."""
    journal = inbox.journal_of(engine, ref)
    entries = journal.read()
    if run.stopping_of(entries):
        return False            # the Stop of the owner ends the same processes
    written = False
    for item in run.open_releases(entries):
        asked = {"stopping": [{"step": item["step"], "handle": item["handle"]}]}
        found = run.stop_handles(engine, entries, asked, forced(engine, item, clock))
        if any(state != "gone" for state in found):
            if "unknown" in found:
                log(f"engine: {reference}: cannot confirm that its process stopped")
            continue
        if not run.scrub_stopped(engine, entries, asked):
            continue            # the entry that gives the run back waits for its folder to be scrubbed
        with run.locked(journal.path.with_suffix(".lock")) as free:
            if not free or not any(o["handle"] == item["handle"] for o in run.open_releases(journal.read())):
                continue
            journal.append({"released": item["step"], "token": item.get("token", ""), "handle": item["handle"], "model": item["model"], "source": "owner"})
            written = True
    return written


def finish_stops(engine, references, log, clock=time.time) -> list[str]:
    """Every round of `references` (`Ref`s of `engine`) with a `stopping` entry and no stop after it is carried on; the references whose stop was
    written."""
    done = []
    for ref in references:
        try:
            if stop_round(engine, ref.text(), ref, log, clock):
                done.append(ref.text())
        except Exception as error:      # one task's stop must not stop the others
            log(f"engine: stopping {ref.text()}: {error}")
    return done


def release_rounds(engine, references, log, clock=time.time) -> list[str]:
    """Every round of `references` with an open `releasing` entry is carried on; the references that got a run back."""
    done = []
    for ref in references:
        try:
            if release_round(engine, ref.text(), ref, log, clock):
                done.append(ref.text())
        except Exception as error:      # one task's release must not stop the others
            log(f"engine: releasing {ref.text()}: {error}")
    return done
