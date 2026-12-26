"""What the core and its front door share: the settings and their notices, the views of the tasks, the update of the code, the notifications and the
units of the machine.

`Daemon` is the front door of the core (`dispatch/adapters/door.py`): the API's routes, the bot's taps and the fleet's commands reach the engine
through it. It steps and reads nothing: the core does (`dispatch/adapters/serve.py`). The files it keeps are under `<state>/daemon/`.

The core runs the code of its own checkout: `daemon.runtime_path`, a clone only the engine updates, else the one the package is in.
`daemon.code_repository` names the repository that code is of (unset = never restarts). A commit of `daemon.code_ref` (a branch or a tag; unset =
that repository's base) that differs from the one the code started at, with `daemon.restart_on_update` on, updates the checkout (`Checkout`) and
exits with `RESTART_CODE`, which the unit (`RestartForceExitStatus=75`) starts again. A ref the remote does not have, or a checkout that cannot be
updated (dirty, diverged, git failed), is the inbox entry `daemon: cannot update` of the journal `<repository>#0`.
"""
from .. import shipped
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from ..common import pathinstall, versions
from . import (api_json, bridge, chat, events, findings, funnel, inbox, notify, orphans, refs, run, settings, machine_check as machine_check_, store, take, webhooks)
from ..dispatch.adapters import facts as core_facts
from ..dispatch.adapters import front
from ..dispatch.application import failures as failed_steps
from ..intake.domain.budget import busy_text
from .agent import RUNNING
from .decisions import Ask, End, Step
from .journal import Journal, ReadOnly, state_root
from .rounds import begun, last_ended, stopped_round
from .writes import gate, held
from . import fleet as fleet_
from . import entries as entries_module
from .fleet import known as fleet_known, roots as fleet_roots
from .fleet import relay
from . import problems
from ..dispatch.application import needs as need_cases
from .works_on import SOURCES, Found
from .ports import NotifyError
from .adapters import github

UNIT = "vataga-engine.service"
CORE_UNIT = "vataga-core.service"
GAVE_UP = "gave up"
RATE_LIMITED = "GitHub rate limit"      # what a notice of a paused read begins with
RATE_LIMITED_TOKEN = "rate limit"
IDLE = "the queue stands still"
RESTART_CODE = 75           # the exit when its code moved: `RestartForceExitStatus=75` of the unit starts it again
NOT_UPDATED = "daemon: cannot update"
NOT_UPDATED_TOKEN = "update"
IDLE_TOKEN = "idle"
LEGACY_EVERY = 5            # seconds between the sweeps of the runs started without isolation


REPAIR = "repair:"      # what begins the key of the problem of a cause tasks wait for repair
UNLOADED, UNLOADED_TOKEN = "settings do not load", "settings"      # a repository whose settings do not load


def without_host(repository, state, loaded):
    """What the journal 0 of a repository whose settings do not load is written through."""
    return SimpleNamespace(repository=repository, state=state, loaded=loaded, host=None)


def tell_unloaded(repository, state, error, source, now):
    """The settings of the repository do not load: one problem of the store. Whether it was not shown before."""
    close_notice(repository, state, source, "replaced")
    return problems.unloaded(state, repository, error, now)


def close_unloaded(repository, state, source, now):
    """The settings of the repository load again."""
    close_notice(repository, state, source, "loaded")
    problems.loaded_again(state, repository, now)


def close_notice(repository, state, source, result):
    """An earlier engine told it as a notice of journal 0: one still open is closed."""
    notices = Journal(repository, 0, state)
    if ask := inbox.open_ask_of(notices.read(), UNLOADED_TOKEN, UNLOADED):
        notices.append(inbox.closing_step(ask, source, result))


# ---- what is on disk: the lock and the wake files

def settings_signature(machine_file, loaded):
    """`{file: modification time}` of every settings file that counts for the machine file `machine_file` and its settings `loaded`."""
    repo = settings.settings_repo(machine_file)
    files = [machine_file, machine_file.parent / settings.ENGINE_FILE]
    if repo is not None:
        files += [repo / settings.REPOSITORY_FOLDER / f"{name}.toml" for name in loaded.names("repositories")]
    root = machine_file.parent
    files += [root / "fleet.toml", fleet_known.file_of(root),      # the providers of the other machines
              *sorted((root / "fleet").rglob("*.toml")),      # what the hub sent a runner
              *sorted((root / ".fleet-repositories").rglob("*.toml"))]      # its repositories named like a former hub's archive
    return {str(file): file.stat().st_mtime_ns if file.exists() else None for file in files}


def folder(state):
    return (Path(state) if state is not None else state_root()) / "daemon"


def wake(state, reference, loaded, kind="answered"):
    """Tell the core that task `reference` (`<repository>#<task>`) has something new, as its event `kind` (`answered`, or `stop` for the
    owner's stop). Nothing of a repository that is not handed over is the core's."""
    front.tell(state, loaded, kind, reference)


def wait_for_disk(loaded, state, journal, reference, node, token, error, moment, source):
    """Keep that the step `node` of `reference` waits for the need of the disk: its task joins the need's problem and its journal says so."""
    name = next((need.name for need in machine_check_.needs(loaded) if need.check == "disk"), "disk")
    problems.wait(state, need_cases.key(name), need_cases.KIND, name, str(error), reference, moment, 0)
    journal.append({"waiting": node, "waiting_for": "machine", "need": name, "reason": str(error), "source": source,
                    **({"token": token} if token else {})})


# ---- the rules the daemon applies

cause_of = failed_steps.cause_of


def failures(entries, step, retries=lambda step: True):
    """How many times in a row `step` has failed at the end of the journal: refused (`aborted`), raised (`error`) or a `failed` result. A result
    of the step or an entry of the owner starts the count again; a run that ended for a cause outside the model is not counted
    (`failures.in_row`)."""
    return failed_steps.in_row(entries, step, failed_steps.FAILED_CAUSES, retries)


def transient_in_a_row(entries, step):
    """How many failures of a service `step` met in a row at the end of the journal (they set the backoff). Any other entry of the step starts again."""
    found = 0
    for entry in reversed(entries):
        if entry.get("source") == "owner":
            break
        if step in (entry.get("error"), entry.get("waiting")) and entry.get("transient"):      # `error`: how an older engine wrote it
            found += 1
        elif step in (entry.get("aborted"), entry.get("error"), entry.get("step")):
            break
    return found


def transient_retry_at(entries, step, reason, now, poll, reset):
    """When a step that met a failure of a service is tried again: a rate limit after its `reset` (0: not known), anything else after a backoff that
    doubles with each error in a row, from `poll` up to an hour."""
    if reason == "rate_limited" and reset > now:
        return reset
    return now + min(poll * 2 ** (transient_in_a_row(entries, step) - 1), 3600)


def service_wait(entries, error, step, token, now, poll, reset):
    """`(entry, retry_at)` for a step that met `error`, a failure of a service: the wait to journal in place of an `error`, and when the step
    is tried again. `entries`: the journal before it; `reset`: of GitHub's rate limit, no time for another service. None when `error` is the task's."""
    found = run.service_error(error)
    if found is None:
        return None
    entry = {"waiting": step, "transient": True, **({"token": token} if token else {})}
    same = [e for e in entries if entries_module.token_of(e) == token]
    source = getattr(found, "source", "github")
    reset = reset if source == "github" else 0
    retry_at = transient_retry_at([*same, entry], step, found.reason, now, poll, reset)
    entry["reason"] = busy_text(source, retry_at) if found.reason == "rate_limited" and reset > now else f"{source} does not answer"
    return entry, retry_at


def again_in_a_row(entries, step):
    """How many runs of `step` in a row ended for a cause outside the model at the end of the journal (`failures.in_row`: a refusal of the
    provider and a run refused to resume its session are not counted)."""
    return failed_steps.in_row(entries, step, failed_steps.RUN_CAUSES, lambda step: False)


def just_again(entries, step):
    """Whether the last thing that happened to `step` is a run that ended for a cause outside the model."""
    last = next((e for e in reversed(entries) if step in (e.get("aborted"), e.get("error"), e.get("step"))), {})
    return bool(last.get("aborted") == step and cause_of(last))


def gave_up(entries):
    """The daemon's own open question (`<step>: gave up`): nothing is stepped until the owner answers it."""
    return inbox.held(inbox.open_ask(entries))


def in_window(now, windows):
    """Whether the time of `now` is inside one of the windows "HH:MM-HH:MM" (a window may pass midnight)."""
    minute = now.hour * 60 + now.minute
    for window in windows:
        (a, b), (c, d) = (map(int, part.split(":")) for part in window.split("-"))
        start, end = a * 60 + b, c * 60 + d
        if (start <= minute < end) if start <= end else (minute >= start or minute < end):
            return True
    return False


def rank(order, discovered):
    """`{reference: position}`: the owner's `order` first, then the others as discovered."""
    place = {reference: index for index, reference in enumerate(order)}
    return {reference: place.get(reference, len(order) + index) for index, reference in enumerate(discovered)}


def handles_of(entries):
    """The handle of the last start of each started and unfinished role step."""
    return [handles[-1] for started in run.unfinished(entries).values()
            if (handles := [e["handle"] for e in started if e.get("handle")])]


def agents_running(engine, handles):
    """How many of the agents of `handles` still run. A run that is `running` only for what its dead capture left (`leftover`) has no
    agent: its task is stepped, and the step stops what is left or gives up."""
    if not handles:
        return 0
    leftover = getattr(engine.agent, "leftover", None)
    return sum(engine.agent.poll(handle) == RUNNING and not (leftover is not None and leftover(handle)) for handle in handles)


def agent_running(engine, entries):
    """Whether the agent of a started and unfinished role step still runs, by its handle."""
    return bool(agents_running(engine, handles_of(entries)))


def to_finish(engine, entries):
    """Whether a started step has no running agent: there is a result to record, or a step to run again."""
    return len(run.unfinished(entries)) > agents_running(engine, handles_of(entries))


# ---- the daemon's own code

#: run with the code of the commit to be checked out; the argument is the machine file
LOAD_CHECK = """import inspect, sys
from vataga import shipped
from vataga.engine import settings
extra = {"others_stop": True} if "others_stop" in inspect.signature(settings.load).parameters else {}
settings.load(None, sys.argv[1], shipped=shipped.DIR, **extra)
"""


class CannotUpdate(Exception):
    """The checkout cannot be brought to the ref (no such ref, dirty, diverged, or git failed); the message says why."""


class Unreachable(CannotUpdate):
    """`git ls-remote` failed or ran too long, so the remote is lost: the next look may succeed."""


class FetchFailed(CannotUpdate):
    """The remote answered, but `git fetch` failed or ran too long: reported, and tried again at the next poll."""


class Checkout:
    """The git checkout the daemon's code runs from."""

    timeout = None          # seconds a command that reads the remote may take (`daemon.code_git_timeout`)

    def __init__(self, folder=None):
        self.folder = Path(folder) if folder is not None else Path(__file__).resolve().parents[1]
        self.machine_file = None        # the settings of the machine a commit must load before it is checked out

    def git(self, *args):
        remote = args[0] in ("ls-remote", "fetch")         # only these are cut off: a killed local command may leave the checkout half written
        failure = {"ls-remote": Unreachable, "fetch": FetchFailed}.get(args[0], CannotUpdate)
        try:
            found = subprocess.run(["git", "-C", str(self.folder), *args], capture_output=True, text=True,
                                   timeout=self.timeout if remote else None)
        except subprocess.TimeoutExpired:
            raise failure(f"git {args[0]} took longer than {self.timeout} s") from None
        if found.returncode:
            raise failure((found.stderr or found.stdout).strip() or f"git {args[0]} failed")
        return found.stdout.strip()

    def head(self):
        """The commit of the code, or None when the package is not run from a git checkout (an installed wheel)."""
        try:
            self.git("ls-files", "--error-unmatch", "__init__.py")        # the folder's own files are tracked
            return self.git("rev-parse", "HEAD")
        except (CannotUpdate, OSError):
            return None

    def find(self, remote, ref):
        """`(full name, commit)` of the branch `ref` of `remote`, else of its tag `ref` (an annotated one: the commit it tags)."""
        branch, tag = f"refs/heads/{ref}", f"refs/tags/{ref}"
        lines = self.git("ls-remote", remote, branch, tag, f"{tag}^{{}}").splitlines()
        found = {name: commit for commit, name in (line.split("\t") for line in lines)}
        for full, listed in ((branch, branch), (tag, f"{tag}^{{}}"), (tag, tag)):
            if listed in found:
                return full, found[listed]
        raise CannotUpdate(f"{remote} has no branch or tag {ref}")

    def resolve(self, remote, ref):
        """The commit of the branch head or the tag `ref` of `remote`."""
        return self.find(remote, ref)[1]

    def check_settings(self, commit):
        """CannotUpdate when the code of `commit` cannot load the settings of the machine: its own loader reads them, from an export of the
        commit. Nothing is checked with no `machine_file`."""
        if self.machine_file is None:
            return
        top = self.git("rev-parse", "--show-toplevel")
        package = self.folder.resolve().relative_to(Path(top).resolve())
        if not self.git("ls-tree", "--name-only", "--full-tree", commit, "--", (package / "engine" / "settings.py").as_posix()):
            raise CannotUpdate(f"the code at {commit[:12]} cannot load the settings of the machine: settings loader is missing")
        try:
            with tempfile.TemporaryDirectory() as folder:
                archive = Path(folder) / "code.tar"
                self.git("-C", top, "archive", "-o", str(archive), commit)
                code = Path(folder) / "code"
                with tarfile.open(archive) as packed:       # our own export; Python before 3.11.4 has no extraction filters
                    packed.extractall(code, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
                found = subprocess.run([sys.executable, "-B", "-c", LOAD_CHECK, str(self.machine_file)], cwd=code / package.parent,
                                       env={**os.environ, "PYTHONPATH": str(code / package.parent)}, capture_output=True, text=True,
                                       timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise FetchFailed(f"the check of the settings took longer than {self.timeout} s") from None
        except OSError as error:            # such as a full disk: tried again
            raise FetchFailed(f"the settings of {commit[:12]} could not be checked: {error}") from None
        except tarfile.TarError as error:
            raise CannotUpdate(f"the export of {commit[:12]} cannot be read: {error}") from None
        if found.returncode:
            lines = found.stderr.strip().splitlines()
            raise CannotUpdate(f"the code at {commit[:12]} cannot load the settings of the machine: {lines[-1] if lines else found.returncode}")

    def update_to(self, remote, commit):
        """Fast-forward the checkout to `commit` (fetched from `remote`); whether HEAD moved. CannotUpdate on a checkout that is
        not a git checkout of the daemon's code, a dirty one, a commit it cannot reach or one HEAD is not an ancestor of; HEAD
        then stays."""
        if self.head() is None:
            raise CannotUpdate("the code is not run from a git checkout")
        if self.git("status", "--porcelain", "--untracked-files=no"):
            raise CannotUpdate("the checkout has uncommitted changes")
        before = self.git("rev-parse", "HEAD")
        if before == commit:
            return False
        self.git("fetch", remote, commit)
        self.check_settings(commit)
        try:
            self.git("merge", "--ff-only", commit)
        except CannotUpdate as error:
            raise CannotUpdate(f"the checkout cannot fast-forward to {commit[:12]}: {error}") from None
        if self.git("rev-parse", "HEAD") != commit:         # `merge` of a commit HEAD already holds changes nothing
            raise CannotUpdate(f"the checkout is ahead of {commit[:12]}")
        return True

    def update(self, remote, ref):
        """Check out the commit of `ref`: a branch is checked out and fast-forwarded, a tag detached; whatever was checked out
        before is left, also in a checkout that is not the daemon's own. CannotUpdate on a dirty checkout, on a local branch that
        holds commits the remote's lacks, or when git fails; HEAD then stays."""
        if self.git("status", "--porcelain", "--untracked-files=no"):
            raise CannotUpdate("the checkout has uncommitted changes")
        full, commit = self.find(remote, ref)
        self.git("fetch", remote, full)
        self.check_settings(commit)
        if full.startswith("refs/tags/"):
            self.git("checkout", "--detach", commit)
        else:
            if self.git("for-each-ref", "--format=%(refname)", full) and self.git("rev-list", "--max-count=1", f"{commit}..{full}"):
                raise CannotUpdate(f"the local branch {ref} has diverged from {remote}")
            self.git("checkout", "--no-track", "-B", ref, commit)      # one command: a refused one moves nothing


def starting_point(engine, workflow, create):
    """When the daemon first polled `workflow` of the repository (the `at` of its `started_from` entry in journal 0, written once);
    None when there is none and `create` is off."""
    notices = Journal(engine.repository, 0, engine.state)
    for entry in notices.read():
        if entry.get("started_from") == workflow:
            return entry["at"]
    return notices.append({"started_from": workflow, "source": "daemon"})["at"] if create else None


def find(engine, create, queue=None):
    """The references the workflows of the repository find through their sources, `[(Ref, version)]`, with the groups (epics) they name.
    `queue` is the poll's read of the tracker's queue (`works_on.QueueRead`, None when it failed); the sources of the queue take it. A workflow that starts from now and has no starting point yet is skipped when `create` is off, written when on."""
    loaded, found = engine.loaded, Found()
    for workflow in refs.enabled(loaded, engine.repository):
        value = lambda key: loaded.workflow_value(engine.repository, workflow, key)
        since = None
        if value("starts_from_now"):
            since = starting_point(engine, workflow, create)
            if since is None:
                continue
        source = SOURCES[value("starts_from")]
        got = source.find(engine, workflow, since, queue) if source.reads_queue else source.find(engine, workflow, since)
        found += got
        found.groups.update(getattr(got, "groups", {}))
        found.marks.update(getattr(got, "marks", {}))
        found.tasks.update(getattr(got, "tasks", {}))
    return found


def close_newer(engine):
    """The notice of runs a newer release started is over once no task of the repository waits on one."""
    notices = Journal(engine.repository, 0, engine.state)
    before = notices.read()
    if (ask := inbox.open_ask_of(before, run.NEWER_RUNS_TOKEN, run.NEWER_RUNS)) is None:
        return
    for repository, name in Journal.all(engine.state):
        if repository != engine.repository:
            continue
        journal = Journal(repository, name, engine.state)
        if journal.unreadable():
            return      # not known whether it waits on a run: the notice stays
        entries = journal.read()
        ref = None
        if any("stands" in entry for entry in entries):
            try:
                ref = refs.of_name(engine.loaded, repository, name)
            except ValueError:      # a journal of no workflow of the settings
                pass
        if run.newer_handles(engine, ref, entries):
            return
    for repository, name in chat.outboxes(engine.state):
        if repository == engine.repository and chat.newer_in(engine, chat.outbox_named(engine, name)):
            return
    notices.append(inbox.closing_step(ask, "daemon", "taken over"))


class RepairProblems:
    """One problem of the store for each cause tasks wait for repair (key `repair:<key>`, ADR 0022), shown as `repairs.show` says.
    The waits are kept in memory: every journal of a repository is read once, then those of the tasks that were stepped or wait."""

    def __init__(self):
        self.waits, self.read = {}, set()       # reference -> (its `Ref`, the key); the repositories whose journals were all read
        self.raised = {}        # reference -> (name of the wait, line that raised, commit): the waits a finding may be entered for

    def due(self, engines):
        return any(repository not in self.read for repository in engines)

    def look(self, engine, ref, entries=None):
        if entries is None and Journal(ref.repository, ref.name(), engine.state).unreadable():
            return      # what it waits for is not known: what was seen before stands
        entries = Journal(ref.repository, ref.name(), engine.state).read() if entries is None else entries
        found = None
        if any("repair" in entry for entry in entries):
            found = failed_steps.waiting(entries, run.retries_of(engine, ref, entries))
        self.raised.pop(ref.text(), None)
        if found:
            self.waits[ref.text()] = (ref, found["key"])
            if found.get("raised_at") and not findings.looks_into_findings(engine, ref.workflow):
                index = next(i for i, entry in enumerate(entries) if entry is found)
                self.raised[ref.text()] = (f"{ref.text()}@{index}", found["raised_at"], found.get("engine"))
        else:
            self.waits.pop(ref.text(), None)

    def enter(self, target, looked, served, log):
        """One finding for each cause a step raised, in the repository of `target`, from the waits of the repositories `looked`, of those
        `served`."""
        causes = {key: [] for key in findings.waited_causes(target)}     # one with no wait left here ends its recorded ones
        for reference, raised in sorted(self.raised.items()):
            if reference in self.waits and self.waits[reference][0].repository in looked:
                causes.setdefault(self.waits[reference][1], []).append(raised)
        for key, raised in causes.items():
            _, line, commit = raised[0] if raised else (None, None, None)
            try:
                findings.enter_repair(target, key, line, commit, [wait for wait, _, _ in raised], looked, served)
            except Exception as error:      # one cause that cannot be entered must not keep the others, or the problems, out
                log(f"engine: {target.repository}: no finding was entered for the repair of {key}: {error}")

    def sync(self, engines, served, stepped, state, source, now, target=None, log=print):
        """Bring the problems up to what the tasks of `engines`' repositories wait for; `served`: all the repositories the engine serves, those
        another reader looks at among them; `stepped`: the `Ref`s stepped since the last call.
        Whether a problem or a journal changed. `target`: the engine of `repairs.repository`, None when nothing is entered."""
        retired = False
        self.read &= set(engines)       # one that left is read again when it comes back: its waits may have changed meanwhile
        for repository, engine in sorted(engines.items()):
            if repository not in self.read:
                for ref, entries in run.journals_of(engine):
                    self.look(engine, ref, entries)
                retired = retire_repair_notices(repository, engine.state if engine.state is not None else state, source) or retired
                self.read.add(repository)
        for ref in [*stepped, *(ref for ref, _ in list(self.waits.values()))]:
            if ref.repository in engines:
                self.look(engines[ref.repository], ref)
        waits = {}
        for reference, (ref, key) in sorted(self.waits.items()):
            if ref.repository in engines:
                waits.setdefault(f"{REPAIR}{key}", (key, []))[1].append(reference)
        if target is not None:
            self.enter(target, set(engines), set(served), log)
        return problems.repairs_held(state, waits, set(engines), now) or retired


def report_old_keys(loaded, said: set, log, who: str) -> None:
    """Log every old key a load read as the new one, once per load, and once (`said`) every failure limit a file still sets."""
    for file, old in loaded.renamed:
        log(f"{who}: {file}: {old} is read as repository_defaults.enabled_workflows; rename it")
    for file, key in loaded.unread_limits():
        if (file, key) not in said:
            said.add((file, key))
            log(f"{who}: {file}: {key} is set, but new rounds do not read it: a task whose step keeps failing waits for repair")
    for file, key in loaded.dead_keys():
        if (file, key) not in said:
            said.add((file, key))
            log(f"{who}: {file}: {key} does nothing and can be removed")


def report_unrepairable(loaded, repository, log):
    """Say at the load that `repairs.repository` names a repository no failure of the engine can be entered in."""
    if repository != loaded.value("repairs.repository"):
        return
    try:
        findings.workflow_of(loaded, repository)
    except ValueError as error:
        log(f"engine: repairs.repository is {repository!r}, but no failure of the engine is entered there: {error}")


def retire_repair_notices(repository, state, source):
    """Close the notices `repair:<key>` an earlier engine left in journal 0: the problems stand in their place. Whether it closed one."""
    journal = Journal(repository, 0, state)
    asks = [ask for ask in inbox.open_asks(journal.read()) if ask.get("token", "").startswith(REPAIR)]
    for ask in asks:
        journal.append(inbox.closing_step(ask, source, "replaced"))
    return bool(asks)


# ---- the daemon

def head_in(entries):
    """The last head the journal names, None when it names none."""
    return next((e["head"] for e in reversed(entries) if e.get("head")), None)


def journal_class(entries, on_end, tags):
    """`ended` (the last round delivered or closed its task and was cleaned up: nothing to read), `cleaned` (cleaned up after its end, but
    it may be open: the tracker says) or `open`. By the tags of the nodes (`tags`: node -> its tags, as `Flow.tags`); no read."""
    end = last_ended(entries)
    if not any(e.get("step") == on_end and e.get("result") in ("ok", run.KEPT) for e in entries[end + 1:]):
        return "open"
    if end < 0:
        return "cleaned"
    for entry in entries[last_ended(entries[:end]) + 1:end]:
        if entry.get("result") == "ok" and tags(entry.get("step")) & {"closes", "delivers"}:
            return "ended"
    return "cleaned"


def items_to_tell(daemon):
    """The rows the owner's phone is told of: the inbox's, but a problem goes there at its own time."""
    rows = api_json.items(daemon.state, daemon.engines().get, daemon.facts().get, daemon.loaded)
    return [row for row in rows if inbox.answerer_of(row["qid"]) is not inbox.answer_problem] \
        + [api_json.item(found, found.qid) for found in inbox.problem_items(daemon.state, "telegram")]


class Daemon:
    """The front door of the core; `dispatch/adapters/door.py` wires `slots_in_use`, `flush_chats` and `notice_writes` to the core's."""

    def __init__(self, machine_file, *, state=None, connect=run.connect, pool=None, clock=time.time, now=datetime.now, log=print,
                 load=lambda *args, **kw: settings.load(*args, shipped=shipped.DIR, others_stop=True, **kw), checkout=None, funnel_run=funnel.execute,
                 notifier=None, stats=None, fleet=None, said=None):
        self.machine_file, self.state, self.connect = Path(machine_file), state, connect
        self.pool = pool or ThreadPoolExecutor(max_workers=32)
        self.clock, self.now, self.log, self.load = clock, now, log, load
        self.funnel_run = funnel_run
        self.stats = stats or github.STATS     # the GitHub requests of this process (see adapters/github.py)
        self.loaded = load(None, self.machine_file)
        self.unread_said = set() if said is None else said        # the `(file, key)` of the keys already said to be read by nobody; the core's
        self.report_old_keys(self.loaded)        # the first load too: an old key is logged once
        self.fleet = fleet or fleet_.connect(self.loaded, state, machine_file)
        bridge.LOG = log
        self.awaited = {}            # the steps in flight an update waits for: the core's
        self.cache = {}
        self.connected = {}          # repository -> its last engine
        self.unloaded = {}           # the repositories whose settings did not load at the last try
        self.deliveries = webhooks.Deliveries(folder(state) / "deliveries")
        self.event_log = None           # the event log, handed over by the door
        self.seen = self.signature()
        runtime = runtime_path(self.loaded)
        self.checkout = checkout or Checkout(runtime / "vataga" if runtime else None)
        self.started_at = self.checkout.head()      # the commit of the code that runs
        self.moved_to = None                        # the commit of the code's ref to bring the checkout to: no new step starts
        self.failed_for = None                      # the commit the update was refused for: tried again when the ref moves or at a restart
        self.refused = None                         # the reason last reported as `NOT_UPDATED`
        self.unreached = False                      # the update could not read the remote: tried again after the next look
        self.update_asked = None                    # the commit the hub asked to update to: no new step starts until it is done
        self.chat_gate = None                       # held from the update until the process exits: no chat message is sent
        self.asked_at = None                        # when `update_asked` was first set (`clock`): `daemon.update_wait` counts from it too
        self.moved_at = None                        # when `moved_to` was first seen (`clock`): `daemon.update_wait` counts from it
        self.waits_for = ""                         # "late" once the update logged that it stopped waiting
        self.exit_code = None
        self.keep_notifier = notifier is not None   # a notifier handed in stays
        self.notifier = notifier        # the Notify adapter of `telegram.via` (built at start, again after a change of `telegram.*`)
        self.tapped = False             # the notifier's taps are started
        self.sent = notify.Sent(state)
        self.digest_seen = None         # `(the last time of the digest, quiet hours)` the notifications were last looked at with
        self.inbox_changed = True       # a journal changed (or the process just started): the open questions are looked at again
        self.refused_until = None       # `clock` before which no digest and no notice `filed` is sent: one was refused
        self.stored = store.load(state, log)    # `store.Stored`: what an earlier release read, shown until the core reads it again

    # settings

    def signature(self):
        """The modification time of every settings file that counts."""
        return settings_signature(self.machine_file, self.loaded)

    def report_old_keys(self, loaded):
        """`report_old_keys` of a load of this daemon."""
        report_old_keys(loaded, self.unread_said, self.log, "engine")

    def reload(self, force=False):
        """Read the settings again when a file changed (`force`: whatever the files' times say, as after the API's own edit)."""
        found = self.signature()
        if found == self.seen and not force:
            return
        self.seen = found
        try:
            loaded = self.load(None, self.machine_file)
            self.report_old_keys(loaded)
            for repository in loaded.names("repositories"):
                try:
                    self.report_old_keys(self.load(repository, self.machine_file))
                except settings.SettingsError as error:     # broken workflows stop their repository, which `engine` tells
                    if not settings.of_workflows(error, repository):
                        raise
        except (settings.SettingsError, OSError) as error:
            self.log(f"engine: the settings changed but are not valid, the old ones stay: {error}")
            return
        telegram = lambda found: {key: value for key, value in found.values.items() if key.startswith("telegram.")}
        changed = telegram(loaded) != telegram(self.loaded)
        self.loaded, self.cache = loaded, {}
        self.failed_for = None          # an update refused for the old settings is tried again
        bridge.stop_changed(loaded)     # an adapter program whose `[adapters.<name>]` changed is started again by its next call
        if changed and self.notifier is not None and not self.keep_notifier:
            self.drop_notifier()
        self.inbox_changed = True

    def engine(self, repository):
        if repository not in self.cache:
            said = None
            try:
                try:
                    loaded = self.load(repository, self.machine_file)
                except settings.SettingsError as error:
                    said, self.unloaded[repository] = self.unloaded.get(repository), str(error)
                    if settings.handed_over(self.loaded, repository):
                        if tell_unloaded(repository, self.state, error, "daemon", self.moment()):
                            self.inbox_changed = True
                    raise
                self.unloaded.pop(repository, None)
                if settings.handed_over(loaded, repository):
                    close_unloaded(repository, self.state, "daemon", self.moment())
                self.report_old_keys(loaded)
                report_unrepairable(loaded, repository, self.log)
                self.cache[repository] = self.connected[repository] = found = self.connect(loaded, repository)
                found.commit = self.started_at or ""
            except Exception as error:      # a repository that cannot be reached must not stop the others
                if not isinstance(error, settings.SettingsError) or str(error) != said:     # settings that do not load are logged once
                    self.log(f"engine: {repository}: {error}")
                return None
        return self.cache[repository]

    def engine_of_runs(self, repository):
        """The engine the runs of the repository are looked at through, for counting only: its last one when its settings no longer load."""
        return self.engine(repository) or self.connected.get(repository)

    def served(self):
        """The repositories the daemon serves: those handed over to the engine (`engine = "new"`); the old code serves the rest. The API, its routes
        and its views see every one of them, a pulled one too."""
        return [name for name in self.loaded.names("repositories") if settings.handed_over(self.loaded, name)]

    def engines(self):
        found = {repository: self.engine(repository) for repository in self.served()}
        return {repository: engine for repository, engine in found.items() if engine is not None}

    def answering(self, repository):
        """For a served repository with no engine because its settings do not load: enough to close its notice. None for any other."""
        return self.stopped(repository) if repository in self.served() else None

    def stopped(self, repository):
        """For a repository whose settings do not load: what its journal 0 is written through (there is no host). None for any other."""
        if repository not in self.unloaded:
            return None
        return without_host(repository, self.state, self.loaded)

    def pulled_rows(self):
        """`{reference: dispatch.application.rows.Row}` of the tasks of the served repositories, from the core's store: the API's rows of them."""
        try:
            return front.holds(self.state, self.loaded, self.served(), self.clock(), settings.machine_name(self.loaded))
        except Exception as error:      # a store that cannot be read must not stop the API
            self.log(f"engine: the core's store is not read: {error}")
            return {}

    def value(self, key):
        return self.loaded.value(key)

    def loaded_of(self, repository):
        """The settings of a repository as its engine has them (its settings repository layer included), else the machine's."""
        engine = self.engine(repository)
        return engine.loaded if engine is not None else self.loaded

    def journal(self, engine, ref):
        root = self.fleet.root_of(ref.text())
        return ReadOnly(engine.repository, ref.name(), root) if root is not None else Journal(engine.repository, ref.name(), engine.state)

    def code_base(self):
        """`(repository, ref, remote)` of the code the daemon runs from (`ref`: `daemon.code_ref`, else the repository's base;
        None: its default branch), or None when the restart is off."""
        repository = self.value("daemon.code_repository")
        if not repository or not self.value("daemon.restart_on_update"):
            return None
        if self.started_at is None:
            return None
        ref = self.value("daemon.code_ref") or self.loaded.value(f"repositories.{repository}.base")
        return repository, ref, self.loaded.repository_value(repository, "remote")

    def look_at_code(self):
        """Resolve the code's ref; when it differs from the commit the code started at, stop dispatching."""
        found = self.code_base()
        if found is None:
            self.moved_to = None            # the restart is off: an update already due is dropped and dispatching goes on
            return
        repository, ref, remote = found
        engine = self.engine(repository) or self.stopped(repository)        # the code is followed also when its repository does not load
        if engine is None:
            return
        if not ref and engine.host is None:
            self.moved_to = None            # the default branch cannot be asked for: dispatching goes on
            return
        try:
            ref = ref or engine.host.default_branch()
        except Exception as error:          # the host may fail in any way: the next poll looks again
            self.log(f"engine: {repository}: the code's base could not be read: {error}")
            return
        try:
            self.checkout.timeout = self.value("daemon.code_git_timeout")
            head = self.checkout.resolve(remote, ref)
        except Unreachable as error:
            self.log(f"engine: {repository}: the code's ref {ref} could not be read: {error}")
            return
        except CannotUpdate as error:
            if self.moved_to is None:       # an update already due stays due: `update_code` reports what it cannot do
                self.not_updated(engine, ref, None, error)
            return
        self.unreached = False
        if head == self.started_at:
            self.moved_to = None
            self.close_refusal(engine, head)
        elif head == self.failed_for:
            self.moved_to = None
        elif head != self.moved_to:
            self.log(f"the code of {repository} moved to {head[:12]}: no new step starts; restarting when the running steps end")
            if self.moved_to is None:
                self.moved_at = self.clock()
            self.moved_to = head
            self.waits_for = ""

    def not_updated(self, engine, ref, head, error):
        """The one inbox notice of an update that cannot be made, in journal 0 of the code's repository."""
        reason = f"ref {ref}: {error}"
        notices = Journal(engine.repository, 0, engine.state)
        ask = inbox.open_ask_of(notices.read(), NOT_UPDATED_TOKEN, NOT_UPDATED)
        if reason == self.refused or ask:
            return
        self.refused = reason
        self.log(f"engine: {NOT_UPDATED}: {reason}")
        notices.append({"asked": NOT_UPDATED, "token": NOT_UPDATED_TOKEN, "options": {}, "head": head, "reason": reason, "source": "daemon"})

    def close_refusal(self, engine, head):
        """An earlier refusal is over."""
        self.refused = None
        notices = Journal(engine.repository, 0, engine.state)
        if ask := inbox.open_ask_of(notices.read(), NOT_UPDATED_TOKEN, NOT_UPDATED):
            notices.append(inbox.closing_step(ask, "daemon", "updated", head=head))

    def steps_ended(self):
        """Whether no step is in flight: the code may be replaced. A run (an agent, a command or a chat turn that outlives its step)
        is not waited for: the next daemon finds it by its handle. A step still in flight is waited for at
        most `daemon.update_wait` seconds from `moved_to`; then it counts as ended and the exit cuts it off."""
        if not self.awaited:
            return True
        if self.overdue():
            if self.waits_for != "late":
                self.log("the update waited long enough: exiting with the steps in flight")
                self.waits_for = "late"
            return True
        return False

    def overdue(self):
        """Whether `daemon.update_wait` seconds have passed since `moved_to` was seen or the hub asked for an update."""
        since = self.since()
        return since is not None and self.clock() - since >= self.value("daemon.update_wait")

    def since(self):
        """When the update being waited for began: the earlier of `moved_to` seen and `update_asked` set; None with none due."""
        starts = []
        if self.moved_to is not None and self.moved_at is not None:
            starts.append(self.moved_at)
        if self.update_asked is not None and self.asked_at is not None:
            starts.append(self.asked_at)
        return min(starts) if starts else None

    def update_to(self, commit):
        """The hub's `update <commit>`: no new step starts while it is asked; once none runs the checkout is fast-forwarded to `commit`
        and, when HEAD moved, the exit with `RESTART_CODE` is asked. False while a step still runs; True when done (also when the
        checkout was at `commit` already, with no restart). CannotUpdate says why it cannot, and the hold ends."""
        if self.update_asked is None:
            self.asked_at = self.clock()
        self.update_asked = commit
        try:
            if self.exit_code == RESTART_CODE:
                return False
            repository = self.value("daemon.code_repository")
            if not repository or self.started_at is None:
                raise CannotUpdate("the code is not run from a git checkout of a repository this machine updates from")
            if not self.steps_ended():
                return False
            if (gate := chat.hold_sends(self.state)) is None and not self.overdue():
                return False                        # past `daemon.update_wait` the send is cut off by the exit
            try:
                self.checkout.timeout = self.value("daemon.code_git_timeout")
                self.checkout.machine_file = self.machine_file
                moved = self.checkout.update_to(self.loaded.repository_value(repository, "remote"), commit)
            except BaseException:
                if gate is not None:
                    gate.close()
                raise
            if moved:
                self.log(f"the code is at {commit[:12]}: exiting with {RESTART_CODE} to start again on it")
                self.chat_gate = gate
                self.exit_code = RESTART_CODE
                return False
            if gate is not None:
                gate.close()
        except CannotUpdate:
            self.update_asked = None
            raise
        self.update_asked = None
        return True

    def update_code(self):
        """With no step in flight (or `daemon.update_wait` passed) and the ref moved: update the checkout and ask to exit with `RESTART_CODE`."""
        repository, ref, remote = self.code_base() or (None, None, None)
        if repository is None or self.moved_to is None or self.unreached or not self.steps_ended():
            return
        engine = self.engine(repository) or self.stopped(repository)
        if engine is None or (not ref and engine.host is None):
            return
        gate = chat.hold_sends(self.state)          # a send the API or the hub's relay is starting
        if gate is None and not self.overdue():
            return                                  # past `daemon.update_wait` the send is cut off by the exit, as a step is
        restarting = False
        try:
            ref = ref or engine.host.default_branch()
            self.checkout.machine_file = self.machine_file
            self.checkout.update(remote, ref)
            self.close_refusal(engine, self.moved_to)
            self.log(f"the code is at {self.moved_to[:12]}: exiting with {RESTART_CODE} to start again on it")
            self.chat_gate = gate
            self.exit_code = RESTART_CODE
            restarting = True
        except Unreachable as error:
            self.unreached = True
            self.log(f"engine: {repository}: the update failed, trying again after the next look: {error}")
            return
        except CannotUpdate as error:
            if not isinstance(error, FetchFailed):
                self.failed_for = self.moved_to     # not tried again until the ref moves or the daemon restarts
            self.not_updated(engine, ref, self.moved_to, error)
            self.moved_to = None            # no restart: dispatching goes on
        finally:
            if not restarting:                  # no restart: sends go on
                if gate is not None:
                    gate.close()
                self.flush_chats()          # what was queued while the gate was held

    def facts(self):
        """`{reference: store.Entry}` of what is known of each reference: the core's over what an earlier release stored. Nothing is read."""
        return {**self.stored.references, **self.of_served(core_facts.load(self.state))}

    def queue_trees(self):
        """`{repository: store.QueueTree}`: the queues as the core's passes keep them, over the stored ones."""
        served = set(self.served())
        return {**self.stored.queues, **{repository: tree for repository, tree in core_facts.queues(self.state).items() if repository in served}}

    def epics_stored(self):
        """`{reference of an epic: store.EpicEntry}`: the snapshots of the epics, as the core's passes keep them. Nothing is read."""
        return {**self.stored.epics, **self.of_served(core_facts.epics(self.state))}

    def of_served(self, kept):
        """The entries of `kept` (by reference) of the served repositories."""
        served = set(self.served())
        return {reference: entry for reference, entry in kept.items() if reference.rpartition("#")[0] in served}

    def listed(self):
        """`{reference: store.Listed}`: the tasks the lists and the epics showed, kept after they leave. Nothing is read."""
        return {**self.stored.tasks, **self.of_served(core_facts.listed(self.state))}

    # webhooks

    def receive(self, event, delivery, payload, provider="github"):
        """A delivery of the code host `provider`, from the API's thread: an event of the core, written at once and read by no one here
        (`front.hook`). False when its id was seen (a redelivery)."""
        if not self.deliveries.fresh(delivery):
            return False
        name = webhooks.repository_of(payload)
        repository = self.repository_named(name, provider) if name else None
        if repository is None:
            self.log(f"engine: the webhook {event} {delivery} is for {name!r}, which this machine does not serve")
            return True
        try:
            found = webhooks.concerns(event, payload, provider)
            woken = front.hook(self.state, self.loaded, repository, found, event, delivery)
            if found.poll:
                self.record_wake(repository, None, event, delivery, "polled")
            for reference in woken:
                self.record_wake(repository, reference, event, delivery, "woken")
        except Exception as error:      # the delivery is answered all the same: the core's safety pass reads what it missed
            self.log(f"engine: the webhook {event} {delivery} of {repository} was not written: {error!r}")
        return True

    def record_wake(self, repository, reference, event, delivery, what):
        """The `webhook` entry of the event log: what a delivery woke."""
        if self.event_log is None:
            self.event_log = events.Log(self.state, self.value("api.events_keep"))
        self.event_log.append("webhook", {"repository": repository, "ref": reference, "event": event, "delivery": delivery, "what": what})

    def repository_named(self, full_name, provider="github"):
        """The served repository whose host is `provider` and whose repository there is `owner/name`, else None."""
        for repository in self.served():
            try:
                loaded = self.loaded_of(repository)
                if webhooks.provider_of(loaded, repository) == provider \
                        and webhooks.PROVIDERS[provider].slug_of(loaded, repository).lower() == full_name.lower():
                    return repository
            except Exception:       # a repository that is not on that host is not this one
                continue
        return None

    def repository_queue(self, repository, key):
        """`repositories.<repository>.<key>` (`mode`, `schedule`, `parallel`), else `queue.<key>`."""
        return self.loaded_of(repository).value(f"repositories.{repository}.{key}", self.value(f"queue.{key}"))

    def slots_in_use(self, repository):
        return 0        # the core's door says what the core holds

    def free_slots(self):
        """The slots free of the core's: what a runner reports, less those its core holds."""
        return self.value("queue.parallel")

    def repository_rows(self):
        """Each served repository's mode, schedule, cap and slots in use, as the queue shows them."""
        return [{"name": name, **{key: self.repository_queue(name, key) for key in ("mode", "schedule", "parallel")},
                 "in_use": self.slots_in_use(name)} for name in self.served()]

    def ask_chat(self, ref):
        """A message was admitted (the API, the fleet relay): the event `chat` of the core's store, which the core flushes."""
        front.tell(self.state, self.loaded, "chat", ref.text())

    def flush_chats(self):
        """After an update that ends without a restart the messages left unsent are sent: the core's door says how."""

    def notice_writes(self):
        """The notices of the open writes are looked at at once: the core's door says how."""

    def moment(self):
        """The clock as a time, the one a problem is dated by."""
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def watched(self, batch):
        """The event log watcher saw new journal lines (any process wrote them): look at the questions now, not at the next poll."""
        self.inbox_changed = True

    def still_open(self, qid):
        return inbox.is_open(self.state, qid)

    def drop_notifier(self):
        """Forget the notifier (a new one is built on the next pass); a poll thread of the old one is told to stop."""
        stop = getattr(self.notifier, "stop", None)
        if stop:
            stop()
        self.notifier, self.tapped = None, False

    def connect_notifier(self):
        """Connect the notifier of `telegram.via` and start its taps (the menu button with them), once; a failure is logged and
        tried again at the next tick."""
        if not self.fleet.notifies() or self.tapped or not notify.ready(self.loaded):
            return
        try:
            found = self.notifier or notify.connect(self.loaded, self.log, answer=self.answer_tap, sent=self.sent, items=self.open_item)
            found.taps(self.value("telegram.poll_timeout"))
        except (NotifyError, OSError) as error:
            self.log(f"engine: notifications: {error}")
            return
        self.notifier, self.tapped = found, True

    def open_item(self, qid):
        """The `ItemJson` of the open question `qid`, or None when it is not open (what a tap is checked against)."""
        return next((one for one in items_to_tell(self) if one["qid"] == qid), None)

    def answer_tap(self, qid, option, user, text=None):
        """What an adapter's tap does (C3, C4): `option` is a choice key (`a:<id>`: `inbox.record_choice`; `c:<n>`: `inbox.record_custom`; `e:<option>`: `inbox.answer_qid`) or
        an engine option as it is (a bridge adapter), `text` the owner's words with it; `ok`, `already answered`, or `still open` (a
        recheck that proved nothing: the notice stays). The question of another machine is relayed to it:
        also `queued` (it has not answered yet) or its refusal."""
        if answerer := inbox.answerer_of(qid):
            try:
                answerer(self, qid, option[2:] if option.startswith("e:") else option, text)
            except inbox.AnswerError as error:
                if str(error) == "already answered":
                    return str(error)
                raise
            return "ok"
        if option.startswith("a:"):
            args = {"choice": option[2:], "text": None}
        elif option.startswith("c:"):
            args = {"custom": option}
        else:
            args = {"option": option[2:] if option.startswith("e:") else option, "text": text}
        if relayed := relay.answer(self, qid, args):
            status, body = relayed
            # Telegram shows at most 200 characters of a tap's reply.
            return "still open" if body.get("settled") is False else "ok" if status == 200 else "queued" if status == 202 else body["error"][:150]
        repository = qid.rpartition("@")[0].rpartition("#")[0]
        engine = self.engine(repository)
        if engine is None and qid.rpartition("@")[0].endswith("#0"):
            engine = self.answering(repository)
        if engine is None:
            raise inbox.AnswerError(f"{repository} is not served")
        try:
            found = inbox.apply_answer(engine, qid, args)
        except inbox.AnswerError as error:
            if str(error) == "already answered":
                return str(error)
            raise
        return "still open" if found.get("settled") is False else "ok"

    def notify_owner(self):
        """After a tick that saw a journal change or a poll, or when a time of the digest or an end of the quiet hours has come: tell the
        owner of the questions due (`notify.due`) and of the notices of the digest, once each. A refused digest or notice `filed` is
        tried again no sooner than `daemon.poll_interval` later; questions do not wait for it."""
        if not self.fleet.notifies() or not notify.ready(self.loaded):
            return
        now = self.now()
        clock = (notify.last_digest(self.value("telegram.digest_at"), now), notify.quiet(self.loaded, now))
        if clock != self.digest_seen:
            self.digest_seen, self.inbox_changed = clock, True
        if self.refused_until is not None and self.clock() >= self.refused_until:
            self.refused_until, self.inbox_changed = None, True
        if not self.inbox_changed:
            return
        self.connect_notifier()
        if not self.tapped:
            return              # not connected: inbox_changed stays, the next tick tries again
        self.inbox_changed = False
        try:
            completed = notify.run(self.loaded, self.notifier, self.sent, items_to_tell(self), self.now(),
                       self.log, self.still_open, since=lambda qid: inbox.notice_since(self.state, qid), told=self.close_told,
                       hold=self.refused_until is not None)
            if completed is False:
                self.refused_until = self.clock() + self.value("daemon.poll_interval")
        except (NotifyError, OSError) as error:
            self.log(f"engine: notifications: {error}")

    def close_told(self, qid):
        """Close the notice the owner was told of; a busy journal is tried again at the next pass."""
        try:
            machine, local = inbox.split_machine(qid)
            if machine:
                from .fleet import store
                if not any(c.kind == "told" and c.args.get("qid") == local for c in store.pending(self.state, machine)):
                    store.enqueue(self.state, machine, "told", {"qid": local})
            else:
                inbox.close_told(self.state, qid, self.value("inbox.answer_wait"))
        except inbox.AnswerError as error:
            self.log(f"engine: {qid}: the notice is not closed: {error}")
            self.inbox_changed = True

    def reconcile_funnel(self):
        """Make the Tailscale Funnel what `funnel.enabled` says; a failing `tailscale` is logged, never stops the queue."""
        try:
            done = funnel.reconcile(self.loaded, self.funnel_run)
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"engine: the Funnel is not reconciled: {error}")
            return
        if done.returncode:
            self.log(f"engine: the Funnel is not reconciled: {(done.stderr or done.stdout or '').strip()[:200]}")

# ---- the commands

def core_unit_text(machine_file, loaded=None, python=None, path=None, clone=None):
    """The user systemd unit of the core (`vataga engine core`): it restarts on failure and on the exit 75 of an update, and leaves the runs
    of its tasks going when it stops (`KillMode=process`; they run in their own sessions). `python` is the `daemon.python` setting (a name
    is looked up on the path outside virtual environments); `PYTHONPATH` names the clone, so any interpreter of the supported version
    imports the engine. The default clone is the source the install recorded: the running code may be a `versions/<commit>` directory that
    pruning removes."""
    stop_wait = loaded.value("daemon.stop_wait") if loaded else 60
    python = pathinstall.stable_python(python or (loaded.value("daemon.python") if loaded else None) or "python3", path)
    clone = Path(clone) if clone else versions.source_of() or Path(__file__).resolve().parents[2]
    path = (os.environ.get("PATH", "") if path is None else path).replace("%", "%%")
    command = " ".join(shlex.quote(word) for word in (python, "-m", "vataga", "--config", str(machine_file), "engine", "core"))
    return "\n".join([
        "[Unit]", "Description=vataga engine core: steps the repositories that are handed over", "After=network-online.target", "",
        "[Service]", "Type=simple", f"Environment=PATH={path}",
        f"Environment=PYTHONPATH={str(clone).replace('%', '%%')}", f"ExecStart={command.replace('%', '%%')}",
        "Restart=on-failure", "RestartForceExitStatus=75", "RestartSec=10", "KillMode=process", f"TimeoutStopSec={stop_wait + 30}", "OOMPolicy=continue", "",
        "[Install]", "WantedBy=default.target", ""])


def runtime_path(loaded):
    """`daemon.runtime_path` as a path; None when unset."""
    value = loaded.value("daemon.runtime_path")
    return Path(value).expanduser().resolve() if value else None


def clone_runtime(loaded):
    """Create the clone of `daemon.runtime_path` at the code's ref, from the remote of the source this install runs from. A clone
    already there is left alone: the engine moves it, between its runs. CannotUpdate when it cannot be made."""
    runtime = runtime_path(loaded)
    if runtime is None or (runtime / ".git").exists():
        return
    source = Checkout(versions.source_of() or Path(__file__).resolve().parents[2])
    repository = loaded.value("daemon.code_repository")
    remote = loaded.repository_value(repository, "remote") if repository else loaded.value("repository_defaults.remote")
    ref = loaded.value("daemon.code_ref") or (loaded.value(f"repositories.{repository}.base") if repository else None)
    runtime.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime.parent, prefix=f".{runtime.name}.") as scratch:
        building = Path(scratch) / "clone"
        source.git("clone", "--origin", remote, "--", source.git("remote", "get-url", remote), str(building))
        if ref:
            Checkout(building).update(remote, ref)
        try:
            building.rename(runtime)
        except OSError as error:
            raise CannotUpdate(f"the clone cannot be put at {runtime}: {error}") from None


def unit_dir():
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "systemd" / "user"


class CannotRemoveUnit(Exception):
    """The unit of the daemon could not be stopped and disabled; its file is kept."""


def systemctl(*args):
    """`systemctl --user <args>`; CannotRemoveUnit when it fails."""
    try:
        done = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
    except OSError as error:
        raise CannotRemoveUnit(f"systemctl: {error}") from None
    if done.returncode != 0:
        raise CannotRemoveUnit(f"systemctl --user {' '.join(args)} failed: {(done.stderr or done.stdout).strip()}")


def remove_daemon_unit(file, state=None):
    """Stop, disable and remove the daemon's unit `file`. No run is stopped: the unit kills only its main process (`KillMode=process`), and
    the watcher is ended first."""
    if not file.exists():
        return
    orphans.end_watcher(folder(state))
    systemctl("disable", "--now", file.name)
    file.unlink()
    systemctl("daemon-reload")


def install(machine_file, directory=None, state=None):
    """Create the runtime clone (`daemon.runtime_path`), write the unit of the core and take away the unit of the daemon an earlier release
    wrote; nothing is enabled or started. Returns the unit of the core."""
    core = (Path(directory) if directory else unit_dir()) / CORE_UNIT
    core.parent.mkdir(parents=True, exist_ok=True)
    machine_file = Path(machine_file).expanduser().resolve()
    loaded = settings.load(None, machine_file, shipped=shipped.DIR, others_stop=True)
    clone_runtime(loaded)
    core.write_text(core_unit_text(machine_file, loaded, clone=runtime_path(loaded)))
    remove_daemon_unit(core.with_name(UNIT), state)
    return core


@dataclass(frozen=True)
class Row:
    reference: str
    title: str
    step: str                   # queued | what the workflow is at | "" (no stored facts, a stored title)
    state: str                  # running | asks the owner | waiting | queued
    since: str                  # when the task's journal last changed ("" before it has one)
    last_output: str
    pr: str
    workflow: str = ""          # the reference's workflow, id and number (C2)
    id: str = ""
    number: int | None = None
    kind: str = "queued"        # now (begun) | queued | done (delivered this week)
    epic: dict | None = None    # the epic of the task (`placed`): {ref, title, done, all, read: True} | {ref, read: False} | None
    position: int | None = None # its place in the epic snapshot's order, from 1
    machine: str = ""           # the machine the fleet lease holds this task on, else the one whose journal is read; "" when neither
    hold: str = ""              # why no machine can run the task now (`dispatch/adapters/hub.note_waits`); "" when it is not held


def at_text(entries):
    stamp = entries[-1].get("at") if entries else None
    return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M") if stamp else ""


UNREADABLE_STEP = "waits: its journal cannot be read"


def waits_text(entries, node, token=""):
    """`waits: <node>` of the row, with why it holds when the wait says so."""
    found = run.reason_waits(entries).get(token)
    reason = found[1]["reason"] if found and found[1]["waiting"] == node else ""
    return f"waits: {node}: {reason}" if reason else f"waits: {node}"


def step_of(engine, ref, entries, facts=None, journal=None):
    """What the task's workflow is at, from the facts and the journal (the same replay a step does)."""
    if not entries:
        return "queued"
    asked = inbox.open_ask(entries)
    if inbox.held(asked):
        return f"asks: {asked['asked']}"
    flow = run.flow_of(engine, ref, entries, journal)
    if isinstance(flow, run.Outcome):
        return f"waits: {flow.decision.step}"
    if facts is None and isinstance(flow, run.SchemeFlow) and (node := run.held_node(engine, entries, flow)) is not None:
        return waits_text(entries, node.id)      # a caller without facts: a held task's may be the ones that cannot be read
    facts = facts or run.read(engine, ref, entries)
    decision = flow.decisions(facts, entries)[0]
    if isinstance(decision, Step):
        return decision.name
    if isinstance(decision, End):
        return f"ended: {decision.reason}"
    if isinstance(decision, Ask):
        return f"asks: {decision.step}"
    return waits_text(entries, decision.step, decision.token)


def tree_node(ref, stored):
    """The stored queue tree node of `ref`; None when no tree holds it."""
    tree = stored.queues.get(ref.repository)
    return tree.nodes.get(int(ref.id)) if tree is not None and ref.id.isdigit() else None


def stored_title(ref, stored):
    """The title of `ref` in the stored lists: the task list's, else the queue tree node's; "" when neither has one."""
    listed, node = stored.tasks.get(ref.text()), tree_node(ref, stored)
    return (listed.title if listed is not None else "") or (node.title if node is not None else "")


def work_ended(ref, entries, flow, known, stored):
    """Whether the journal of `ref` holds no work: its last round ended and was cleaned up; or it was cleaned up and the stored facts say the task is
    closed, or (no facts) its queue tree node says closed, or no queue lists it at all. Nothing is read."""
    on_end = flow.on_end()
    kind = journal_class(entries, on_end, flow.tags)
    if kind == "open":
        return False
    cleaned = max(i for i, e in enumerate(entries) if e.get("step") == on_end and e.get("result") in ("ok", run.KEPT))
    if begun(entries[cleaned + 1:], on_end):      # a round began after the cleanup: the work is open again
        return False
    if kind == "ended":
        return True
    if known is not None:
        return bool(known.closed)
    node = tree_node(ref, stored)
    if node is not None:
        return node.state == "closed"
    return ref.text() not in stored.tasks


def task_rows(loaded, engines, state, facts, titles=None):
    """A row for each task of `facts` (`{reference: store.Entry}`, the daemon's) and of the journals that is not closed and whose work has not ended
    (`work_ended`), in the owner's order. Nothing is read from the tracker or the code host: a reference with no stored read takes its title from the
    stored lists (`stored_title`), else from `titles` (`{reference: title}`, what the core's discovery pass listed it with), and has no step; with no title there either it shows `not read yet`. A task is read from one journal of those
    every machine holds (`fleet.roots.selected`). The machine of the row is the one that holds the lease of the task
    (`dispatch.adapters.hub.holders`, one snapshot), else the one of that journal; "" for this machine."""
    found, epics = {}, {}
    stored = core_facts.stored(state)
    from ..dispatch.adapters import hub as leasing       # which reads the engine
    leases = leasing.holders(state, loaded)
    journals = {}       # reference -> its journals, one per machine that holds one
    for one in fleet_roots.physical(state):
        journals.setdefault(one.reference, []).append(one)
    local_name = settings.machine_name(loaded)
    for repository, engine in engines.items():
        epics.update(take.groups(engine.loaded, repository, stored.queues.get(repository)))
        wanted = []
        for reference in facts:
            try:
                ref = refs.parse(loaded, reference)
            except ValueError:
                continue
            if ref.repository == repository:
                wanted.append(ref)
        for name in (held[0].name for held in journals.values() if held[0].repository == repository):
            try:
                ref = refs.of_name(loaded, repository, name)
            except ValueError:      # a journal of no workflow of the settings
                continue
            if ref not in wanted and run.runs_something(engine, ref):
                wanted.append(ref)
        by_order = take.mode(engine.loaded, repository) == take.ORDER
        taken = take.taken_ids(engine.loaded, repository, stored.queues.get(repository), findings.repair_tasks(engine)) if by_order else set()
        for ref in wanted:
            lease = leases.get(ref.text())
            source = fleet_roots.listed_from(state, ref.text(), journals.get(ref.text(), []), lease, local_name)
            journal = fleet_roots.journal_of(source) if source is not None else Journal(repository, ref.name(), engine.state)
            machine = source.machine if source is not None else ""
            entry = facts.get(ref.text())
            known = entry.facts if entry is not None else None
            if why := journal.unreadable():     # the task stands: what it did is not known, so nothing is derived from it
                title = known.title if known is not None else stored_title(ref, stored) or (titles or {}).get(ref.text()) or ref.name()
                pull = entry.pr if known is not None else None
                found[ref.text()] = (True, Row(
                    ref.text(), title, UNREADABLE_STEP, "waiting", "", why, pull.url if pull else "none", ref.workflow, ref.id,
                    api_json.number_of(loaded, ref), "now", machine=lease or machine))
                continue
            entries = journal.listed()
            if by_order and not entries and ref.id not in taken and take.from_queue(engine.loaded, repository, ref.workflow):
                continue            # not picked: it is no task of the queue (a card in the queue status shows as "not in the order")
            if (known is not None and known.closed and not entries) or work_ended(ref, entries, run.workflow_of(engine, ref), known, stored):
                continue
            asked = inbox.open_ask(entries)
            flow_end = run.workflow_of(engine, ref).on_end()      # a stopped round shows `ended` (its step reads `ended: stopped by the owner`), not `waiting`
            # the handles of a replica are of another machine: a step its journal left unfinished counts as running
            running = bool(handles_of(entries)) if machine else agent_running(engine, entries)
            state_name = ("running" if running else "asks the owner" if inbox.held(asked)
                          else "ended" if stopped_round(entries, flow_end) else "waiting" if entries else "queued")
            if known is None:
                listed = stored_title(ref, stored) or (titles or {}).get(ref.text(), "")
                title, step, pr = listed or ref.name(), "" if listed else store.NOT_READ, "none"
            else:
                pull = entry.pr
                title, step, pr = known.title, step_of(engine, ref, entries, known, journal), pull.url if pull else "none"
            found[ref.text()] = (bool(entries), Row(
                ref.text(), title, step, state_name, at_text(entries),
                inbox.last_output(engine, entries), pr, ref.workflow, ref.id, api_json.number_of(loaded, ref),
                "now" if entries else "queued", machine=lease or machine))
    repairs = [reference for engine in engines.values() for reference in findings.repair_tasks(engine)]
    order = take.expanded(take.order_of(loaded, repairs), epics, lambda repository: engines[repository].loaded if repository in engines else None)
    place = rank(order, list(found))
    return [found[r][1] for r in sorted(found, key=lambda r: (not found[r][0], place[r]))]


def done_rows(loaded, state, facts, since):
    """A row for each reference whose journal delivered it (a step with `delivers`, journalled ok) at or after `since` (an aware
    datetime), newest first. Nothing is read from the tracker or the code host: the title and the PR are the daemon's stored ones."""
    found = []
    for repository, name in Journal.all(state):
        try:
            ref = refs.of_name(loaded, repository, name)
        except ValueError:
            continue
        try:
            tags = run.flow_of_settings(loaded, ref.workflow, repository).tags
        except ValueError:      # a journal of a workflow that is no scheme
            continue
        journal = Journal(repository, name, state)
        if journal.unreadable():        # `task_rows` shows it as standing
            continue
        entries = journal.listed()
        mark = None
        for entry in entries:
            if "delivers" in tags(entry.get("step")) and entry.get("result") == "ok":
                try:
                    at = datetime.fromisoformat(entry["at"])
                except (KeyError, ValueError, TypeError):
                    continue
                if at >= since:
                    mark = (at, entry)
        if mark is None:
            continue
        known = facts.get(ref.text())
        pull = known.pr if known is not None else None
        url = (mark[1].get("data") or {}).get("pr_url") or (pull.url if pull else "none")
        title = known.facts.title if known is not None and known.facts is not None else ref.name()
        found.append((mark[0], Row(ref.text(), title, "done", "done", at_text([mark[1]]), "", url,
                                   ref.workflow, ref.id, api_json.number_of(loaded, ref), "done")))
    return [row for _, row in sorted(found, key=lambda one: one[0], reverse=True)]


def placed(rows, groups, snapshots):
    """`rows` with their epic and place in it: `groups` is `{epic reference: [member references]}` (the daemon's, from the queue
    lists) and `snapshots` `{epic reference: store.EpicEntry}`; a member of an epic with no snapshot yet has `epic: {ref, read: False}`."""
    out = []
    for row in rows:
        epic, position = place_of(row.reference, row.number, groups, snapshots)
        out.append(row if epic is None else replace(row, epic=epic, position=position))
    return out


def place_of(reference, number, groups, snapshots):
    """`(epic, position)` of the task `reference` (`number` in its tracker) as `placed` gives them; `(None, None)` of no epic."""
    epic = next((e for e, members in groups.items() if reference in members), None)
    if epic is None:
        epic = next((e for e, snap in snapshots.items() if number in snap.members and e.rpartition("#")[0] == reference.rpartition("#")[0]), None)
    if epic is None:
        return None, None
    snap = snapshots.get(epic)
    if snap is None:
        return {"ref": epic, "read": False}, None
    done = sum(m.state == "closed" for m in snap.members.values())
    position = snap.order.index(number) + 1 if number in snap.order else None
    return {"ref": epic, "title": snap.title, "done": done, "all": len(snap.members), "read": True}, position


def week_start():
    """The start (Monday, local time) of the current ISO week, as an aware datetime."""
    now = datetime.now().astimezone()
    return (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def render_tasks(rows):
    lines = []
    for row in rows:
        lines += [f"{row.reference}  {row.title}", f"  workflow: {row.workflow}", f"  step: {row.step or '-'}", f"  since: {row.since or '-'}",
                  f"  last output: {row.last_output or 'none'}", f"  pr: {row.pr}"]
    return lines or ["no tasks"]


def render_queue(loaded, rows, picked=None):
    """`picked` is `take.report` (or the queue the API answered): the take, the cards not in the order and the names that are nothing."""
    picked = picked or {}
    head = (f"mode: {loaded.value('queue.mode')}  parallel: {loaded.value('queue.parallel')}  "
            f"running: {sum(row.state == 'running' for row in rows)}")
    repositories = [f"{one['name']}  mode: {one['mode']}" + (f" ({', '.join(one['schedule'])})" if one["mode"] == "schedule" else "")
                    + f"  parallel: {one['parallel']}" + (f"  in use: {one['in_use']}" if "in_use" in one else "")
                    for one in picked.get("repositories", ())]
    values = picked.get("take") or {}
    if values:
        one = set(values.values())
        head += "  take: " + (one.pop() if len(one) == 1 else ", ".join(f"{name}={value}" for name, value in values.items()))
    return ([head] + repositories + [f"{index}. {row.reference}  {row.title}  {row.state}" for index, row in enumerate(rows, 1)]
            + [f"not in the order: {one['ref']}  {one['title']}" for one in picked.get("not_in_order", ())]
            + [f"resolves to nothing: {one['ref']}  {one['reason']}" for one in picked.get("unresolved", ())])
