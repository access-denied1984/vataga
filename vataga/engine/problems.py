"""`<state>/problems.json`: one row for each key, read and replaced under the lock of `problems.json.lock`.

The daemon and the core both write it. What a row becomes is decided in `vataga/dispatch`; here is only the file.
"""
import contextlib
import fcntl
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from vataga.dispatch.application import needs as need_cases
from vataga.dispatch.application import problems as cases
from vataga.intake.application.budget import busy_text
from vataga.intake.start import GIT, account_name

from . import holds, providers, trackers
from .decisions import Wait

from .journal import state_root

PROBLEMS = "problems.json"
LACKS = "the machine lacks "      # how the note of a step that waits for a need begins
SETTINGS = "settings"      # the kind of the problem of a workflow that does not load
AT_ONCE = {place: 0 for place in cases.PLACES}      # its places: no setting delays what the owner alone can mend


def _of(row):
    answered_at, here = row["answered_at"], row.get("answered_here")
    return cases.Problem(row["key"], row["kind"], row["name"], row["reason"], datetime.fromisoformat(row["since"]),
                   datetime.fromisoformat(answered_at) if answered_at else None, tuple(row["waiting"]), row["repair"], row["shown"],
                   {machine: tuple(refs) for machine, refs in row.get("elsewhere", {}).items()},
                   datetime.fromisoformat(here) if here else None, tuple(row.get("unread", ())))


def _row(problem):
    found = {"key": problem.key, "kind": problem.kind, "name": problem.name, "reason": problem.reason, "since": problem.since.isoformat(),
             "answered_at": problem.answered_at.isoformat() if problem.answered_at else None, "waiting": list(problem.waiting),
             "repair": problem.repair, "shown": problem.shown}
    if problem.elsewhere:
        found["elsewhere"] = {machine: list(refs) for machine, refs in problem.elsewhere.items()}
    if problem.answered_here:
        found["answered_here"] = problem.answered_here.isoformat()
    if problem.unread:
        found["unread"] = list(problem.unread)
    return found


def public(problem, waiting):
    """A problem as `GET /api/problems` answers it, with `waiting` as its tasks; a runner reports its own in the same shape."""
    return {"key": problem.key, "kind": problem.kind, "name": problem.name, "reason": problem.reason, "since": problem.since.isoformat(),
            "waiting": list(waiting), "repair": problem.repair}


def of_report(row):
    """The problem of a row a runner reported; None when it is no such row."""
    if not (isinstance(row, dict) and all(isinstance(row.get(key), str) for key in ("key", "kind", "name", "reason", "since"))
            and isinstance(row.get("waiting"), list) and all(isinstance(ref, str) for ref in row["waiting"])
            and (row.get("repair") is None or isinstance(row["repair"], str))):
        return None
    try:
        since = datetime.fromisoformat(row["since"])
    except ValueError:
        return None
    if since.tzinfo is None:        # it is compared with the hub's aware times
        return None
    return cases.Problem(row["key"], row["kind"], row["name"], row["reason"], since, waiting=tuple(row["waiting"]), repair=row.get("repair"))


def report(state):
    """What a runner reports with its poll: its open problems, with the tasks of its own that wait."""
    return [public(problem, problem.waiting) for problem in open_problems(state) if cases.waited_for(problem)]


def reported(state, loaded, reports, now):
    """On a hub: take `reports`, `{runner: [its problems]}`, as all the runners report now. Whether any problem changed."""
    def settle(problem):        # settings or a need broken again are told anew, as where they are met
        return 0 if problem.kind in (SETTINGS, need_cases.KIND) else _value(loaded, problem, "settle")

    return cases.reported(File(state), reports, settle, now)


def _value(loaded, problem, key):
    """`providers.<p>.<key>` or `sources.<service>.<key>` of the problem."""
    value = loaded.provider_problem_value if problem.name in loaded.provider_names() else loaded.source_value
    return value(problem.name, key)


class File:
    """The store of `vataga.dispatch.application.problems` in one state folder (None: the machine's)."""

    def __init__(self, state=None):
        self.path = (Path(state) if state is not None else state_root()) / PROBLEMS

    def read(self):
        try:
            rows = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}
        return {key: _of(row) for key, row in rows.items()}

    @contextlib.contextmanager
    def changing(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_name(PROBLEMS + ".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            found = self.read()
            before = dict(found)
            yield found
            if found != before:
                self._write({key: _row(problem) for key, problem in found.items()})

    def _write(self, rows):
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, prefix=PROBLEMS + ".", suffix=".tmp", delete=False) as temporary:
            temporary.write(json.dumps(rows, indent=1, sort_keys=True))
        os.replace(temporary.name, self.path)


def wait(state, key, kind, name, reason, ref, now, settle):
    """A failure of `key` met at `now`, that `ref` waits for (None: no task does); the problem it is."""
    return cases.wait(File(state), key, kind, name, reason, ref, now, settle)


def leave(state, ref, now):
    """`ref` waits for nothing any more."""
    cases.leave(File(state), ref, now)


def repairs_held(state, waits, looked, now):
    """`waits` (`{key: (cause, tasks)}`) is what the journals of the repositories `looked` say waits for repair; whether a problem changed."""
    return cases.repairs_held(File(state), waits, looked, now)


def answered(state, key, now):
    """What `key` names works again."""
    cases.answered(File(state), key, now)


def passed(state, ref, now, keep=()):
    """A step of `ref` has got through: the services it waited for answer."""
    cases.passed(File(state), ref, now, keep)


# ---- the held providers

def _key_of_account(account):
    return f"service:{account}"


def provider_keys(loaded):
    """The keys of the problems of the providers: their holds open and close them, no step or call does."""
    return {_key_of_account(providers.account_of(loaded, name)) for name in loaded.provider_names()}


def held_providers(state, loaded, waits, hold_of, now):
    """The problems of the providers whose holds tasks wait for (`cases.held_providers`). Whether any problem changed."""
    found = cases.held_providers(waits, hold_of, lambda provider: providers.account_of(loaded, provider))
    wanted = {_key_of_account(account): (name, reason, refs, loaded.provider_problem_value(name, "settle"))
              for account, (name, reason, refs) in found.items()}
    return cases.held(File(state), wanted, provider_keys(loaded), now)


def _held_keys(state):
    """The keys of the open problems of held providers."""
    held = set(holds.providers_held(state).values())
    return {problem.key for problem in open_problems(state) if problem.name in held}


def open_problems(state):
    return cases.open_problems(File(state))


def reason_of(reason, message):
    return cases.reason_of(reason, message)


def show(state, table_of, now):
    return cases.show(File(state), table_of, now)


def show_by(state, loaded, now):
    """`show` with the tables of the settings: `repairs.show` for a cause tasks wait for repair, else `sources.<service>.show` or
    `providers.<p>.show`, `show_login` while the login is refused."""
    def table_of(problem):
        if problem.kind == SETTINGS:
            return AT_ONCE
        if problem.kind == need_cases.KIND:
            return loaded.value(f"machine.needs.{problem.name.partition(' on ')[0]}.show", AT_ONCE)      # a hub names the runner after it
        if problem.kind == cases.ENGINE:
            return loaded.value("repairs.show", {})
        return _value(loaded, problem, "show_login" if problem.reason.startswith(cases.LOGIN) else "show")

    return show(state, table_of, now)


def seen(state, key, since, now):
    cases.seen(File(state), key, since, now)


def visible(state, place):
    return cases.visible(File(state), place)


# ---- the settings of a repository

def unloaded(state, repository, error, now):
    """The settings of `repository` do not load (`error`): its problem, shown at once. Whether it was not shown before."""
    key = f"{SETTINGS}:{repository}"
    wait(state, key, SETTINGS, repository, str(error), None, now, 0)      # no `settle`: broken again after a load is told anew
    return show(state, lambda problem: AT_ONCE if problem.key == key else {}, now)


def loaded_again(state, repository, now):
    answered(state, f"{SETTINGS}:{repository}", now)


def keep_served(state, served, now):
    """A repository no longer in `served` has no problem of its settings, no pass and no task that waits: nothing would load or step it again."""
    for problem in open_problems(state):
        if problem.kind == SETTINGS and problem.name not in served:
            answered(state, problem.key, now)
        for repository in problem.unread:
            if repository not in served:
                heard(state, repository, now)
        for ref in problem.waiting:
            if ref.rpartition("#")[0] not in served:
                cases.drop(File(state), ref, now)


# ---- the service of an engine a task waits for

def service_of(engine, source):
    """`(key, name)` of the service behind `source` (the `source` of an adapter's error) for the repository of `engine`; the git
    remote is the code host's."""
    tracker, host = (trackers.source_name(engine.loaded, engine.repository, kind) for kind in ("tracker", "host"))
    name = host if source == GIT else source
    kind = "tracker" if name == tracker and name != host else "host"
    return f"service:{account_name(engine, kind, name)}", name


def unanswered(engine, source, reason, ref, now):
    """`ref` waits for the service of `source`, which does not answer (`reason`: what is wrong)."""
    key, name = service_of(engine, source)
    wait(engine.state, key, "service", name, reason, ref, now, engine.loaded.source_value(name, "settle"))


def failed_call(engine, error, ref, now):
    """The same for `error`, a failure of a service an adapter raised (`run.service_error`)."""
    message = getattr(error, "stderr", None) or str(error)
    unanswered(engine, getattr(error, "source", "github"), reason_of(error.reason, message), ref, now)


def unanswered_pass(engine, error, now):
    """A discovery pass of `engine`'s repository met `error`, a failure of a service (`run.service_error`): when it is the tracker that
    did not answer, that is its problem, whether or not a task waits. Whether it is the tracker."""
    source = getattr(error, "source", "github")
    if source != trackers.source_name(engine.loaded, engine.repository, "tracker"):
        return False
    key, name = service_of(engine, source)
    reason = reason_of(error.reason, getattr(error, "stderr", None) or str(error))
    cases.missed(File(engine.state), key, name, reason, engine.repository, now, engine.loaded.source_value(name, "settle"))
    return True


def heard(state, repository, now):
    """A discovery pass of `repository` is answered, or none is made any more."""
    cases.heard(File(state), repository, now)


def writes_count_from(engine):
    """For `held.sync`: from when an open write of `engine`'s repository is counted, None while its service is down. A push is the
    code host's; a write of no service (a legacy run) counts from when it was made."""
    store = File(engine.state)

    def since(found):
        written = datetime.fromisoformat(found.at)
        if found.op.port == "run":
            return written
        source = trackers.source_name(engine.loaded, engine.repository, "tracker" if found.op.port == "tracker" else "host")
        return cases.counts_from(store, service_of(engine, source)[0], written)

    return since


def busy_source(engine, intake, source, ref, now):
    """`ref` waits for `source`: its problem, when the source has refused the account (a window of our own that is full is no
    failure of the service)."""
    key, name = service_of(engine, source)
    found = intake.store.busy(key.removeprefix("service:"))
    if found is not None and found.until > now.timestamp():
        unanswered(engine, name, reason_of("rate_limited", busy_text(name, found.until)), ref, now)


def stepped(engine, intake, ref, outcome, now):
    """What the outcome of a step of `ref` that raised nothing says of the service it may wait for: a wait for a busy source joins
    its problem, a wait for a source changes nothing, as does a step that called nothing, and any other outcome means that the services
    `ref` waited for answer. A step stopped by a failure of `ref` itself takes it off them, as a step that raised does."""
    if outcome.own_failure:
        leave(engine.state, ref, now)
        return
    decision = outcome.decision
    waits = decision.step if isinstance(decision, Wait) else ""
    if waits.startswith("source ") and intake is not None:
        busy_source(engine, intake, waits.split()[1], ref, now)
    if (outcome.note or "").startswith(LACKS):
        return      # it stays on the problem of the machine it waits for
    if waits in ("busy", "stopping") or waits.startswith(("write held:", "write refused:", "branch busy:")):
        return
    if not (waits.startswith(("source ", "waits for facts")) or waits.endswith(" does not answer")):
        passed(engine.state, ref, now, _held_keys(engine.state))
