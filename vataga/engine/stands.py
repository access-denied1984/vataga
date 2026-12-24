"""The claims file of the QA stands (C2, C3): who holds which slot of which stand.

`<machine folder>/stands.json` is read and written only here, under `fcntl.flock` of `stands.lock`, and replaced atomically. A file
that does not parse raises `StandsError`: treating it as empty would hand slots out twice."""
import fcntl
import json
import logging
import os
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from . import journal as journal_module, settings

FILE = "stands.json"
LOCK = "stands.lock"
VERSION = 1
RETRY_DOWN, MARK_FREE = "retry down", "mark free"      # the options of a dirty slot's notice
LAUNCH_STATE = {"up": "starting", "down": "stopping"}
LOG = logging.getLogger(__name__)
_SAID = set()           # what the reconcile has logged once: (folder, stand, slot, owner, what)
_STOPPING = {}          # handle -> when the reconcile first signalled it (SIGKILL `daemon.stop_grace` later)


class StandsError(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    stand: str
    slot: int
    repository: str
    ref: str
    round: int
    state: str
    up: str | None
    down: str | None
    context: dict
    at: float


Owner = tuple[str, str, int]        # (repository, ref, round)


def folder(loaded) -> Path:
    return loaded.files[settings.MACHINE].parent


def _claim(row: dict) -> Claim:
    try:
        return Claim(row["stand"], row["slot"], row["repository"], row["ref"], row["round"], row["state"],
                     row["up"], row["down"], row["context"], row["at"])
    except (KeyError, TypeError) as error:
        raise StandsError(f"{FILE} holds a claim that cannot be read: {error!r}") from error


def _load(where: Path) -> dict:
    path = where / FILE
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {"version": VERSION, "claims": [], "waiters": [], "notices": []}
    except OSError as error:
        raise StandsError(f"{path} cannot be read: {error}") from error
    try:
        data = json.loads(text)
    except ValueError as error:
        raise StandsError(f"{path} does not parse: {error}") from error
    if (not isinstance(data, dict) or data.get("version") != VERSION
            or not all(isinstance(data.get(key), list) for key in ("claims", "waiters", "notices"))):
        raise StandsError(f"{path} is not a claims file of version {VERSION}")
    for row in data["claims"]:
        _claim(row)
    return data


def _save(where: Path, data: dict) -> None:
    descriptor, name = tempfile.mkstemp(prefix=FILE + ".", dir=where)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(data, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, where / FILE)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


@contextmanager
def _locked(where: Path):
    where.mkdir(parents=True, exist_ok=True)
    with open(where / LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def read(where: Path) -> list[Claim]:
    with _locked(where):
        return [_claim(row) for row in _load(where)["claims"]]


def _owned(row: dict, owner: Owner) -> bool:
    return (row["repository"], row["ref"], row["round"]) == tuple(owner)


def take(where: Path, wanted: dict[str, int], owner: Owner, context: dict[str, dict], now: float) -> list[Claim] | None:
    """One free slot (the lowest) of each wanted stand, all or nothing; the owner's own claims come back as they are."""
    with _locked(where):
        data = _load(where)
        rows = data["claims"]
        mine, fresh = [], []
        for stand, slots in wanted.items():
            own = [row for row in rows if row["stand"] == stand and _owned(row, owner)]
            if own:
                if any(row["state"] in ("stopping", "dirty") for row in own):
                    return None
                mine.extend(own)
                continue
            used = {row["slot"] for row in rows if row["stand"] == stand}
            slot = next((n for n in range(1, slots + 1) if n not in used), None)
            if slot is None:
                return None
            fresh.append({"stand": stand, "slot": slot, "repository": owner[0], "ref": owner[1], "round": owner[2],
                          "state": "starting", "up": None, "down": None, "context": dict(context.get(stand, {})),
                          "at": now})
        if fresh:
            rows.extend(fresh)
            _save(where, data)
        return [_claim(row) for row in mine + fresh]


def claims_of(where: Path, owner: Owner) -> list[Claim]:
    return [claim for claim in read(where) if (claim.repository, claim.ref, claim.round) == tuple(owner)]


def holder(where: Path, stand: str) -> str | None:
    return next((claim.ref for claim in read(where) if claim.stand == stand), None)


def _row(data: dict, stand: str, slot: int) -> dict | None:
    return next((row for row in data["claims"] if row["stand"] == stand and row["slot"] == slot), None)


def update(where: Path, stand: str, slot: int, *, owner: Owner | None = None, states: tuple[str, ...] | None = None, **fields) -> bool:
    with _locked(where):
        data = _load(where)
        row = _row(data, stand, slot)
        if row is None or (owner is not None and not _owned(row, owner)) or (states is not None and row['state'] not in states):
            return False
        unknown = set(fields) - set(row)
        if unknown:
            raise StandsError(f"a claim has no field {sorted(unknown)}")
        row.update(fields)
        _save(where, data)
        return True


def launch(where: Path, stand: str, slot: int, kind: str, start: Callable[[str], None], *, handle: str | None = None,
           owner: Owner | None = None) -> str | None:
    """Under the lock: when the claim's state allows `kind`, a new handle is written on it and `start(handle)` is called."""
    if kind not in LAUNCH_STATE:
        raise StandsError(f"unknown launch kind {kind!r}")
    with _locked(where):
        data = _load(where)
        row = _row(data, stand, slot)
        if row is None or row["state"] != LAUNCH_STATE[kind] or (owner is not None and not _owned(row, owner)):
            return None
        handle = handle or uuid.uuid4().hex
        row[kind] = handle
        _save(where, data)
        start(handle)
        return handle


def release(where: Path, stand: str, slot: int, *, owner: Owner | None = None) -> None:
    with _locked(where):
        data = _load(where)
        rows = [row for row in data["claims"] if not (row["stand"] == stand and row["slot"] == slot
                                                      and (owner is None or _owned(row, owner)))]
        if len(rows) != len(data["claims"]):
            data["claims"] = rows
            _save(where, data)


def add_waiter(where: Path, stand: str, repository: str, ref: str) -> None:
    with _locked(where):
        data = _load(where)
        waiter = {"stand": stand, "repository": repository, "ref": ref}
        if waiter not in data["waiters"]:
            data["waiters"].append(waiter)
            _save(where, data)


def take_waiters(where: Path, stand: str) -> list[tuple[str, str]]:
    with _locked(where):
        data = _load(where)
        taken = [(w["repository"], w["ref"]) for w in data["waiters"] if w["stand"] == stand]
        if taken:
            data["waiters"] = [w for w in data["waiters"] if w["stand"] != stand]
            _save(where, data)
        return taken


def reconcile(loaded, journal_of: Callable[[str, str], list | None], runner, now: float, *, log=LOG.warning,
              repository_of: Callable[[str], tuple | None] | None = None, notices_of: Callable | None = None,
              opened: Callable[[], None] = lambda: None) -> list[str]:
    """Take down the claims that are due and free their slots; the references to wake. `journal_of(repository, ref)` gives the entries
    of a reference's journal, None when the file is gone. A claim that fails is logged and the others are still looked at.
    `repository_of(repository)` gives `(settings, runner)` of a repository, its own settings layer included: they say whether `down`
    runs inside the isolation boundary. None: they cannot be had now, and `down` waits. Without it `loaded` and `runner` are those.

    `notices_of(repository)` gives journal 0 of a repository: there a `dirty` claim is asked about, one notice at a time, and the
    owner's answer is carried out (None: neither). `opened()` is called for each notice opened.

    A claim is due when it is `stopping`, or its round is over. Its `up` is gone before its `down` is launched, and it is released only
    when `down` exits 0; any other end of `down` leaves it `dirty`."""
    where = folder(loaded)
    if not (where / FILE).exists():
        return []
    woken = []
    repository_of = repository_of or (lambda repository: (loaded, runner))

    def notices():
        if notices_of is not None:
            woken.extend(_notices(where, notices_of, runner, log, repository_of, opened))

    notices()           # the answers first: a `down` asked for again is run below
    for claim in read(where):
        try:
            woken += _reconcile(loaded, journal_of, runner, now, where, claim, log, repository_of)
        except Exception as error:
            log(f"stands: {claim.stand}#{claim.slot} of {claim.ref}: {error}")
    notices()           # a slot that just became `dirty`
    return list(dict.fromkeys(woken))


def tend(loaded, state, now: float, *, engine_of, engines, root_of, wake, log, opened: Callable[[], None] = lambda: None) -> None:
    """`reconcile` as the machine's engine runs it: each claim is read in its task's journal (under `root_of(reference)`, else `state`) and
    taken down with the settings and the runner of `engine_of(repository)`; `engines()` are those connected. `wake(reference)` is called for
    whoever waited for a slot that was freed."""
    if not (folder(loaded) / FILE).exists():
        return
    from . import run      # it imports this module

    def journal_of(repository, reference):
        journal = journal_module.Journal(repository, reference.rpartition("#")[2], root_of(reference) or state)
        return journal.read() if journal.path.exists() else None

    def repository_of(repository):          # not the settings without the repository layer: they may not say the boundary
        engine = engine_of(repository)
        return None if engine is None else (engine.loaded, run.command_runner(engine))
    # every engine runs commands in the same folder; with none connected, the runner of the settings does
    engine = next(iter(engines().values()), SimpleNamespace(command=None, loaded=loaded, repository=None))
    for reference in reconcile(loaded, journal_of, run.command_runner(engine), now, log=log, repository_of=repository_of,
                               notices_of=lambda repository: journal_module.Journal(repository, 0, state), opened=opened):
        wake(reference)


def _reconcile(loaded, journal_of, runner, now, where, claim, log, repository_of) -> list[str]:
    from . import rounds, stand_actions      # it imports this module
    owner = (claim.repository, claim.ref, claim.round)
    if claim.state == "dirty":
        return []
    if claim.state != "stopping":
        entries = journal_of(claim.repository, claim.ref)
        if entries is not None and rounds.last_ended(entries) < claim.round:
            return []
        # before anything else: an `up` not launched yet is now refused
        if not update(where, claim.stand, claim.slot, owner=owner, states=("starting", "held"), state="stopping"):
            return []
    # read again: the snapshot may be from before an `up` was launched; a `stopping` claim takes no new one
    claim = next((c for c in claims_of(where, owner) if (c.stand, c.slot) == (claim.stand, claim.slot)), None)
    if claim is None or claim.state != "stopping":
        return []

    def once(what, text):
        key = (where, claim.stand, claim.slot, owner, what)
        if key not in _SAID:
            _SAID.add(key)
            log(f"stands: {claim.stand}#{claim.slot} of {claim.ref}: {text}")

    def gone(handle):
        found = _gone(loaded, runner, handle, now)
        if found == "unknown":
            once("unknown", "cannot confirm that its processes stopped: the slot stays taken")
        return found == "gone"

    def free():
        release(where, claim.stand, claim.slot, owner=owner)
        _SAID.difference_update({key for key in _SAID if key[:4] == (where, claim.stand, claim.slot, owner)})
        return [claim.ref, *(ref for _, ref in take_waiters(where, claim.stand))]

    def dirty():
        changed = update(where, claim.stand, claim.slot, owner=owner, states=("stopping",), state="dirty")
        return [claim.ref] if changed else []

    of = repository_of(claim.repository)
    mask_with = of[0] if of else loaded
    state = runner.poll(claim.down) if claim.down else None
    if state is None or state == "unknown":          # no `down` yet, or the daemon died before its process
        if claim.up is not None:
            if not gone(claim.up):
                return []
            stand_actions.tail_of(mask_with, claim, "up", runner.state)      # scrubs what it printed
        if not claim.context.get("down"):
            return free()
        if of is None:            # never without them: the repository may require the boundary
            once("settings", "the repository cannot be connected: `down` waits")
            return []
        try:
            refused = stand_actions.launch_down(*of, where, claim, owner)
        except (stand_actions.NotStarted, OSError, ValueError) as error:       # its text may quote a word of the command
            log(f"stands: {claim.stand}#{claim.slot} of {claim.ref}: `down` was not started: {error.__class__.__name__}")
            return dirty()
        if refused:
            once("isolation", refused)
        return []
    if state == "running":
        if runner.age(claim.down) > stand_actions.stand_timeout(loaded, claim.stand) and runner.kill(claim.down) == "unknown":
            once("unknown", "cannot confirm that its processes stopped: the slot stays taken")
        return []
    found = runner.result(claim.down)
    succeeded = found["exit"] == 0 and not found.get("timeout")
    if (found["exit"] is None or found.get("timeout")) and not gone(claim.down):
        return []
    if found.get("lost") and _down_awaited(journal_of(claim.repository, claim.ref), claim.stand):
        return [claim.ref]          # the step records the loss and asks for the `down` again (`stand_actions.down_recover`)
    stand_actions.tail_of(mask_with, claim, "down", runner.state)
    return free() if succeeded else dirty()


def _down_awaited(entries, stand) -> bool:
    """Whether an unfinished `stands down` of the journal `entries` waits for `stand` (its record, unlike an `up`'s, has no surfaces)."""
    from . import run      # it imports this module
    if entries is None or run.stopping_of(entries):
        return False
    return any("surfaces" not in entry and any(item["stand"] == stand for item in entry.get("stands", []))
               for started in run.unfinished(entries).values() for entry in started)


def _notices(where, notices_of, runner, log, repository_of, opened) -> list[str]:
    """Carry out the answered notices and open the next one of each repository; the references to wake."""
    woken = []
    with _locked(where):
        data = _load(where)
        repositories = [row["repository"] for row in data["notices"]]
        repositories += [row["repository"] for row in data["claims"] if row["state"] == "dirty"]
        for repository in dict.fromkeys(repositories):
            try:
                _notice(where, data, repository, notices_of(repository), runner, repository_of, woken, opened)
            except Exception as error:
                log(f"stands: the notice of {repository}: {error}")
    return woken


def _notice(where, data, repository, journal, runner, repository_of, woken, opened) -> None:
    """One repository, under the claims lock: the notice `data` tracks is looked up in journal 0 by its token. Answered: the answer and
    the end of its tracking are saved at once. None tracked: one is opened for the oldest `dirty` claim. The tracking is saved before the
    entry is appended and names it after: a crash in between leaves neither a second notice nor a lost one.
    The references to wake go to `woken` as soon as they are saved, so a failure further on does not lose them."""
    tracked = next((row for row in data["notices"] if row["repository"] == repository), None)
    if tracked is not None:
        entries = journal.read()
        asked = next((n for n, e in enumerate(entries) if "asked" in e and e.get("token") == tracked["token"]), None)
        released = []
        answer = next((e["result"] for e in entries if "result" in e and e.get("token") == tracked["token"]), None)
        if answer is not None:
            row = _row(data, tracked["stand"], tracked["slot"])
            data["notices"].remove(tracked)
            if row is not None and row["repository"] == repository and row["state"] == "dirty":
                if answer == RETRY_DOWN:
                    row.update(state="stopping", down=None)
                elif answer == MARK_FREE:
                    data["claims"].remove(row)
                    waiters = [w for w in data["waiters"] if w["stand"] == row["stand"]]
                    data["waiters"] = [w for w in data["waiters"] if w["stand"] != row["stand"]]
                    released = [row["ref"], *(w["ref"] for w in waiters)]
            _save(where, data)
            woken += released
            tracked = None
        elif asked is not None:
            if tracked["qid"] is None:
                tracked["qid"] = f"{repository}#{journal_module.NOTICES}@{asked}"
                _save(where, data)
            return
    dirty = [row for row in data["claims"] if row["repository"] == repository and row["state"] == "dirty"]
    if tracked is not None:         # it was never appended
        dirty = [row for row in dirty if (row["stand"], row["slot"]) == (tracked["stand"], tracked["slot"])]
        if not dirty:
            data["notices"].remove(tracked)
            _save(where, data)
    if not dirty:
        return
    row = dirty[0]
    if tracked is None:
        tracked = {"stand": row["stand"], "slot": row["slot"], "repository": repository, "qid": None,
                   "token": f"stand:{uuid.uuid4().hex}"}
        data["notices"].append(tracked)
        _save(where, data)
    from . import settings_view, stand_actions      # the latter imports this module
    of = repository_of(repository)
    # without the repository's settings its secrets are not known: the tail is withheld
    tail = stand_actions.tail_of(of[0], _claim(row), "down", runner.state) if of else settings_view.MASK
    journal.append({"asked": f"stand {row['stand']}#{row['slot']} did not stop", "token": tracked["token"], "stand": row["stand"],
                    "slot": row["slot"], "options": [RETRY_DOWN, MARK_FREE], "head": None, "reason": tail, "source": "daemon"})
    entries = journal.read()
    index = next(n for n, e in enumerate(entries) if "asked" in e and e.get("token") == tracked["token"])
    tracked["qid"] = f"{repository}#{journal_module.NOTICES}@{index}"
    _save(where, data)
    opened()


def _gone(loaded, runner, handle, now) -> str:
    """`gone` when no process of the run of `handle` can still run, else it is signalled: `signalled`, or `unknown`."""
    since = _STOPPING.get(handle)
    if since is None and runner.poll(handle) == "finished":
        found = runner.result(handle)
        if found["exit"] == 0 and not found.get("timeout"):
            return "gone"                   # what a successful `up` left running is the stand: `down` takes it down
    state = runner.stop(handle, force=since is not None and now - since > loaded.value("daemon.stop_grace"))
    if state == "gone":
        _STOPPING.pop(handle, None)
    else:
        _STOPPING.setdefault(handle, now)
    return state
