"""The machine's duties as the core's timed jobs: the stands, the local models, the leftovers of runs and the legacy writes.

The stands, the models and the leftovers are the machine's, not one repository's: while a repository is left to the daemon they stay the daemon's,
and the core takes them when it serves alone. The runs without isolation belong to a repository, so the core sweeps those of every one it pulls.
The duties themselves are the engine's, the same the daemon calls.
"""
import threading

from vataga.dispatch.adapters import front
from vataga.engine import daemon, model_use, run, runtimes, stands
from vataga.engine.journal import Journal


def tend_machine(core, now):
    """Start the jobs of the machine that are due, while the core serves alone."""
    if not front.alone(core.loaded):
        return
    scrub_leftovers(core)
    # on this thread: `Core.engine` is not for the pool
    engines = {name: engine for name in core.loaded.names("repositories") if (engine := core.engine(name)) is not None}
    core.start_machine_job("reconcile stands", now, core.value("core.watch_interval"), lambda: reconcile_stands(core, engines))
    core.start_machine_job("tend models", now, core.value("daemon.poll_interval"), lambda: tend_models(core, now))


def reconcile_stands(core, engines):
    """Take down the stands no round needs any more; whoever waits for one that was freed is told."""
    fleet = core.door.front.fleet if core.door is not None else None
    try:
        stands.tend(core.loaded, core.state, core.clock(), engine_of=engines.get, engines=lambda: engines,
                    root_of=fleet.root_of if fleet is not None else lambda reference: None,
                    wake=lambda reference: daemon.wake(core.state, reference, core.loaded), log=core.log)
    except Exception as error:      # a claims file that cannot be read must not stop the core
        core.log(f"core: the stands were not reconciled: {error}")


def tend_models(core, now):
    runtimes.tend_all(core.loaded, core.state, now, lambda provider: model_use.running(core.state, provider), core.log)


def scrub_leftovers(core):
    """Once: the runs' folders that a killed engine left unscrubbed (`pending_scrubs`), but those an unfinished step of any journal waits on. Not
    while a step or a chat turn is in flight, which may hold a run its journal does not name yet, nor before every journal is read; called on the
    turn's thread, before the dispatch."""
    if core.leftovers_done or core.flights or core.chatting or core.unmigrated:
        return
    engines = {id(engine.agent): engine for name in core.pulled if (engine := core.engine(name)) is not None}
    if not engines:
        return
    core.leftovers_done = True
    keep = {handle for name, journal in Journal.all(core.state) for handle in daemon.handles_of(Journal(name, journal, core.state).read())}
    for engine in engines.values():
        pending = getattr(engine.agent, "pending_scrubs", None)
        for handle in pending() if pending else ():
            if handle not in keep and engine.agent.poll(handle) != daemon.RUNNING and not engine.agent.scrub(handle, None):
                core.log(f"core: the folder of agent {handle} is not scrubbed yet")


def sweep_legacy(core, engine):
    """The runs of the repository started without isolation: settled once their processes are gone (`writes/legacy.py`)."""
    try:
        run.settle_legacy(engine)
    except Exception as error:
        core.log(f"core: {engine.repository}: its runs without isolation were not swept: {error}")


def stop_models(core):
    """A stop of the core that serves alone unloads the model units no run uses; a unit that does not answer never holds the stop past
    `daemon.stop_wait`."""
    if not front.alone(core.loaded):
        return
    unload = threading.Thread(target=runtimes.stop_idle_all, daemon=True, name="stop-models",
                              args=(core.loaded, core.state, lambda provider: model_use.running(core.state, provider), core.log))
    unload.start()
    unload.join(core.value("daemon.stop_wait"))
