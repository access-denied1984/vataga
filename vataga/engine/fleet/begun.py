"""Whether journal lines show a begun, non-terminal round (C6): the runner asks it of its own journals, the hub of a replica."""
import json

from .. import refs
from ..journal import Journal


def begun_end(engine, ref, data: bytes) -> int | None:
    """The end of the complete lines of `data` when they show a begun round that did not end, else None.
    None too when the reference is not stepped (`refs.idle`) or its workflow runs nothing. ValueError when a complete
    line is no entry."""
    from .. import daemon as daemon_module, rounds, run
    end = data.rfind(b"\n") + 1
    entries = [json.loads(line) for line in data[:end].splitlines() if line.strip()]
    if not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("a journal line that is no entry")
    if not entries or refs.idle(engine.loaded, ref.repository, ref, entries) is not None or not run.runs_something(engine, ref):
        return None
    flow = run.workflow_of(engine, ref)
    on_end = flow.on_end()
    if daemon_module.journal_class(entries, on_end, flow.tags) == "ended":
        cleaned = max(i for i, entry in enumerate(entries)
                      if entry.get("step") == on_end and entry.get("result") in ("ok", run.KEPT))
        entries = entries[cleaned + 1:]
    return end if rounds.begun(entries, on_end) else None


def local_begun(daemon, state) -> dict[str, int]:
    """The begun references of the journals under `state`, each with the offset that shows it."""
    offsets = {}
    served = set(daemon.served())
    for repository, name in Journal.all(state):
        if repository not in served:
            continue
        engine = daemon.engine(repository)
        if engine is None:
            continue
        try:
            ref = refs.of_name(engine.loaded, repository, name)
            end = begun_end(engine, ref, Journal(repository, name, state).path.read_bytes())
        except (ValueError, OSError, UnicodeError):
            continue
        if end is not None:
            offsets[ref.text()] = end
    return offsets
