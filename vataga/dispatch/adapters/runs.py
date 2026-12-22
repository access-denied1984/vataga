"""The runs of a task the core holds (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 9): their folders, and the mark that says they are the core's.

The mark is the empty file `<run folder>/core`. The daemon's watcher of its own death (`orphans.candidates`) leaves a run that holds it alone, so
the death of the daemon stops no run of the core; taking a repository back removes the marks, and the daemon's run handling applies again.
"""
from pathlib import Path

from vataga.engine import orphans, processes, run


def run_home(engine, kind, handle):
    """The folder of the run `handle` of kind `agent` or `command`, None when its runner keeps none."""
    runner = engine.agent if kind == "agent" else run.command_runner(engine)
    home = getattr(runner, "home", None)
    if home is not None:
        return Path(home(handle))
    state = getattr(runner, "state", None)
    return Path(state) / handle if state is not None else None


def handled(entries):
    """`{handle: kind}` of the runs of the unfinished steps of a journal: the last start of each, `agent` or `command`."""
    found = {}
    for (node, _token), started in run.unfinished(entries).items():
        handles = [e["handle"] for e in started if e.get("handle")]
        if handles:
            found[handles[-1]] = run.runs_of(entries, node, handles[-1])
    return found


def homes(engine, entries):
    """The folders of the runs of the unfinished steps of a journal."""
    found = (run_home(engine, kind, handle) for handle, kind in handled(entries).items())
    return [home for home in found if home is not None]


def exited(home):
    """Whether the run in `home` wrote its `exit`: its command is over."""
    return (Path(home) / "exit").exists()


def leader_gone(home):
    """Whether the run in `home` has a leader that is gone and left no `exit` and no result: its record has the leader's pid and start time, and
    no process of that pid started then runs. A folder with no record (a plugin's agent) is not judged."""
    info = processes.launch_info(home)
    if info.get("pid") is None or info.get("started") is None or processes.alive(info):
        return False
    return not exited(home) and not (Path(home) / "result.json").exists()    # read after the leader is seen gone


def mark(engine, entries):
    """The runs of the journal's unfinished steps are the core's."""
    for home in homes(engine, entries):
        if home.is_dir():
            (home / orphans.CORE).touch()


def unmark(engine, entries):
    """The runs of the journal's unfinished steps are no longer the core's."""
    for home in homes(engine, entries):
        (home / orphans.CORE).unlink(missing_ok=True)
