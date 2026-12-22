"""The runs of a task the core holds (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 9): their folders, and the mark that says they are the core's.

The mark is the empty file `<run folder>/core`. The daemon's watcher of its own death (`orphans.candidates`) leaves a run that holds it alone, so
the death of the daemon stops no run of the core; taking a repository back removes the marks, and the daemon's run handling applies again.
"""
from pathlib import Path

from vataga.engine import orphans, run


def run_home(engine, kind, handle):
    """The folder of the run `handle` of kind `agent` or `command`, None when its runner keeps none."""
    runner = engine.agent if kind == "agent" else run.command_runner(engine)
    home = getattr(runner, "home", None)
    if home is not None:
        return Path(home(handle))
    state = getattr(runner, "state", None)
    return Path(state) / handle if state is not None else None


def homes(engine, entries):
    """The folders of the runs of the unfinished steps of a journal."""
    found = []
    for (node, _token), started in run.unfinished(entries).items():
        handles = [e["handle"] for e in started if e.get("handle")]
        if handles:
            home = run_home(engine, run.runs_of(entries, node, handles[-1]), handles[-1])
            if home is not None:
                found.append(home)
    return found


def mark(engine, entries):
    """The runs of the journal's unfinished steps are the core's."""
    for home in homes(engine, entries):
        if home.is_dir():
            (home / orphans.CORE).touch()


def unmark(engine, entries):
    """The runs of the journal's unfinished steps are no longer the core's."""
    for home in homes(engine, entries):
        (home / orphans.CORE).unlink(missing_ok=True)
