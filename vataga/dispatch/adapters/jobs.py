"""The machine's duties as the core's timed jobs: the stands, the local models, the leftovers of runs and the legacy writes.

The stands, the models and the leftovers are the machine's, not one repository's: while a repository is left to the daemon they stay the daemon's,
and the core takes them when it serves alone. The runs without isolation belong to a repository, so the core sweeps those of every one it pulls.
The duties themselves are the engine's, the same the daemon calls.
"""
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

from vataga.dispatch.adapters import front
from vataga.dispatch.application import needs as need_cases, problems as problem_cases
from vataga.engine import daemon, machine_check, model_use, problems, run, runtimes, stands
from vataga.engine.journal import Journal


def tend_machine(core, now):
    """Start the jobs of the machine that are due, while the core serves alone."""
    if not front.alone(core.loaded):
        return
    scrub_leftovers(core)
    # on this thread: `Core.engine` is not for the pool
    engines = {name: engine for name in core.loaded.names("repositories") if (engine := core.engine(name)) is not None}
    keep_needs(core, engines, now)
    core.start_machine_job("reconcile stands", now, core.value("core.watch_interval"), lambda: reconcile_stands(core, engines))
    core.start_machine_job("tend models", now, core.value("daemon.poll_interval"), lambda: tend_models(core, now))


def keep_needs(core, engines, now):
    """Start a pass over the needs of the machine that are due, when none runs (`application/needs.py`). What is due is looked at here, before
    the dispatch, and held, so that no run of a task that needs one never checked starts first; the check and the mending run on the pool."""
    if ("keep needs", None) in core.jobs:
        return
    try:
        store = problems.File(core.state)
        reported = {problem.name for problem in problem_cases.open_problems(store) if problem.kind == need_cases.KIND}
        every = machine_check.needs(core.loaded)
        needs = [need for need in every if not need_cases.told_without_a_need(need) or need.name in reported]
        due = core.keeper.due(needs, store, lambda need: in_use(core, need), now)
        if not due:
            return
        core.keeper.before(due, SimpleNamespace(hold=lambda names: machine_check.hold(core.state, names)))
    except Exception as error:
        core.log(f"core: what the machine needs was not checked: {error}")
        return
    known = {need.name for need in every}
    core.start_machine_job("keep needs", now, core.value("core.watch_interval"), lambda: check_needs(core, engines, due, known, now))


def check_needs(core, engines, due, known, now):
    """Check `due`, mend what is unmet, keep the problems and wake the tasks whose need is met."""
    loaded = {name: engine.loaded for name, engine in engines.items()}

    class Here:
        def unmet(self, names):
            found = machine_check.unmet(core.loaded, loaded, core.state, names)
            return {cause.key.partition(":")[2]: cause.text for cause in found}

        def fix(self, need):
            core.log(f"core: mending the need {need.name}: {need.fix}")
            return machine_check.mend(need)

        def in_use(self, need):
            return in_use(core, need)

        def tried(self, name):
            return machine_check.tried(core.state, name)

        def record(self, name, at, commit, output):
            machine_check.record(core.state, name, at, commit, output)

        def hold(self, names):
            machine_check.hold(core.state, names)

    before = set(core.keeper.unmet)
    try:
        ready = core.keeper.keep(due, known, Here(), problems.File(core.state), datetime.fromtimestamp(now, timezone.utc), core.started_at or "")
    except Exception as error:
        core.log(f"core: what the machine needs was not checked: {error}")
        try:
            machine_check.hold(core.state, ())
        except OSError as failed:
            core.log(f"core: what the machine needs stays held: {failed}")
        return
    for name, why in core.keeper.unmet.items():
        if name not in before:
            core.log(f"core: the need {name} is not met: {why}")
    for reference in ready:
        daemon.wake(core.state, reference, core.loaded)


def in_use(core, need):
    """Whether a step or a run of a task that may need it is under way on this machine."""
    return need_cases.in_use(need, runs_under_way(core), machine_check.applies)


def runs_under_way(core):
    """What is known of each run under way: the steps and agents in flight, the leases of this machine, the processes the journals show."""
    for reference in {*dict(core.flights), *dict(core.flying)}:
        yield {"repository": reference.rpartition("#")[0]}
    for lease in core.store.leases() if core.store is not None else ():
        if lease.executor.machine == core.machine:
            yield {"repository": lease.reference.rpartition("#")[0]}
    for repository, name in Journal.all(core.state):
        engine = core.connected.get(repository)
        if engine is None:
            continue
        try:
            going = run.a_run_goes_on(engine, Journal(repository, name, core.state).read())
        except Exception as error:      # an unreadable journal must not keep a need from being mended for good
            core.log(f"core: {repository}#{name}: its runs are not looked at: {error}")
            continue
        if going:
            yield {"repository": repository}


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
