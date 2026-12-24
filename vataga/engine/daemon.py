"""`vataga engine daemon`: a separate process that keeps the queue, notices changes and moves workflows on.

It adds no second state store. What a task is doing is its journal and the facts (tracker, code host, git); the daemon
only decides *when* to call `run.step` for one task, which then decides under the task's own lock. What it keeps in memory
(which tasks it knows, which are woken, what it last saw) is rebuilt from the trackers and the journals when it starts. On
disk it keeps two small things under `<state>/daemon/` (`~/.local/state/vataga/daemon/`): `lock` (held while a daemon
runs: the second one is refused, and `engine answer` finds out whether to signal) and `wake/` (one empty file per task
named by an answer: the signal). The queue's order, mode and numbers are settings (`queue.*`, `daemon.*`).

Changes that wake a task, each naming one task:
- the poll (every `daemon.poll_interval`): for each workflow of the repository (`enabled_workflows`) the references its source finds
  (`starts_from`; with `starts_from_now` only what is newer than the starting point kept in journal 0). A reference not yet known,
  or an ended one found again with a new version, is woken; a known one whose version changed is read at once; a task whose facts (its
  status, state, head, PR, checks) differ from the last read; a task whose facts did not differ at its last read is read
  again only every `daemon.quiet_poll_interval` (a step of it, or a change, makes the next poll read it);
- an agent finished: its process is gone (looked at every `daemon.watch_interval`); a journal is read again only when its file changed, so a watch pass with nothing new reads no file and calls nothing outside;
- an inbox answer: `engine answer` writes the answer and a wake file instead of running a step when a daemon runs;
- a settings file changed: the settings are read again and every task is woken once, one after the other;
- a webhook delivery (`POST /api/hooks/<provider>`, `webhooks.py`: GitHub or Forgejo): the references the event concerns are woken at once (an event the
  registry does not know is one poll of its repository); a delivery id is handled once. A repository whose webhook is on
  (`webhooks.<provider>`) is polled only every `daemon.webhook_poll_interval`, the poll being the safety pass of the events; at start, and
  when the clock jumped more than twice that interval since the last poll (the machine slept), every repository is polled at once;
- the safety pass (every `daemon.safety_interval`): every task, whatever changed.

A woken task is stepped one step at a time: a step that did something wakes the task again, a wait or a question parks it,
a started agent holds its slot until the process exits. A slot is one of `queue.parallel`: a reference holds one per running
agent (a fork's branches count each) and one more while a step runs, unless its workflow has `takes_slot = false`;
`repositories.<r>.parallel` caps a repository's share, `repositories.<r>.mode` and `.schedule` win over the queue's. Begun references go first, then by `queue.workflow_order`. Tasks already begun go before queued ones; each group goes in `queue.order`, then as listed by the
tracker. `queue.mode`: `always`; `pause` (nothing new starts: a running task finishes the step it is in, i.e. its agent's
result is recorded, and the next step or branch of a fork waits); `schedule` (`always` inside the windows of `queue.schedule`, else `pause`).

An epic in the tracker's queue (a queue entry of kind `epic`: `Tracker.queue`) is its open tasks, in dependency order (`Tracker.blockers`,
ties by number); the epic itself is no task of the queue, and `queue.order` naming it places its tasks. A task waits while a blocker
has no open PR to stack on (`decide`), so the order of an epic is kept by the facts, not by the order of the steps.

Which cards make the queue is `queue.take` (`take.py`): every card in the queue status, or only those `queue.order` names. A
reference that has not begun starts only while the settings as they are pick it; a begun one goes on.

The daemon runs the code of its own checkout: `daemon.runtime_path`, a clone only it updates, else the one the package is in.
`daemon.code_repository` names the repository that code is of (unset = never restarts). The daemon reads the checkout's commit
at start, and at each poll the commit of `daemon.code_ref` (a branch or a tag; unset = that repository's base) on its remote
(`git ls-remote`). When it differs and `daemon.restart_on_update` is on, no new step starts; once the running steps have ended
and no agent or command of a run is alive, the checkout is brought to the ref (a branch is fast-forwarded, a tag is checked out
detached) and the daemon exits with code 75, which the unit (`RestartForceExitStatus=75`) starts again. A daemon that finds
another commit at its start dispatches nothing until then. A ref the remote does not have, or a checkout that cannot be
updated (dirty, diverged, git failed), is the inbox entry `daemon: cannot update` of the journal `<repository>#0`: the daemon
keeps its commit.

A step that fails (is refused, or raises) is tried again after `daemon.poll_interval`, whatever the interval its repository is polled
at, until an interrupt of the workflow's scheme holds the task (the shipped `step fails` leads to the wait `wait for repair`). Only a
round whose scheme says nothing of a failure (an older pin) gets one inbox entry after `daemon.failures` of them in a row
(`<step>: gave up`, options retry and stop) and no more tries.
The tasks that wait for repair (their journals' `repair` entries) for one cause are one problem (`repair:<key>`) that names them, shown
as `repairs.show` says; it closes when none waits (`RepairProblems`). Where a step raised, one finding for the cause is entered in the
repository of `repairs.repository`, when it is served.
A refusal for a merge conflict is no failure and is not counted, except in a round pinned before registry 5.
A step that met a failure of a service (the adapter's error says so with its `reason`: no connection, a timeout, a 5xx, a rate limit, a
refused login) waits and writes no `error`: it is tried again after the rate limit's reset, or after a backoff that doubles from
`daemon.poll_interval` up to an hour. Anything else is a failure of the task and counts towards `daemon.failures`.
"""
from .. import shipped
import errno
import fcntl
import os
import re
import shlex
import subprocess
import signal
import sys
import tarfile
import tempfile
import threading
import time
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, unquote

from ..common import pathinstall, versions
from . import (api, api_json, branches, bridge, chat, events, findings, funnel, inbox, migrations, notify, orphans, queue_tree, refs, run, settings, stands,
               machine_check as machine_check_, model_use, runtimes, stopping, store, take, watch, webhooks)
from ..dispatch.adapters import front
from ..dispatch.application import failures as failed_steps
from ..dispatch.application.ready import with_repairs
from ..intake.domain.budget import busy_text
from .agent import FAILED, FINISHED, RUNNING
from .decisions import Ask, End, Step, Wait
from .journal import Journal, ReadOnly, state_root
from .rounds import begun, last_ended, stopped_round
from .writes import gate, held, ledger, verify
from . import fleet as fleet_
from . import entries as entries_module
from . import holds as holds_
from .fleet import known as fleet_known, roots as fleet_roots
from .fleet.ports import Hold
from .fleet.solo import Solo
from .fleet import relay
from . import problems
from ..dispatch.application import needs as need_cases, problems as problem_cases
from . import works_on
from .works_on import SOURCES, Found
from .ports import Epic, NotifyError, QueueEntry, blocked_reason
from .adapters import github

UNIT = "vataga-engine.service"
CORE_UNIT = "vataga-core.service"
GAVE_UP = "gave up"
RATE_LIMITED = "GitHub rate limit"
IDLE = "the queue stands still"
RULES_WAIT = "rules-wait:"            # the notice of a long wait for the tracker: token `rules-wait:<journal>:<index of the wait>`
RESTART_CODE = 75           # the daemon's exit when its code moved: `RestartForceExitStatus=75` of the unit starts it again
NOT_UPDATED = "daemon: cannot update"
NOT_UPDATED_TOKEN = "update"
RATE_LIMITED_TOKEN = "rate limit"
IDLE_TOKEN = "idle"
LEGACY_EVERY = 5            # seconds between the sweeps of the runs started without isolation
STEPS_AT_MOST = 1000        # one tick never loops longer than this (a step that always leads to another)
STOP_GRACE = 1      # seconds past `daemon.stop_wait` a `serve` has to return before `guard_stop` leaves for it
SWEEPS = ("settings changed", "safety pass")    # the wakes of every task: a task woken by its own event steps before them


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


class AlreadyRunning(Exception):
    """Another daemon holds the lock of this state."""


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


@contextmanager
def serving(state):
    """Hold the daemon's lock; `AlreadyRunning` when another daemon holds it."""
    path = folder(state) / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning(f"engine: a daemon is already running (lock {path})") from None
        orphans.arrived(path.parent)        # nobody is gone any more: the watcher's grace starts anew at the next absence
        yield


def running(state):
    """Whether a daemon holds the lock now."""
    path = folder(state) / "lock"
    if not path.exists():
        return False
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def wake(state, reference, loaded=None, kind="answered"):
    """Signal the daemon that task `reference` (`<repository>#<task>`) has something new: an answer. A task of a repository the core pulls (the
    settings `loaded` say so) is told to the core instead, as the event `kind` (`answered`, or `stop` for the owner's stop): no wake file is written."""
    if loaded is not None and front.tell(state, loaded, kind, reference):
        return
    path = folder(state) / "wake" / quote(reference, safe="")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def wakes(state):
    """The tasks signalled and not yet taken, oldest first."""
    found = sorted((file.stat().st_mtime_ns, file.name) for file in (folder(state) / "wake").glob("*"))
    return [unquote(name) for _, name in found]


def take_wakes(state):
    names = wakes(state)
    for name in names:
        (folder(state) / "wake" / quote(name, safe="")).unlink(missing_ok=True)
    return names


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
        entries = Journal(repository, name, engine.state).read()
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

@dataclass
class Known:
    ref: refs.Ref
    fingerprint: object = None      # the facts as last read by the poll
    ended: bool = False
    read_at: float = 0.0            # when the poll last read its facts
    quiet: bool = False             # they did not differ at that read: the next read waits `daemon.quiet_poll_interval`
    version: str = ""               # the mark of change the source gave it at the last poll (a PR's update time): a new one is read at once, even when quiet
    held: tuple = ()                # what held it back (`facts.blocked`) at the poll's last read
    retry: bool = False             # try again: a failure at `retry_at`, a wait that nothing outside will end at the next poll
    retry_at: float | None = None   # when a failure is tried again (`try_again`): the poll interval, a backoff or the rate limit's reset; None: a wait
    facts: object = None            # the facts of that read (`ports.Facts`): what the lists and reports show; None before the first read
    pr: object = None               # the open PR of the reference's branch at that read (`ports.Pr`), None when it has none
    head: str | None = None         # the last head its journal names: a push since that read, which the checks of a branch without a PR are about
    confirmed_at: float = 0.0       # when a restart took the stored facts for current, the list row being the stored one: counts as a read for the quiet interval
    rested: bool = False            # the queue tree held it waiting at the last poll: no facts were read
    tokens: int = 1                 # the active branches at its last step: with several, it is stepped while an agent of it runs

    @property
    def repository(self):
        return self.ref.repository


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
    def __init__(self, machine_file, *, state=None, connect=run.connect, step=run.step, pool=None, needs_pool=None, clock=time.time,
                 now=datetime.now, log=print, load=lambda *args, **kw: settings.load(*args, shipped=shipped.DIR, others_stop=True, **kw), checkout=None, funnel_run=funnel.execute,
                 notifier=None, stats=None, fleet=None, machine_check=None):
        self.machine_file, self.state, self.connect, self.step = Path(machine_file), state, connect, step
        self.pool = pool or ThreadPoolExecutor(max_workers=32)
        # its own thread: a command that mends may run for minutes, and holds no worker of the steps
        self.needs_pool = needs_pool or ThreadPoolExecutor(max_workers=1)
        self.clock, self.now, self.log, self.load = clock, now, log, load
        self.funnel_run = funnel_run
        self.stats = stats or github.STATS     # the GitHub requests of this process (see adapters/github.py)
        self.loaded = load(None, self.machine_file)
        self.unread_said = set()        # the `(file, key)` of `Settings.unread_limits` already logged
        self.report_old_keys(self.loaded)        # the first load too: the old key is logged once, before the first tick
        self.fleet = fleet or fleet_.connect(self.loaded, state, machine_file)
        self.fleet_waits = {}
        bridge.LOG = log
        self.known, self.woken, self.busy, self.flying = {}, {}, {}, {}          # flying: reference -> how many of its agents run
        self.commands_ended = {}     # reference -> the handles of its unfinished commands that ended, each told once
        self.cache, self.discovered = {}, count()
        self.ran = {}                # reference -> the engine its last step was started with: it records the step if the repository stops meanwhile
        self.connected = {}          # repository -> its last engine: the agents of a repository that stops meanwhile are counted through it
        self.unloaded = {}           # the repositories whose settings did not load at the last try
        self.migrated = set()           # the repositories whose open journals are migrated
        self.unmigrated = {}            # repository -> {reference: why} of the journals not migrated, None when the whole repository is held
        self.leftovers_done = False     # the folders left unscrubbed by a crash are scrubbed once, at the first watch
        self.handles = {}               # reference -> (the journal file's stamp, what `looked_at` took from it): the watch reads a journal again only when it changed
        self.sequence = {}
        self.chatting = {}              # reference -> the future of a chat flush in the pool: it holds a slot until it ends
        self.chat_waiting = {}          # reference -> Ref of a chat outbox with a message that waits for a free slot
        self.epics = {}                 # reference of an epic -> the references of its tasks, in dependency order
        self.hold_notices_closed = set()    # the repositories whose old notices of holds were looked for
        self.paused_until, self.paused_in = None, None    # GitHub's reset time while the poll reads nothing, and the repository whose journal 0 shows the notice
        self.next_poll = 0.0
        self.looks = None               # reference -> the stamp of its journal, while `watch_agents` or `watch_rules_waits` runs
        self.pass_looks = {}            # the stamps of the last watch pass, for `watch_rules_waits` of the same tick
        self.polled_at = {}             # repository -> when it was last polled: a repository with its webhook on waits `daemon.webhook_poll_interval`
        self.last_poll = None           # when the poll last ran: a clock that jumped far past it means the machine slept
        self.hooks, self.hooks_lock = [], threading.Lock()      # the deliveries received and not yet handled: (event, delivery id, payload)
        self.deliveries = webhooks.Deliveries(folder(state) / "deliveries")
        self.event_log = None           # the event log (`serve` hands it over); made when a wake is first written without one
        self.next_safety = self.clock() + self.loaded.value("daemon.safety_interval")
        self.next_legacy = 0.0          # when the runs started without isolation are next swept
        self.next_recheck = 0.0         # when open write operations are next looked at (`writes.recheck_after`)
        self.seen = self.signature()
        self.kick = threading.Event()
        runtime = runtime_path(self.loaded)
        self.checkout = checkout or Checkout(runtime / "vataga" if runtime else None)
        self.started_at = self.checkout.head()      # the commit of the code this daemon runs
        self.moved_to = None                        # the commit of the code's ref to bring the checkout to: no new step starts
        self.failed_for = None                      # the commit the update was refused for: tried again when the ref moves or at a restart
        self.refused = None                         # the reason last reported as `NOT_UPDATED`
        self.at_start = True                        # nothing was dispatched yet: with another commit to move to, nothing is
        self.chats_held = False                     # the queued chat messages of the start wait for the update
        self.chats_queued = False                   # the queued chat messages of the start wait for the first poll
        self.recording = False                      # `record_first` runs: a chat turn is sent only if it was started before (`sending` with a handle)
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
        self.inbox_changed = True       # a journal changed (or the daemon just started): the open questions are looked at again
        self.refused_until = None       # `clock` before which no digest and no notice `filed` is sent: one was refused
        self.polled = False
        self.repairs, self.stepped = RepairProblems(), []     # the causes tasks wait for, and the tasks stepped since they were looked at
        self.repairs_due = False        # a poll read the repositories since: the tasks that wait are looked at again
        self.stored = store.load(state, log)    # `store.Stored`: what the last daemon read, shown until this one reads it again
        self.written = self.stored              # what facts.json holds
        self.listed_tasks = dict(self.stored.tasks)     # reference -> `store.Listed`: every task a queue list or an epic read showed
        self.queue_rows = {}            # repository -> the entries of its last queue read, None when that read failed
        self.trees = dict(self.stored.queues)       # repository -> `store.QueueTree`: the queue as last read, kept across restarts
        self.found = {}                 # repository -> the references its last find gave
        self.selected = {}              # repository -> `take.selection` its last find was made by
        self.by_order = set()           # the references last found because `queue.order` named them
        self.repair_order = {}          # repository -> the tasks of a repair its last read of the queue joined to the order
        self.started = {}               # repository -> when a step of it last started (or when the daemon first saw it): the idle notice counts from there
        self.check_machine_with = machine_check or (lambda *args: machine_check_.causes(*args))     # `(loaded, repository, state, now)` -> the causes
        self.machine_causes = {}        # repository -> the `machine_check.Cause`s of its last check: it takes no task while there are any
        self.token_causes = {}          # repository -> the cause its last poll showed when the tracker refused the token
        self.keeper, self.keeping = need_cases.Keeper(), None     # the needs of the machine, and the pass over them under way
        self.mended = []                # the tasks whose need was met since the last tick: woken by the loop
        self.unmet_needs = []           # the `machine_check.Cause`s that check found
        self.looked = set()             # the repositories where a step has started since the daemon began (`moving`)
        self.pause_looked = False       # whether `pause_reads` has looked at the notices of a pause since the daemon began
        self.idle_open = set()          # the repositories whose journal 0 holds an open `IDLE` notice
        self.epic_snap = dict(self.stored.epics)    # reference of an epic -> `store.EpicEntry` as last shown: kept for `first_read` and `first_seen`, and until the tree holds the epic
        self.epic_where = {}            # reference of an epic -> (repository, the tracker's id of the epic), from the poll's queue read

    # settings

    def signature(self):
        """The modification time of every settings file that counts."""
        return settings_signature(self.machine_file, self.loaded)

    def report_old_keys(self, loaded):
        """Log every old key a load read as the new one, once per load, and once every failure limit a file still sets."""
        for file, old in loaded.renamed:
            self.log(f"engine: {file}: {old} is read as repository_defaults.enabled_workflows; rename it")
        for file, key in loaded.unread_limits():
            if (file, key) not in self.unread_said:
                self.unread_said.add((file, key))
                self.log(f"engine: {file}: {key} is set, but new rounds do not read it: a task whose step keeps failing waits for repair")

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
        for repository, picked_by in list(self.selected.items()):
            if take.selection(self.loaded_of(repository), repository) != picked_by:     # which cards are taken changed: read before the next pick
                self.polled_at.pop(repository, None)
                self.next_poll = self.clock()
        bridge.stop_changed(loaded)     # an adapter program whose `[adapters.<name>]` changed is started again by its next call
        if changed and self.notifier is not None and not self.keep_notifier:
            self.drop_notifier()
        self.inbox_changed = True
        self.log("settings changed: every task is woken")
        self.wake_all(SWEEPS[0])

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

    def looped(self):
        """The served repositories the daemon's loop works: those the core does not pull (`core = "pull"`), whose every phase it skips."""
        return [name for name in self.served() if not settings.pulled(self.loaded, name)]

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

    def engine_of_step(self, reference):
        """The engine a step of `reference` is recorded through."""
        return self.engine(self.known[reference].repository) or self.ran[reference]

    def pulled_rows(self):
        """`{reference: dispatch.application.rows.Row}` of the tasks of the served repositories the core pulls, from the core's store: the API's
        rows of them (the daemon reads nothing of those repositories)."""
        pulled = [name for name in self.served() if settings.pulled(self.loaded, name)]
        try:
            return front.holds(self.state, self.loaded, pulled, self.clock(), settings.machine_name(self.loaded))
        except Exception as error:      # a store that cannot be read must not stop the API
            self.log(f"engine: the core's store is not read: {error}")
            return {}

    def looped_engines(self):
        """`engines` of the repositories of `looped`."""
        found = {repository: self.engine(repository) for repository in self.looped()}
        return {repository: engine for repository, engine in found.items() if engine is not None}

    def value(self, key):
        return self.loaded.value(key)

    def migrate(self):
        """Migrate the open journals of each repository before its tasks are stepped. A task whose journal is not migrated is held
        (`held_unmigrated`) and that journal tried again at the next pass; a failure of no one journal holds the whole repository."""
        for repository, engine in self.looped_engines().items():
            if repository in self.migrated:
                continue
            before = self.unmigrated.get(repository) or {}
            try:
                changed, failed = migrations.run(engine, only=set(before) or None), {}
            except migrations.Unmigrated as error:
                changed, failed = error.changed, {reference: str(why) for reference, why in error.failed.items()}
                for reference, why in failed.items():
                    if before.get(reference) != why:        # logged once while the reason stays
                        self.log(f"engine: {reference}: the journal is not migrated: {why}")
            except Exception as error:
                self.log(f"engine: {repository}: the journals are not migrated: {error}")
                self.unmigrated.setdefault(repository, None)
                continue
            for reference in changed:
                self.log(f"engine: {reference}: journal migrated")
            if failed:
                self.unmigrated[repository] = failed
            else:
                self.unmigrated.pop(repository, None)
                self.migrated.add(repository)

    def held_unmigrated(self, reference):
        """Whether the task waits for the migration of its journal: it is not stepped (and stays woken)."""
        repository = self.known[reference].repository
        if repository not in self.unmigrated:
            return False
        failed = self.unmigrated[repository]
        return failed is None or reference in failed

    def failed_migration(self, reference):
        """Whether the migration of this task's own journal failed: it may be unreadable, so the watch does not read it either."""
        return reference in (self.unmigrated.get(self.known[reference].repository) or ())

    # what is known

    def loaded_of(self, repository):
        """The settings of a repository as its engine has them (its settings repository layer included), else the machine's."""
        engine = self.engine(repository)
        return engine.loaded if engine is not None else self.loaded

    def add(self, ref, why):
        reference = ref.text()
        if reference not in self.known:
            self.known[reference] = Known(ref)
            if (before := self.stored.references.get(reference)) is not None and before.facts is not None:    # a restart: the lists keep what was read before it
                self.known[reference].facts, self.known[reference].pr, self.known[reference].read_at = before.facts, before.pr, before.read_at
                self.known[reference].held = before.facts.blocked
                if (task := before.facts.task) is not None:
                    self.known[reference].version = works_on.row_mark(task)    # the mark `tracker_queue` gives its row: an unchanged row is no news
                    # confirmed at a staggered moment of the last quiet interval, so the restored tasks do not all fall due in one tick
                    self.known[reference].confirmed_at = self.clock() - self.value("daemon.quiet_poll_interval") * (zlib.crc32(reference.encode()) % 1000) / 1000
            self.sequence[reference] = next(self.discovered)
            self.wake(reference, why)
        return self.known[reference]

    def wake(self, reference, why):
        if self.looks:
            self.looks.pop(reference, None)     # a step of the watch pass changed it: the next step looks at the journal again
        if reference in self.known and not self.known[reference].ended:
            if self.woken.get(reference) in SWEEPS and why not in SWEEPS:
                self.woken[reference] = why     # its own event: it no longer waits behind the sweep
            else:
                self.woken.setdefault(reference, why)

    def wake_all(self, why):
        for reference in list(self.known):
            self.wake(reference, why)

    def journal(self, engine, ref):
        root = self.fleet.root_of(ref.text())
        return ReadOnly(engine.repository, ref.name(), root) if root is not None else Journal(engine.repository, ref.name(), engine.state)

    def order(self):
        """The references of the tasks not ended, in the owner's order."""
        live = [r for r in self.known if not self.known[r].ended]
        place = rank(self.owner_order(), sorted(live, key=self.sequence.get))
        return sorted(live, key=place.get)

    def owner_order(self):
        """`queue.order`, joined by the tasks of a repair as the last read of the queue found them, with each epic replaced by its tasks
        (`take.expanded`)."""
        repairs = [reference for found in list(self.repair_order.values()) for reference in found]
        return take.expanded(with_repairs(list(self.value("queue.order")), repairs, self.value("repairs.queue")), self.epics,
                             lambda repository: self.loaded_of(repository) if repository in self.served() else None)

    # the changes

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

    def close_newer(self, engine):
        """The notice of runs a newer release started is over once no task of the repository waits on one."""
        close_newer(engine)

    def waits_on_newer(self, reference):
        """Whether a run of the reference was started by a newer release: it counts as running, yet its task is stepped, to say so."""
        known = self.known[reference]
        engine = self.engine(known.repository)
        return engine is not None and (bool(run.newer_handles(engine, known.ref, self.journal(engine, known.ref).read()))
                                       or bool(chat.newer_turns(engine, known.ref)))

    def steps_ended(self):
        """Whether no step is in flight: the code may be replaced. A run (an agent, a command or a chat turn that outlives its step)
        is not waited for: the next daemon finds it by its handle. A step still in flight is waited for at
        most `daemon.update_wait` seconds from `moved_to`; then it counts as ended and the exit cuts it off."""
        if not self.busy:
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

    def leave(self, code):
        """Exit the process with `code` at once: the bridges stop and the log is flushed, but the steps in flight are not waited for."""
        bridge.stop_all()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)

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
                self.kick.set()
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
            self.log(f"engine: {repository}: the update failed, trying again after the next poll: {error}")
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
                self.harvest_chats()        # a flush that ended is not to keep its reference from a new one
                self.chats_held = False     # those of the start are among them
                self.flush_chats()          # what was queued while the gate was held
        self.kick.set()

    def pause_reads(self):
        """Whether the poll must read nothing: GitHub's `remaining` is under `daemon.rate_reserve` and its reset time is still to come.
        The inbox shows one notice with that time (in the first repository's journal 0) until the reads go on; steps that write are not held."""
        until = self.stats.paused_until(self.value("daemon.rate_reserve"))
        if until == self.paused_until and (until is not None or self.pause_looked):
            return until is not None
        engines = self.looped_engines()
        if until is None or not self.pause_looked:  # first look also closes earlier notices before asking again
            self.pause_looked = True
            closing = list(engines)
        else:
            closing = [self.paused_in] if self.paused_until is not None and self.paused_in in engines else []   # the reset moved: the old notice is closed
        for repository in closing:
            notices = Journal(repository, 0, engines[repository].state)
            if ask := inbox.open_ask_of(notices.read(), RATE_LIMITED_TOKEN, RATE_LIMITED):
                notices.append(inbox.closing_step(ask, "daemon", "resumed"))
        self.paused_until, self.paused_in = until, next(iter(engines), None)
        if until is not None and self.paused_in is not None:
            at = datetime.fromtimestamp(until).astimezone().isoformat(timespec="seconds")
            Journal(self.paused_in, 0, engines[self.paused_in].state).append(
                {"asked": f"{RATE_LIMITED}: reads paused until {at}", "token": RATE_LIMITED_TOKEN, "options": {}, "head": None,
                 "reason": f"GitHub has {self.stats.remaining} requests left (daemon.rate_reserve is {self.value('daemon.rate_reserve')})",
                 "source": "daemon"})
            self.log(f"engine: GitHub rate limit: reads paused until {at}")
        self.inbox_changed = True
        return until is not None

    def poll_interval(self, repository):
        """Seconds between two polls of the repository: `daemon.webhook_poll_interval` while its webhook is on, else `daemon.poll_interval`."""
        loaded = self.loaded_of(repository)
        provider = webhooks.provider_of(loaded, repository)
        on = provider is not None and loaded.repository_value(repository, f"webhooks.{provider}")
        return self.value("daemon.webhook_poll_interval" if on else "daemon.poll_interval")

    def poll(self, now=None, force=()):
        """Read every repository; with `now` (the tick's) only those whose interval has passed or that are in `force`, else all."""
        due, now = now is not None, self.clock() if now is None else now
        self.look_at_code()
        if self.pause_reads():
            return
        for repository, engine in self.looped_engines().items():
            if due and repository not in force and repository in self.polled_at and now < self.polled_at[repository] + self.poll_interval(repository):
                continue
            self.polled_at[repository] = now
            self.check_machine(repository, engine)
            self.token_causes.pop(repository, None)         # a refusal this poll meets (`note_token`) stands until the next one works
            try:
                self.poll_repository(repository, engine)
            except Exception as error:      # a tracker may fail in any way: the others are still read
                self.log(f"engine: {repository}: the poll failed: {error}")
                self.note_token(repository, error)
            self.notice_machine(repository, engine)
        self.save_facts()

    def facts(self):
        """`{reference: store.Entry}` of what is known of each reference: this daemon's reads over the file's. Nothing is read."""
        found = {}
        for reference, known in sorted(list(self.known.items()), key=lambda one: self.sequence.get(one[0], 0)):
            before = self.stored.references.get(reference)
            found[reference] = before if known.facts is None and before is not None else store.Entry(known.facts, known.pr, known.read_at)
        return {**found, **{reference: entry for reference, entry in self.stored.references.items() if reference not in found}}

    def epics_stored(self):
        """`{reference of an epic: store.EpicEntry}`: the snapshots of the epics, derived from the queue trees; an epic the tree does not hold
        (yet) keeps the entry the file had. Nothing is read."""
        for reference, (repository, id) in self.epic_where.items():
            tree = self.trees.get(repository)
            node = tree.nodes.get(queue_tree.key(id)) if tree is not None else None
            if node is not None and node.epic:
                self.epic_snap[reference] = self.epic_entry(tree, node, id, self.epic_snap.get(reference))
        return dict(self.epic_snap)

    def epic_entry(self, tree, node, id, before):
        """The `store.EpicEntry` of the epic `node` of `tree`: its members as the tree holds them (a member the tree lacks is left out),
        `first_read` and each `first_seen` kept from `before`, the time the tree's read."""
        stamp = self.now().isoformat(timespec="seconds")
        seen = before.members if before is not None else {}
        numbers = [n for n in node.members if n in tree.nodes]
        members = {n: store.Member(tree.nodes[n].state, tree.nodes[n].title, seen[n].first_seen if n in seen else stamp) for n in sorted(numbers)}
        return store.EpicEntry(id, node.title, members, tuple(queue_tree.dependency_order(tree, numbers)), tree.read_at,
                               before.first_read if before is not None else stamp)

    def listed(self):
        """`{reference: store.Listed}`: the tasks the lists and the epics showed, kept after they leave. Nothing is read."""
        return dict(self.listed_tasks)

    def note_listed(self, reference, task):
        """Keep what a read of the queue list or of an epic showed of `task`: `first_listed` never changes, `last_listed` moves with each read."""
        stamp = self.now().isoformat(timespec="seconds")
        before = self.listed_tasks.get(reference)
        self.listed_tasks[reference] = store.Listed(task.title, tuple(task.labels), task.created,
                                                    before.first_listed if before is not None else stamp, stamp)

    def save_facts(self):
        """The file `<state>/daemon/facts.json`, after each poll (atomically): a restart or a CLI without a daemon lists from it."""
        found = store.Stored(self.facts(), self.epics_stored(), self.listed(), dict(self.trees))
        if found == self.written:
            return
        try:
            store.save(self.state, found)
            self.written = found
        except OSError as error:
            self.log(f"engine: facts.json was not written: {error}")

    def poll_repository(self, repository, engine):
        news, marked = self.discover(repository, engine) if self.fleet.discovers(repository) else ({}, set())
        with ExitStack() as window:
            for port in (engine.tracker, engine.host):      # a port that lists answers a single read from its lists of this poll (adapters/github.py)
                window.enter_context(getattr(port, "from_lists", nullcontext)())
            self.read_known(repository, engine, news, marked)

    def discover(self, repository, engine):
        """What the sources of the repository find: new references are known and woken, a changed version is noted. `(news, marked)`:
        reference -> whether its version changed, and the references that have a version."""
        picked_by = take.selection(engine.loaded, repository)
        found = find(engine, create=True, queue=self.read_poll_queue(engine, repository))
        self.epics.update(found.groups)
        for reference, (id, _) in found.marks.items():
            self.epic_where[reference] = (repository, id)
        for reference, task in found.tasks.items():
            self.note_listed(reference, task)
        news, marked = {}, set()
        for ref, version in found:
            known = self.known.get(ref.text())
            if known is None:
                known = self.add(ref, "queued")
            elif known.ended and known.version != version:
                known.ended = False         # found again changed: a new round may begin
                self.wake(ref.text(), "found again changed")
            news[ref.text()] = known.version != version
            if version:
                marked.add(ref.text())
            known.version = version
        found_refs = {ref for ref, _ in found}
        self.found[repository] = {ref.text() for ref in found_refs}
        self.selected[repository] = picked_by
        if picked_by[0] == take.ORDER:
            self.by_order |= self.found[repository]
        else:
            self.by_order -= self.found[repository]
        for name, journal_name in Journal.all(self.state):
            if name != repository:
                continue
            try:
                ref = refs.of_name(self.loaded_of(repository), repository, journal_name)
            except ValueError:      # a journal of no workflow of the settings: not the daemon's
                continue
            if ref not in found_refs and ref.text() not in self.known \
                    and refs.idle(self.loaded_of(repository), repository, ref, Journal(repository, journal_name, self.state).read()) is None:
                self.add_begun(engine, ref)         # a journal of a workflow that is not enabled starts nothing: the inbox shows it
        return news, marked

    # the epic snapshot

    def member_settled(self, reference, outcome, tags):
        """A step of a member that closes it (a node tagged `closes`; `tags`: node -> its tags) was journalled ok: it closes in the tree, which
        its epic's snapshot follows."""
        if outcome.result != "ok" or "closes" not in tags(getattr(outcome.decision, "name", None)):
            return
        repository, _, name = reference.partition("#")
        self.close_in_tree(repository, name)

    def close_in_tree(self, repository, name):
        """The engine closed task `name`: its node closes in the tree of `repository`, and the tasks that became free are woken, with no read."""
        tree, engine = self.trees.get(repository), self.engine(repository)
        if tree is None or engine is None or not name.isdigit() or int(name) not in tree.nodes:
            return
        self.trees[repository], freed = queue_tree.closed(tree, int(name))
        for number in freed:
            if (reference := works_on.member_text(engine, number)) is not None:
                self.wake(reference, "unblocked in the queue")

    def waits_in_tree(self, repository, engine, known):
        """Whether the tree of `repository` holds the task of `known` as an open task that is not free: it rests, nothing of it is read."""
        tree, name = self.trees.get(repository), known.ref.name()
        if tree is None or not name.isdigit() or works_on.member_text(engine, int(name)) != known.ref.text():
            return False
        node = tree.nodes.get(int(name))
        return node is not None and node.state == "open" and not node.epic and not node.outside and not queue_tree.free(tree, node.number) \
            and not self.may_stack(engine, tree, node)

    def may_stack(self, engine, tree, node):
        """Whether `node` may start on a PR of one of its open blockers (`stack_on_blockers`): a blocker that has begun can have opened one,
        which the tree does not show (a blocker stays open there until it closes), so the task's facts are read and `stacking` decides."""
        if not engine.loaded.repository_value(engine.repository, "stack_on_blockers"):
            return False
        for number in node.blockers or ():
            blocker = tree.nodes.get(number)
            reference = works_on.member_text(engine, number) if blocker is not None and blocker.state == "open" else None
            known = self.known.get(reference) if reference is not None else None
            if known is not None and self.journal(engine, known.ref).read():
                return True
        return False

    # the queue tree

    def read_queue(self, engine, repository):
        """Read the queue of `repository` into its tree and keep it: one `queue()`, one `epic_members` per epic entry, one `blockers` per
        node due, one `task` per outside blocker. A failed list or members read keeps the tree and logs; a failed `blockers` read keeps the
        node's old blockers. The whole tree is built again when `daemon.queue_refresh` seconds have passed."""
        tracker, now, old = engine.tracker, self.clock(), self.trees.get(repository)
        loaded, unnamed, unresolved = engine.loaded, [], []
        try:
            rows = tracker.queue()
            if take.mode(loaded, repository) == take.ORDER:
                repairs = self.repair_order[repository] = findings.repair_tasks(engine)
                named, unresolved = take.named(loaded, repository, tracker, repairs)
                entries, members = self.queue_entries(engine, named, old)
                unresolved += take.without_tasks(loaded, repository, entries, members, repairs)
                unnamed = take.not_named(loaded, repository, rows, members, repairs)
            else:
                entries, members = self.queue_entries(engine, rows, old)
        except Exception as error:      # a tracker may fail in any way: the tree stays
            self.log(f"engine: {repository}: the queue was not read: {error}")
            self.note_token(repository, error)
            self.queue_rows[repository] = None
            return old
        rebuild = old is None or now >= old.read_at + (self.value("daemon.queue_refresh") or 1800)
        tree = queue_tree.build(entries, members, None if rebuild else old, now if rebuild else old.read_at)
        for number in queue_tree.blockers_due(tree):
            try:
                tree = queue_tree.with_blockers(tree, number, tracker.blockers(number))
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the blockers were not read: {error}")
                if old is not None and number in old.nodes and old.nodes[number].blockers is not None:
                    # the old blockers stay with the old counts, so the next poll sees the row's counts changed and reads again
                    before = old.nodes[number]
                    kept = replace(tree.nodes[number], blockers=before.blockers, open_blockers=before.open_blockers,
                                   blockers_total=before.blockers_total)
                    tree = replace(tree, nodes={**tree.nodes, number: kept})
        for number in queue_tree.outside_due(tree):
            try:
                tree = queue_tree.with_outside(tree, tracker.task(number))
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the blocker was not read: {error}")
        tree = replace(tree, unnamed=tuple(unnamed), unresolved=tuple(unresolved))
        self.trees[repository] = tree
        self.queue_rows[repository] = entries
        return tree

    def read_poll_queue(self, engine, repository):
        """The queue read once for this poll, for the sources: `works_on.QueueRead`, or None when the list or an epic's members could not be read
        (the tree stays and nothing is found from unread data). Read only when a workflow starts from the tracker's queue or from its epics."""
        loaded = engine.loaded
        if not any(loaded.workflow_value(repository, w, "starts_from") in ("tracker queue", "epics")
                   for w in refs.enabled(loaded, repository)):
            return None
        tree = self.read_queue(engine, repository)
        return None if tree is None or self.queue_rows.get(repository) is None else works_on.QueueRead(tree, self.queue_rows[repository])

    def queue_entries(self, engine, entries, old):
        """`(entries, {epic id: its member rows})`: a task row that holds sub-tasks is an epic; a row that does not say is asked once
        and the answer kept on its node until the row's `updated` changes. Raises when a members read fails."""
        tracker, found, members = engine.tracker, [], {}
        for entry in entries:
            if entry.kind == "task":
                task, node = entry.task, (old.nodes.get(entry.task.number) if old is not None else None)
                if task.subtasks is None:
                    if node is not None and node.updated == task.updated:
                        is_epic = node.epic
                    else:
                        is_epic = bool(tracker.epic_tasks(str(task.number)))
                else:
                    is_epic = task.subtasks > 0
                if is_epic:
                    entry = QueueEntry("epic", epic=Epic(str(task.number), task.title, task.state, task.status, task.url, task.body, task.updated, task.labels))
            if entry.kind == "epic":
                rows = tracker.epic_members(entry.epic.id)
                members[entry.epic.id] = rows
                for task in rows:
                    if (reference := works_on.member_text(engine, task.number)) is not None:
                        self.note_listed(reference, task)
            found.append(entry)
        return found, members

    def read_known(self, repository, engine, news, marked):
        for reference, known in list(self.known.items()):
            if known.repository != repository or known.ended or reference in self.busy or reference in self.flying:
                continue
            unchanged = not news.get(reference) and self.clock() - max(known.read_at, known.confirmed_at) < self.value("daemon.quiet_poll_interval")
            # a listed entry that did not change is not read further (while it waits for no checks and no blocker, which the list does not show)
            listed = reference in marked and known.facts is not None and known.facts.checks != "pending" and not known.held
            waits = self.waits_in_tree(repository, engine, known)
            if failed_steps.unread(self.journal(engine, known.ref).read()):
                # its step reads the facts, when it is due: the poll does not count a second read beside it. A wait with no due time
                # (a busy lock) is woken by nothing else
                if not known.retry or known.retry_at is None and not gave_up(self.journal(engine, known.ref).read()):
                    self.wake(reference, "facts not read")
                continue
            resting = unchanged and (known.quiet or listed) or waits
            if known.rested and not waits:
                self.wake(reference, "unblocked in the queue")      # freed by a close the engine did not make: the first read of its facts shows nothing changed
            known.rested = waits
            try:
                moved = not resting and self.changed(engine, known)
            except (gate.WriteHeld, gate.WriteRefused):
                raise
            except Exception as error:
                if not run.counts_unread(error):
                    raise
                self.read_failed(reference, known, error)
                continue
            if moved:
                self.wake(reference, "changed on the host")
            elif known.retry and known.retry_at is not None:
                continue            # a failure: `try_again` wakes it at its own time
            elif known.retry and not gave_up(self.journal(engine, known.ref).read()):
                self.wake(reference, "tried again")
            known.retry = False

    def read_failed(self, reference, known, error):
        """The poll could not read the facts of the task: its step is tried again later, so they are not read again at once."""
        self.log(f"engine: {reference}: the facts cannot be read: {error!r}")
        known.read_at = self.clock()
        if self.woken.get(reference) != "inbox answer":      # the owner's answer is stepped at once
            self.woken.pop(reference, None)
        self.retry_later(known)

    def try_again(self, now):
        """Wake the tasks whose failed step is due (`retry_at`), whenever their repository is polled: with its webhook on that is rare. Not
        while the reads are paused: a step reads."""
        if self.paused_until is not None:
            return
        for reference, known in self.known.items():
            if not known.retry or known.retry_at is None or now < known.retry_at or known.ended or reference in self.busy or reference in self.flying:
                continue
            engine = self.engine(known.repository)
            if engine is None or known.repository not in self.looped():
                continue
            known.retry = False
            if not gave_up(self.journal(engine, known.ref).read()):
                self.wake(reference, "tried again")

    # webhooks

    def receive(self, event, delivery, payload, provider="github"):
        """A delivery of the code host `provider`, from the API's thread: kept for the next pass. False when its id was seen (a redelivery)."""
        if not self.deliveries.fresh(delivery):
            return False
        if self.write_hook(event, delivery, payload, provider):
            return True
        with self.hooks_lock:
            self.hooks.append((event, delivery, payload, provider))
        self.kick.set()
        return True

    def write_hook(self, event, delivery, payload, provider):
        """A delivery of a pulled repository is an event of the core, written at once and read by no one here (`front.hook`): True when the repository
        is one the core pulls."""
        name = webhooks.repository_of(payload)
        repository = self.repository_named(name, provider, self.served()) if name else None
        if repository is None or not front.is_pulled(self.loaded_of(repository), repository):
            return False
        try:
            front.hook(self.state, self.loaded, repository, webhooks.concerns(event, payload, provider), event, delivery)
        except Exception as error:      # the delivery is answered all the same: the core's safety pass reads what it missed
            self.log(f"engine: the webhook {event} {delivery} of {repository} was not written: {error!r}")
        return True

    def repository_named(self, full_name, provider="github", among=None):
        """The repository of `among` (default: those the loop works) whose host is `provider` and whose repository there is `owner/name`, else None."""
        for repository in self.looped() if among is None else among:
            try:
                loaded = self.loaded_of(repository)
                if webhooks.provider_of(loaded, repository) == provider \
                        and webhooks.PROVIDERS[provider].slug_of(loaded, repository).lower() == full_name.lower():
                    return repository
            except Exception:       # a repository that is not on that host is not this one
                continue
        return None

    def read_hooks(self):
        with self.hooks_lock:
            batch, self.hooks = self.hooks, []
        read = set()
        for event, delivery, payload, provider in batch:
            try:
                self.handle_hook(event, delivery, payload, provider, read)
            except Exception as error:      # one delivery must not stop the others
                self.log(f"engine: the webhook {event} {delivery}: {error!r}")

    def handle_hook(self, event, delivery, payload, provider="github", read=None):
        """`read`: what was read for an earlier delivery of this batch, `(repository, "sources" | "poll")`. The whole batch came before that read,
        so it saw what this delivery is about: a burst (five new issues are thirty deliveries) costs one read of the list, not one each."""
        read = set() if read is None else read
        name = webhooks.repository_of(payload)
        repository = self.repository_named(name, provider) if name else None
        if repository is None:
            self.log(f"engine: the webhook {event} {delivery} is for {name!r}, which this daemon does not serve")
            return
        engine, found, loaded = self.engine(repository), webhooks.concerns(event, payload, provider), self.loaded_of(repository)
        reading = engine is not None and not self.pause_reads()
        if found.poll:
            self.record_wake(repository, None, event, delivery, "polled")
            if reading and (repository, "poll") not in read:
                self.poll_repository(repository, engine)
                read |= {(repository, "poll"), (repository, "sources")}
            return
        news = {}
        if found.discover and reading and (event not in webhooks.NODE_EVENTS or not self.read_nodes(repository, engine, found)) \
                and (repository, "sources") not in read and self.fleet.discovers(repository):
            try:
                news = self.discover(repository, engine)[0]
                read.add((repository, "sources"))
            except Exception as error:      # the sources failing must not drop the wake of the references the delivery names
                self.log(f"engine: {repository}: the webhook {event} {delivery}: the sources were not read: {error}")
        for reference, known in list(self.known.items()):
            if known.repository != repository or known.ended:
                continue
            works_on = loaded.workflow_value(repository, known.ref.workflow, "works_on")
            if news.get(reference) or webhooks.matches(found, works_on, known):
                known.quiet, known.read_at = False, 0.0         # its entry is not taken as resting at the next poll; the woken step reads fresh facts itself
                self.wake(reference, f"webhook {event}")
                self.record_wake(repository, reference, event, delivery, "woken")

    def read_nodes(self, repository, engine, found):
        """Read the tree nodes a delivery names, one read each: an epic's members, a task's row (and its blockers when its counts changed),
        a task's blockers. The tasks freed by a close are woken. A failed read keeps the node and logs. True when every named node
        is in the tree, False when a task has none: the list is read (the sources), which finds it."""
        tree, tracker = self.trees.get(repository), engine.tracker
        if tree is None:
            return False
        complete, fresh = True, set()
        for number in found.epics:
            node = tree.nodes.get(number)
            entries = self.queue_rows.get(repository)
            entry = next((e for e in entries or () if e.kind == "epic" and queue_tree.key(e.epic.id) == number), None)
            if node is None or not node.epic or entry is None:
                complete = False
                continue
            try:
                rows = tracker.epic_members(entry.epic.id)
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the members were not read: {error}")
                continue
            fresh.update(row.number for row in rows)       # their rows came with the members
            built = queue_tree.build([entry], {entry.epic.id: rows}, tree, tree.read_at)      # only this epic: the other nodes are as the hooks left them
            mine = {number, *(row.number for row in rows)}
            tree = self.with_reads(repository, engine, replace(tree, nodes={**tree.nodes, **{n: v for n, v in built.nodes.items() if n in mine}}))
        for number in found.dependencies:
            if number not in tree.nodes:
                complete = False
                continue
            tree = self.with_reads(repository, engine, tree, [number])
        for number in found.tasks:
            if number in fresh:
                continue
            if number not in tree.nodes:
                complete = False
                continue
            try:
                task = tracker.task(number)
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the task was not read: {error}")
                continue
            tree = self.with_reads(repository, engine, self.with_row(engine, tree, task))
        self.trees[repository] = tree
        return complete

    def with_row(self, engine, tree, task):
        """`tree` with the node of `task` as its row says; a task that closed closes in the tree and its freed dependents wake. The
        blockers stay while the row's counts are as they were."""
        node = tree.nodes[task.number]
        if node.epic:
            return tree
        if task.state == "closed" and node.state == "open":
            tree, freed = queue_tree.closed(tree, task.number)
            for number in freed:
                if (reference := works_on.member_text(engine, number)) is not None:
                    self.wake(reference, "unblocked in the queue")
            return tree
        keeps = task.blockers_total is not None and node.blockers_total == task.blockers_total and node.open_blockers == task.open_blockers
        node = replace(node, title=task.title, state=task.state, labels=tuple(task.labels), updated=task.updated,
                       open_blockers=task.open_blockers, blockers_total=task.blockers_total, blockers=node.blockers if keeps else None)
        return replace(tree, nodes={**tree.nodes, task.number: node})

    def with_reads(self, repository, engine, tree, forced=()):
        """`tree` with the blockers of the nodes due (and of `forced`) read, and the blockers outside it read once."""
        tracker = engine.tracker
        for number in [*queue_tree.blockers_due(tree), *(n for n in forced if n not in queue_tree.blockers_due(tree))]:
            try:
                blockers = tracker.blockers(number)
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the blockers were not read: {error}")
                continue
            tree = queue_tree.with_blockers(tree, number, blockers)
            if number in forced:
                tree = replace(tree, nodes={**tree.nodes, number: replace(tree.nodes[number], open_blockers=len(blockers))})
        for number in queue_tree.outside_due(tree):
            try:
                tree = queue_tree.with_outside(tree, tracker.task(number))
            except Exception as error:
                self.log(f"engine: {repository}#{number}: the blocker was not read: {error}")
        return tree

    def record_wake(self, repository, reference, event, delivery, what):
        if self.event_log is None:
            self.event_log = events.Log(self.state, self.value("api.events_keep"))
        self.event_log.append("webhook", {"repository": repository, "ref": reference, "event": event, "delivery": delivery, "what": what})

    def add_begun(self, engine, ref):
        """A task with a journal the daemon has not met (it started): closed and cleaned up ones are left alone."""
        if not self.fleet.here(ref.text()) or not run.runs_something(engine, ref):
            return
        entries = self.journal(engine, ref).read()
        flow = run.workflow_of(engine, ref)
        kind = journal_class(entries, flow.on_end(), flow.tags)
        found = self.add(ref, "journal")
        found.head = head_in(entries)
        if kind == "ended" or kind == "cleaned" and run.read(engine, ref, entries).closed:
            found.ended = True
            self.woken.pop(ref.text(), None)
            problems.leave(engine.state, ref.text(), self.moment())

    def changed(self, engine, known):
        """Whether the facts of the task differ from the last poll's; the first read changes nothing."""
        entries = self.journal(engine, known.ref).read()
        facts = run.read_counted(engine, known.ref, self.journal(engine, known.ref), entries)
        fingerprint = (run.works_on_of(engine, known.ref).fingerprint(facts), run.workflow_of(engine, known.ref).wakes(facts))
        before, known.fingerprint = known.fingerprint, fingerprint
        known.read_at = self.clock()
        known.facts, known.pr = facts, self.pr_of(engine, known, facts)
        known.held = facts.blocked
        known.quiet = before == fingerprint or before is None
        return before is not None and before != fingerprint

    def pr_of(self, engine, known, facts):
        """The PR of the reference's branch, read with its facts; the last one stays when the host cannot be asked now."""
        try:
            return run.pr_of(engine, known.ref, run.works_on_of(engine, known.ref).branch(engine, facts))
        except Exception as error:
            self.log(f"engine: {known.ref.text()}: no PR read: {error}")
            return known.pr

    def read_wakes(self):
        for reference in take_wakes(self.state):
            try:
                ref = refs.parse(self.loaded_of(reference.rpartition("#")[0]), reference)
            except ValueError as error:
                self.log(f"engine: a wake for {reference!r} is dropped: {error}")
                continue
            if ref.repository in self.looped():
                self.add(ref, "answered")
                self.known[reference].ended = False
                self.woken[reference] = "inbox answer"

    def read_adapter_events(self):
        """The `changed` events the adapter programs sent (C4): each reference they name is woken as an inbox answer wakes it, with the reason
        `adapter <name>`; a repository is returned (it is polled at this tick). What names a repository the process does not serve is dropped."""
        polled = set()
        for process, params in bridge.take_changes():
            repository = params.get("repository")
            if isinstance(repository, str):
                if repository == process.repository and repository in self.looped():
                    polled.add(repository)
                else:
                    self.log(f"engine: adapter {process.name}: the poll of {repository!r} is dropped: the process does not serve it")
            for reference in params.get("refs") or ():
                try:
                    ref = refs.parse(self.loaded_of(str(reference).rpartition("#")[0]), reference)
                except ValueError as error:
                    self.log(f"engine: adapter {process.name}: the reference {reference!r} is dropped: {error}")
                    continue
                if ref.repository != process.repository or ref.repository not in self.looped():
                    self.log(f"engine: adapter {process.name}: the reference {reference!r} is dropped: the process does not serve {ref.repository}")
                    continue
                self.add(ref, "answered")
                self.known[reference].ended = False
                self.woken[reference] = f"adapter {process.name}"
        return polled

    def looked_at(self, engine, reference, ref):
        """`(the handles of the reference's unfinished steps, its open `stopping` entry or None)`; its journal is read only when the file changed since the last look."""
        if self.looks is not None and reference in self.looks:
            stamp = self.looks[reference]       # the pass looked at this journal already
        else:
            try:
                stat = self.journal(engine, ref).path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError:
                stamp = None
            if self.looks is not None:
                self.looks[reference] = stamp
        if reference not in self.handles or self.handles[reference][0] != stamp:
            entries = self.journal(engine, ref).read() if stamp else []
            self.handles[reference] = (stamp, handles_of(entries), run.stopping_of(entries), bool(run.open_releases(entries)), run.tracker_waits(entries))
        return self.handles[reference][1:3]

    def handles_in(self, engine, reference, ref):
        """The handles of the reference's unfinished steps."""
        return self.looked_at(engine, reference, ref)[0]

    def tracker_waits_in(self, engine, reference, ref):
        """The reference's waits for the tracker in force (`run.tracker_waits`)."""
        self.looked_at(engine, reference, ref)
        return self.handles[reference][4]

    def watch_agents(self):
        """A task with fewer running agents than before is woken: an agent's exit. So is one whose command (a check) ended: once per run,
        whether or not this daemon saw it running. A Stop of the owner is carried on first."""
        self.looks = {}         # one stat of each journal for the steps below
        try:
            self.finish_stops()
            self.release_rounds()
            self.scrub_leftovers()
            self.watch_commands()
        finally:
            self.pass_looks, self.looks = self.looks, None

    def watch_commands(self):
        now = {}
        for reference, known in self.known.items():
            if not self.fleet.here(reference) or self.failed_migration(reference):
                continue
            engine = self.engine(known.repository)
            if known.ended or reference in self.busy:
                continue
            if engine is None:      # the repository stopped: its agents hold their slots until they end, nothing else is done
                if reference in self.flying and (last := self.engine_of_runs(known.repository)) is not None:
                    if count := agents_running(last, self.handles_in(last, reference, known.ref)):
                        now[reference] = count
                continue
            handles = self.handles_in(engine, reference, known.ref)
            known.tokens = max(known.tokens, len(handles))      # a restarted daemon has stepped nothing: each unfinished start is a branch
            if count := agents_running(engine, handles):
                now[reference] = count
            ended = {handle for handle in handles if run.command_runner(engine).poll(handle) == FINISHED}
            if ended - self.commands_ended.get(reference, set()):
                self.wake(reference, "command finished")
            self.commands_ended[reference] = ended
        for reference in sorted(r for r, before in self.flying.items()
                                if self.fleet.here(r) and r not in self.busy and now.get(r, 0) < before):
            self.wake(reference, "agent finished")
        self.flying = now | {r: count for r, count in self.flying.items() if r in self.busy}

    def scrub_leftovers(self):
        """Once, after the references are known: the agent folders with a `hidden.json` and no `scrubbed` whose step no journal still waits on
        (a daemon that died between the run's end and its scrub) are scrubbed; their values cannot be verified, so the files are deleted."""
        if self.leftovers_done or not self.known or any(self.unmigrated.values()):      # an unread journal may wait on a folder
            return
        self.leftovers_done = True
        engines = {id(e.agent): e for reference, known in self.known.items()
                   if self.fleet.here(reference) and (e := self.engine(known.repository)) is not None}
        keep = {h for reference, known in self.known.items()
                if self.fleet.here(reference) and (e := self.engine(known.repository)) is not None
                for h in self.handles_in(e, reference, known.ref)}
        pulled = {name for name in self.served() if settings.pulled(self.loaded, name)}
        for name, journal_name in Journal.all(self.state):      # a pulled repository's runs wait for the core to record them
            if name in pulled or name in self.unloaded:      # nor is a stopped one's run recorded yet
                keep |= set(handles_of(Journal(name, journal_name, self.state).read()))
        for engine in engines.values():
            pending = getattr(engine.agent, "pending_scrubs", None)
            for handle in pending() if pending else ():
                if handle not in keep and engine.agent.poll(handle) != RUNNING and not engine.agent.scrub(handle, None):
                    self.log(f"engine: the folder of agent {handle} is not scrubbed yet")

    def finish_stops(self):
        """Every round with a `stopping` entry and no stop after it: its processes are signalled (SIGKILL after `daemon.stop_grace` from the
        entry's time); when every one is gone, the one stop entry is written, and the round ends (`stopping.finish_stops`)."""
        for engine, found in self.rounds_of(lambda halting, releasing: halting is not None):
            for reference in stopping.finish_stops(engine, found, self.log, self.clock):
                self.wake(reference, "stopped by the owner")

    def release_rounds(self):
        """Every round with an open `releasing` entry (the owner paused the provider of its run): each run is signalled as a Stop does (SIGKILL
        after `daemon.stop_grace` from the entry's time); once it is gone and its folder scrubbed, `released` is written and the round goes on."""
        for engine, found in self.rounds_of(lambda halting, releasing: halting is None and releasing):
            for reference in stopping.release_rounds(engine, found, self.log, self.clock):
                self.wake(reference, "released")

    def rounds_of(self, wanted):
        """`(engine, [Ref])` of the tasks this machine serves that are not being stepped and whose journal, as last looked at, `wanted(its open stopping
        entry, whether it has an open releasing entry)` has."""
        found = {}
        for reference, known in list(self.known.items()):
            if not self.fleet.here(reference) or self.failed_migration(reference):
                continue
            engine = self.engine(known.repository)
            if engine is None or reference in self.busy:
                continue
            _, halting = self.looked_at(engine, reference, known.ref)
            if wanted(halting, self.handles[reference][3]):
                found.setdefault(known.repository, (engine, []))[1].append(known.ref)
        return list(found.values())

    def reconcile_stands(self):
        """Take down the stands no round needs any more (`stands.reconcile`); whoever waits for one that was freed is woken."""
        if not (stands.folder(self.loaded) / stands.FILE).exists():
            return

        def journal_of(repository, reference):
            journal = Journal(repository, reference.rpartition("#")[2], self.fleet.root_of(reference) or self.state)
            return journal.read() if journal.path.exists() else None

        def repository_of(repository):          # not `loaded_of`: it falls back to the settings without the repository layer
            engine = self.engine(repository)
            return None if engine is None else (engine.loaded, run.command_runner(engine))
        try:
            # every engine runs commands in the same folder; with none connected, the runner of the settings does
            engine = next(iter(self.engines().values()), SimpleNamespace(command=None, loaded=self.loaded, repository=None))
            for reference in stands.reconcile(self.loaded, journal_of, run.command_runner(engine), self.clock(), log=self.log,
                                              repository_of=repository_of,
                                              notices_of=lambda repository: Journal(repository, 0, self.state),
                                              opened=lambda: setattr(self, "inbox_changed", True)):
                wake(self.state, reference, self.loaded)
        except Exception as error:      # a claims file that cannot be read must not stop the daemon
            self.log(f"engine: the stands were not reconciled: {error}")

    # the steps

    def repository_queue(self, repository, key):
        """`repositories.<repository>.<key>` (`mode`, `schedule`, `parallel`), else `queue.<key>`."""
        return self.loaded_of(repository).value(f"repositories.{repository}.{key}", self.value(f"queue.{key}"))

    def note_token(self, repository, error):
        """A failed read of the tracker that says its token is refused is a cause (`machine_check.token_cause`): the repository takes nothing."""
        if (cause := machine_check_.token_cause(error)) is not None:
            self.token_causes[repository] = cause

    def check_machine(self, repository, engine):
        """What stops the repository from taking a task, as the machine is now (`machine_check.causes`); a check that fails itself stops nothing."""
        try:
            self.machine_causes[repository] = list(self.check_machine_with(engine.loaded, repository, engine.state if engine.state is not None else self.state,
                                                                           self.now().astimezone(timezone.utc)))     # the readings have a zone
        except Exception as error:
            self.machine_causes[repository] = []
            self.log(f"engine: {repository}: the machine was not checked: {error}")

    def needs_due(self):
        """The needs of the machine to check now. What `machine_check.causes` tells already has a problem of its own only once a
        step reported it."""
        store = problems.File(self.state)
        reported = {problem.name for problem in problem_cases.open_problems(store) if problem.kind == need_cases.KIND}
        needs = [need for need in machine_check_.needs(self.loaded)
                 if not need_cases.told_without_a_need(need) or need.name in reported]
        return self.keeper.due(needs, store, self.need_in_use, self.clock())

    def need_in_use(self, need):
        """Whether a step or a run of a task that may need it is under way, here or under a lease of this machine's core."""
        return need_cases.in_use(need, self.runs_under_way(), machine_check_.applies)

    def runs_under_way(self):
        """What is known of each run under way. The steps and the agents first: they are at hand, the journals are read."""
        for reference in {*dict(self.busy), *dict(self.flying)}:
            yield self.run_of(reference)
        here = settings.machine_name(self.loaded)
        for reference, row in self.pulled_rows().items():
            if row.lease is not None and row.lease.executor.machine == here:
                yield {"repository": reference.rpartition("#")[0]}
        yield from map(self.run_of, self.started_processes())

    def run_of(self, reference):
        known = self.known.get(reference)
        return {"repository": reference.rpartition("#")[0]} if known is None else {"repository": known.repository, "workflow": known.ref.workflow}

    def started_processes(self):
        """The references with a started process that still runs, an agent's or a command's (checks, setup, a command node), by the journals:
        a command holds no step and no slot, and after a restart its task is not known yet."""
        looped = set(self.looped())     # the pulled ones are told by their leases
        for repository, name in Journal.all(self.state):
            if repository not in looped or (engine := self.engine_of_runs(repository)) is None:
                continue
            try:
                going = run.a_run_goes_on(engine, Journal(repository, name, self.state).read())
            except Exception as error:      # an unreadable journal must not keep a need from being mended for good
                self.log(f"engine: {repository}#{name}: its runs are not looked at: {error}")
                continue
            if going:
                yield f"{repository}#{name}"

    def keep_needs(self):
        """Start a pass over the needs that are due (`vataga.dispatch.application.needs`), when none runs: a command may run for
        minutes, so the loop goes on."""
        if self.keeping is not None and not self.keeping.done():
            return
        try:
            due = self.needs_due()
        except Exception as error:
            self.log(f"engine: what the machine needs was not checked: {error}")
            return
        if due:
            try:
                self.keeper.before(due, SimpleNamespace(hold=lambda names: machine_check_.hold(self.state, names)))
            except OSError as error:
                self.log(f"engine: what the machine needs is not held: {error}")
            self.keeping = self.needs_pool.submit(self.check_needs, due)
            self.keeping.add_done_callback(lambda _: self.kick.set())

    def check_needs(self, due):
        """Check `due`, mend what is unmet and keep the problems; a pass that fails itself is logged."""
        daemon = self

        class Here:
            def unmet(self, names):
                repositories = {repository: engine.loaded for repository, engine in daemon.engines().items()}       # a pulled one too
                found = machine_check_.unmet(daemon.loaded, repositories, daemon.state, names)
                return {cause.key.partition(":")[2]: cause.text for cause in found}

            def fix(self, need):
                daemon.log(f"engine: mending the need {need.name}: {need.fix}")
                return machine_check_.mend(need)

            in_use = staticmethod(daemon.need_in_use)

            def tried(self, name):
                return machine_check_.tried(daemon.state, name)

            def record(self, name, at, commit, output):
                machine_check_.record(daemon.state, name, at, commit, output)

            def hold(self, names):
                machine_check_.hold(daemon.state, names)

        before = set(self.keeper.unmet)
        try:
            known = {need.name for need in machine_check_.needs(self.loaded)}
            self.mended += self.keeper.keep(due, known, Here(), problems.File(self.state), self.moment(), self.started_at or "")
        except Exception as error:
            self.log(f"engine: what the machine needs was not checked: {error}")
            try:
                machine_check_.hold(self.state, ())
            except OSError as failed:
                self.log(f"engine: what the machine needs stays held: {failed}")
            return
        self.unmet_needs = [machine_check_.Cause(need_cases.key(name), why) for name, why in self.keeper.unmet.items()]
        for name, why in self.keeper.unmet.items():
            if name not in before:
                self.log(f"engine: the need {name} is not met: {why}")
        self.inbox_changed = self.inbox_changed or before != set(self.keeper.unmet)

    def disk_full(self, reference, node, token, error):
        """A step met a full disk (`ENOSPC`): it waits for the need of the disk, and nothing is counted."""
        engine, known = self.engine_of_step(reference), self.known[reference]
        try:
            wait_for_disk(self.loaded, engine.state, self.journal(engine, known.ref), reference, node, token, error, self.moment(), "daemon")
        except OSError as failed:
            self.log(f"{reference}: the wait for the disk was not kept: {failed}")
        self.retry_later(known)

    def notice_machine(self, repository, engine):
        """One inbox notice per cause in the repository's journal 0 (token `machine:<key>`), opened once while the cause lasts and closed when it is gone."""
        wanted = {f"machine:{cause.key}": cause for cause in [*self.machine_causes.get(repository, ()), *filter(None, [self.token_causes.get(repository)])]}
        try:
            notices = Journal(repository, 0, engine.state if engine.state is not None else self.state)
            entries = notices.read()
            for token, cause in wanted.items():
                if inbox.open_ask_of(entries, token) is None:
                    notices.append({"asked": f"the machine is not ready: {cause.text}", "options": {}, "head": None, "reason": f"{repository} takes no task until it is", "token": token,
                                    "source": "daemon"})
                    self.log(f"engine: {repository}: the machine is not ready: {cause.text}")
                    self.inbox_changed = True
            for ask in inbox.open_asks(entries):
                token = entries_module.token_of(ask)
                if token.startswith("machine:") and token not in wanted:
                    notices.append({"step": "daemon", "result": "cleared", "token": token, "source": "daemon"})
                    self.inbox_changed = True
        except OSError as error:
            self.log(f"engine: {repository}: the notices of the machine were not kept: {error}")

    def may_start(self, repository):
        if self.machine_causes.get(repository) or repository in self.token_causes:
            return False
        mode = self.repository_queue(repository, "mode")
        return mode == "always" or (mode == "schedule" and in_window(self.now(), self.repository_queue(repository, "schedule")))

    def takes_slot(self, reference):
        """Whether a step of the reference holds one of `queue.parallel`'s slots (its workflow's `takes_slot`)."""
        ref = self.known[reference].ref
        engine = self.engine_of_runs(ref.repository)
        loaded = engine.loaded if engine is not None else self.loaded
        return loaded.workflow_value(ref.repository, ref.workflow, "takes_slot", True)

    def held_slots(self, repository=None):
        """The slots taken (`repository`: only by its references): one per running agent, one a step holds from its dispatch
        until it is harvested, for the agent it may launch, and one per chat flush in the pool that has not ended (its turn is a run)."""
        busy, flying = dict(self.busy), dict(self.flying)      # copies: the API and the fleet read from their own threads
        chats = sum(1 for r, future in dict(self.chatting).items()
                    if not future.done() and (repository is None or r.rpartition("#")[0] == repository))
        return chats + sum(flying.get(r, 0) + (r in busy) for r in busy.keys() | flying.keys()
                           if (repository is None or self.known[r].repository == repository) and self.takes_slot(r))

    def free_slots(self):
        """`queue.parallel` less the slots taken."""
        return self.value("queue.parallel") - self.held_slots()

    def slots_in_use(self, repository):
        return self.held_slots(repository)

    def free_for(self, repository):
        """The slots a step of the repository may take now: what is free, within the repository's cap."""
        return min(self.free_slots(), self.repository_queue(repository, "parallel") - self.slots_in_use(repository))

    def repository_rows(self):
        """Each served repository's mode, schedule, cap and slots in use, as the queue shows them."""
        return [{"name": name, **{key: self.repository_queue(name, key) for key in ("mode", "schedule", "parallel")},
                 "in_use": self.slots_in_use(name)} for name in self.served()]

    def sort_key(self, reference, entries, place):
        """The class of the task first (`work_class`), then references woken by their own event before those only a sweep (`SWEEPS`) woke,
        then those the owner named in `queue.order`, then by `queue.workflow_order`, each as discovered. A sweep or a restart wakes every
        task, which with a small `parallel` would otherwise step every task waiting for the owner before a task whose agent has just
        finished."""
        order = self.value("queue.workflow_order")
        workflow = self.known[reference].ref.workflow
        named = reference in self.owner_order()
        swept = self.woken.get(reference) in SWEEPS
        return (self.work_class(reference, entries), swept, not named, 0 if named else order.index(workflow) if workflow in order else len(order),
                place[reference])

    def work_class(self, reference, entries):
        """The class of a task in a pass: 0, a begun task with work: a run finished, or a started step has its result to record (or the step to
        run again); 1, another begun task; 2, a begun task that waits for the owner (an open question); 3, a task not begun."""
        if not entries:
            return 3
        engine = self.engine(self.known[reference].repository)
        if engine is not None and to_finish(engine, entries):
            return 0
        return 2 if inbox.open_ask(entries) is not None else 1

    def passed_over(self, known):
        """Whether a reference that has not begun is a card `queue.take` does not pick now: the next pick follows the settings as they are,
        so a card picked by other settings (or not read since they changed) does not start."""
        repository, reference = known.repository, known.ref.text()
        if not self.fleet.discovers(repository):
            return False  # The hub already selected the task; placement still checks its lease.
        loaded = self.loaded_of(repository)
        if not take.from_queue(loaded, repository, known.ref.workflow):
            return False
        now, picked_by = take.selection(loaded, repository), self.selected.get(repository)
        if picked_by is not None and now != picked_by:
            return True
        return reference not in self.found.get(repository, ()) and (now[0] == take.ORDER or reference in self.by_order)

    def dispatch(self, hold=False):
        """Start the steps the queue lets start now; how many were started. With `hold` a step records results and starts nothing (the
        steps of `record_first`): it is no dispatch of this commit, and it sends no chat."""
        if hold:
            pass
        elif self.moved_to is None:
            self.at_start = False
            if self.chats_held:
                self.chats_held = False
                self.flush_chats()
        elif self.at_start:
            return 0                        # the code is not on its ref: no step starts on this commit
        newer = set()
        for reference in [r for r in self.woken if r in self.flying and self.known[r].tokens <= 1]:
            if self.waits_on_newer(reference):
                newer.add(reference)        # stepped once for the notice; the slot its run holds is all it needs
            else:
                del self.woken[reference]   # its agent runs: the step would only wait
        for reference in [r for r in self.fleet_waits if r not in self.woken]:
            del self.fleet_waits[reference]     # no longer waiting: a later identical hold is logged again
        entries, free = {}, {}              # free: repository -> its free slots, counted once (no step starts in this loop)
        for reference in self.woken:
            if self.held_unmigrated(reference):
                continue                    # stays woken: its journal is neither read nor stepped
            known = self.known[reference]
            if known.repository not in free:
                free[known.repository] = self.free_for(known.repository)
            if isinstance(self.fleet, Solo) and reference not in newer and self.takes_slot(reference) and free[known.repository] <= 0:
                continue                    # Solo only places Here: no slot, no start, and no journal read each pass
            engine = self.engine(known.repository)
            if engine is not None:
                entries[reference] = self.journal(engine, known.ref).read()
        place = rank(self.owner_order(), sorted(self.known, key=self.sequence.get))
        providers = problems.provider_keys(self.loaded)      # a held provider is called by nobody: no step has to go alone
        down = [problem for problem in problems.open_problems(self.state) if problem.key not in providers]
        started = 0
        for reference in sorted(entries, key=lambda r: self.sort_key(r, entries[r], place)):
            known = self.known[reference]
            if known.ended or gave_up(entries[reference]):
                del self.woken[reference]
                self.fleet_waits.pop(reference, None)
                continue
            if reference in self.busy or not hold and self.another_asks(down, reference):
                continue                    # stays woken
            allowed = not hold and self.may_start(known.repository) and self.moved_to is None and self.update_asked is None
            if not (allowed or to_finish(self.engine(known.repository), entries[reference])):
                continue                    # stays woken: starting is held
            if not entries[reference] and self.passed_over(known):
                continue                    # stays woken: a later pick may take it
            if isinstance(self.fleet, Solo) and reference not in newer and self.takes_slot(reference) and self.free_for(known.repository) <= 0:
                continue                    # stays woken: an earlier start of this pass took the last slot; its blockers are not read
            if not branches.begun_since_restart(entries[reference], run.workflow_of(self.engine(known.repository), known.ref).on_end()) and self.blocked(known):
                del self.woken[reference]   # held back by its blockers: no slot; the poll wakes it when they change
                continue
            slots = self.free_for(known.repository)
            placement = self.fleet.place(self, reference, bool(entries[reference]), slots)
            if isinstance(placement, Hold):
                if self.fleet_waits.get(reference) != placement.reason:
                    self.log(f"{reference}: wait {placement.reason}")
                    self.fleet_waits[reference] = placement.reason
                continue
            self.fleet_waits.pop(reference, None)
            needs_slot = 0 if reference in newer else self.takes_slot(reference)
            if slots <= 0 and needs_slot:
                continue                    # stays woken until a slot is free
            self.log(f"{reference}: step ({self.woken.pop(reference)})")
            engine = self.ran[reference] = self.cache[known.repository]
            future = self.pool.submit(self.step, engine if allowed else replace(engine, hold=True), known.ref)
            future.add_done_callback(lambda _: self.kick.set())
            self.busy[reference] = future
            known.retry = False             # this step is the try
            started += 1
            self.moving(known.repository)
        return started

    def another_asks(self, down, reference):
        """Whether the step of `reference` waits its turn: a service it waits for is down and another task's step is asking it
        (`down`: the open problems)."""
        return not problem_cases.may_ask(down, reference, self.busy)

    def moving(self, repository):
        """A step of the repository started: the idle clock begins again, and an open `IDLE` notice is closed."""
        self.started[repository] = self.clock()
        first = repository not in self.looked     # the first start since the daemon began: a notice an earlier daemon asked is closed too
        self.looked.add(repository)
        if repository in self.idle_open or first:
            self.idle_open.discard(repository)
            engine = self.engine(repository)
            if engine is not None:
                notices = Journal(repository, 0, engine.state)
                if ask := inbox.open_ask_of(notices.read(), IDLE_TOKEN, IDLE):
                    notices.append(inbox.closing_step(ask, "daemon", "moving"))
                    self.inbox_changed = True

    def could_start(self, repository, engine):
        """Whether the last find of the repository gave a task `dispatch` could start: woken, or never begun (a begun task rests on an
        event the poll reports, not on a slot); not ended, not given up, not asking the owner, not held back by blockers, no step running."""
        for reference in self.found.get(repository, ()):
            if not self.fleet.here(reference):
                continue
            known = self.known.get(reference)
            if known is None or known.ended or reference in self.busy or reference in self.flying or known.held:
                continue
            if self.waits_in_tree(repository, engine, known):
                continue
            entries = self.journal(engine, known.ref).read()
            if (reference in self.woken or not entries) and not gave_up(entries) and not inbox.held(inbox.open_ask(entries)):
                return True
        return False

    def watch_idle(self, now):
        """Per repository: a free slot, a task that could start, starting allowed, and no start for `daemon.idle_notice` seconds: one inbox
        notice in the repository's journal 0 (closed when a task of the repository starts)."""
        limit = self.value("daemon.idle_notice")
        if limit <= 0 or self.moved_to is not None or self.update_asked is not None or self.paused_until is not None:
            return
        for repository, engine in self.looped_engines().items():
            if not self.may_start(repository) or self.free_for(repository) <= 0:
                continue
            if now - self.started.setdefault(repository, now) < limit or repository in self.idle_open:
                continue
            notices = Journal(repository, 0, engine.state)
            if inbox.open_ask_of(notices.read(), IDLE_TOKEN, IDLE):
                self.idle_open.add(repository)      # a notice of an earlier daemon is still open
                continue
            if not self.could_start(repository, engine):
                continue
            seconds = int(now - self.started[repository])
            notices.append({"asked": f"{IDLE}: nothing has started for {seconds} seconds", "token": IDLE_TOKEN, "options": {}, "head": None,
                            "reason": f"a slot is free and a task could start, but none has started for {seconds} seconds (daemon.idle_notice is {limit})",
                            "source": "daemon"})
            self.idle_open.add(repository)
            self.log(f"engine: {repository}: {IDLE}: nothing has started for {seconds} seconds")
            self.inbox_changed = True

    def watch_holds(self):
        """Once per tick: one problem of the store for each provider whose hold tasks wait for, answered when none does (ADR 0024)."""
        waits, held = [], {}
        looped = set(self.looped())
        for repository, engine in self.engines().items():
            try:
                state = engine.state if engine.state is not None else self.state
                self.close_hold_notices(repository, state)
                if not holds_.all_holds(state, engine.now()):
                    continue        # nothing is held: no journal is read
                journals = self.open_journals(repository, engine) if repository in looped else self.pulled_journals(repository, state)
                for reference, entries in journals:
                    if not self.fleet.here(reference):
                        continue
                    for _, wait in run.waits_in_force(entries, "pool"):
                        models = wait.get("held_models") or []
                        waits.append((reference, models))
                        for model in models:
                            if found := holds_.held(state, model, engine.now()):
                                held[model] = found
            except Exception as error:      # one repository that cannot be read must not stop the problems of the others
                self.log(f"engine: {repository}: the waits for held providers were not read: {error}")
        try:
            if problems.held_providers(self.state, self.loaded, waits, held.get, self.moment()):
                self.inbox_changed = True
        except Exception as error:      # a problem that cannot be kept must not stop the queue
            self.log(f"engine: the problems of the held providers were not kept: {error}")

    def open_journals(self, repository, engine):
        """`(reference, entries)` of the tasks of `repository` the daemon's loop steps and has not seen end."""
        for reference, known in list(self.known.items()):
            if known.repository == repository and not known.ended:
                yield reference, self.journal(engine, known.ref).read()

    def pulled_journals(self, repository, state):
        """The same for a repository the core pulls, whose tasks the daemon does not know: every journal of this machine (a task that
        ended has no wait in force)."""
        for found, name in Journal.all(state):
            if found == repository:
                yield f"{repository}#{name}", Journal(repository, name, state).read()

    def close_hold_notices(self, repository, state):
        """Once per start: the notices of holds an earlier engine left open in journal 0 are closed."""
        if repository in self.hold_notices_closed:
            return
        notices = Journal(repository, 0, state)
        for ask in inbox.open_asks(notices.read()):
            if entries_module.token_of(ask).startswith("hold:"):
                notices.append({"step": "daemon", "result": "released", "token": entries_module.token_of(ask), "source": "daemon"})
                self.inbox_changed = True
        self.hold_notices_closed.add(repository)

    def watch_rules_waits(self, now):
        """Once per tick, per repository: one notice in journal 0 for a wait for the tracker older than `rules.wait_notice_after` seconds. Its token names the wait by its index in the reference's journal, so a notice is opened once per wait, also
        across restarts and after `seen`; it closes when its own journal says the wait is over. A journal the watch pass of this tick
        looked at is not looked at again: what a step wrote since is seen at the next tick."""
        self.looks, self.pass_looks = self.pass_looks, {}
        try:
            for repository, engine in self.looped_engines().items():
                try:
                    self.watch_rules_waits_of(repository, engine, now)
                except inbox.AnswerError:       # journal 0 is busy with an answer: looked at again at the next tick
                    pass
                except Exception as error:      # a notice that cannot be written must not stop the queue
                    self.log(f"engine: {repository}: the notices of the waits for the tracker were not kept: {error}")
        finally:
            self.looks = None

    def watch_rules_waits_of(self, repository, engine, now):
        notices = Journal(repository, 0, engine.state if engine.state is not None else self.state)
        after = engine.loaded.repository_value(repository, "rules.wait_notice_after")
        due = {}
        for reference, known in list(self.known.items()):
            if known.repository != repository or known.ended or not self.fleet.here(reference):
                continue
            for index, entry in self.tracker_waits_in(engine, reference, known.ref):
                if now >= datetime.fromisoformat(entry["at"]).timestamp() + after:
                    due[f"{RULES_WAIT}{known.ref.name()}:{index}"] = (reference, entry)

        def changes(entries):
            asked = {entries_module.token_of(entry) for entry in entries if "asked" in entry}
            closed = [ask for ask in inbox.open_asks(entries)
                      if entries_module.token_of(ask).startswith(RULES_WAIT) and not self.still_waits(repository, engine, ask["token"])]
            return {token: found for token, found in due.items() if token not in asked}, closed

        if not any(changes(notices.listed())):
            return
        with inbox.step_lock(notices, self.value("inbox.answer_wait")):
            opened, closed = changes(notices.read())
            for token, (reference, wait) in opened.items():
                notices.append({"asked": f"{reference} waits for the tracker", "reason": wait["reason"], "options": [inbox.SEEN],
                                "head": None, "token": token, "source": "daemon"})
                self.log(f"engine: {reference}: waits for the tracker: {wait['reason']}")
                self.inbox_changed = True
            for ask in closed:
                notices.append({"step": ask["asked"], "result": "resolved", "token": ask["token"], "source": "daemon"})
                self.inbox_changed = True

    def still_waits(self, repository, engine, token):
        """Whether the wait a notice's token names is still in force, by the reference's journal alone: nothing is read from the tracker,
        and a reference the daemon has not found yet since it began keeps its notice."""
        name, _, index = token.removeprefix(RULES_WAIT).rpartition(":")
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:
            return False
        known = self.known.get(ref.text())
        if (known is not None and known.ended) or not self.fleet.here(ref.text()):
            return False
        return any(found == int(index) for found, _ in self.tracker_waits_in(engine, ref.text(), ref))

    def blocked(self, known):
        """Whether a task that has not begun is held back by its blockers (`facts.blocked`); logged as the wait it is."""
        if known.read_at:
            held = known.held       # what the poll's read of this reference found: not read again for each woken pass
        else:
            try:
                held = run.read(self.engine(known.repository), known.ref).blocked
            except Exception:
                return False        # not read: the step reads it again and fails or waits on its own
        known.held = held
        if held:
            self.log(f"{known.ref.text()}: wait {blocked_reason(held)}")
        return bool(held)

    def add_unfinished(self):
        """Every task whose journal has a step started and not finished is known and woken, from the journals and the facts stored before the
        restart (`add`): nothing is read from the tracker for it."""
        for repository, name in Journal.all(self.state):
            engine = self.engine(repository)
            if repository not in self.looped() or engine is None:
                continue
            try:
                ref = refs.of_name(self.loaded_of(repository), repository, name)
            except ValueError:      # a journal of no workflow of the settings: not the daemon's
                continue
            if ref.text() in self.known or not self.fleet.here(ref.text()) or not run.runs_something(engine, ref):
                continue
            entries = self.journal(engine, ref).read()
            if run.unfinished(entries):
                self.add(ref, "unfinished").head = head_in(entries)

    def with_work(self):
        """The woken tasks with work to record or a step to run again (class 0 of `work_class`)."""
        found = []
        for reference in list(self.woken):
            known, engine = self.known[reference], self.engine(self.known[reference].repository)
            if engine is not None and not self.held_unmigrated(reference) and not known.ended \
                    and self.work_class(reference, self.journal(engine, known.ref).read()) == 0:
                found.append(reference)
        return found

    def record_first(self):
        """At a start, before the first poll: the results of the runs that finished while no daemon ran are recorded. The tasks with a step
        started and unfinished (`add_unfinished`) are dispatched in hold mode (a step records and starts nothing) and harvested, again and
        again, until none has work left, nothing more can start, or `daemon.start_record_wait` seconds have passed. A chat turn left
        `sending` with a handle is read; a queued message waits for the poll."""
        if self.moved_to is None:
            self.chats_queued = True
        else:
            self.chats_held = True
        self.migrate()
        self.recording = True
        try:
            if self.moved_to is None:
                self.flush_chats(sending_only=True)
            before = set(self.known)
            self.add_unfinished()
            added = set(self.known) - before
            deadline = self.clock() + self.value("daemon.start_record_wait")
            before_busy = set(self.busy)
            steps = 0                   # steps dispatched; a wait is no step: only the deadline bounds the waiting
            while self.clock() < deadline and steps < STEPS_AT_MOST:
                self.harvest()
                if self.with_work():
                    steps += 1
                    if not self.dispatch(hold=True) and not self.busy:
                        break           # nothing can go on: no slot is free for the rest
                recording = [future for reference, future in self.busy.items() if reference not in before_busy]
                if not recording and not self.with_work():
                    break               # no work and no recording step in flight: all is recorded
                if recording:           # a recording step in flight is waited for, however long, until the deadline
                    wait(recording, timeout=0.05, return_when=FIRST_COMPLETED)
            self.harvest()
            for reference in added:
                self.wake(reference, "recorded at start")      # a step of the start only recorded: the task goes on with the poll
        finally:
            self.recording = False

    def harvest(self):
        for reference, future in list(self.busy.items()):
            if future.done():
                del self.busy[reference]
                self.stepped.append(self.known[reference].ref)
                try:
                    outcome = future.result()
                    if outcome.result is not None:
                        self.known[reference].quiet = False     # the step did something that may have moved the facts: the next poll reads them
                    self.settle(reference, outcome)
                except Exception as error:      # the step raised: not an outcome
                    self.known[reference].quiet = False
                    self.failed(reference, error)
                self.flush_chat(self.known[reference].ref, sending_only=self.recording)
        self.harvest_chats()

    def harvest_chats(self):
        for reference, future in list(self.chatting.items()):
            if future.done():
                del self.chatting[reference]
                if future.exception() is not None:
                    self.log(f"engine: {reference}: the chat flush failed: {future.exception()!r}")

    def flush_chat(self, ref, sending_only=False):
        """Send the owner's queued messages of a reference whose role is not running (after its step, at start and after a failed update); in the
        pool. With `sending_only` only a turn that was started (`sending` with a handle) is read: a queued message waits."""
        reference, engine = ref.text(), self.engine(ref.repository)
        if not self.fleet.here(reference) or engine is None or reference in self.chatting:
            return
        try:
            if not chat.pending(engine, ref) or chat.running(engine, ref) or chat.wait_on_newer(engine, ref):
                self.chat_waiting.pop(reference, None)      # a turn of a newer release is read by that release: no flush to spin on
                return
            resuming = chat.resuming(engine, ref)
        except (OSError, ValueError) as error:
            self.log(f"engine: {reference}: the chat outbox is not read: {error}")
            return
        if sending_only and not resuming:
            return
        if not resuming and self.free_for(ref.repository) <= 0:      # a turn is a run: the message stays queued until a slot frees
            self.chat_waiting[reference] = ref
            return
        self.chat_waiting.pop(reference, None)
        future = self.pool.submit(chat.flush, engine, ref)
        future.add_done_callback(lambda _: self.kick.set())
        self.chatting[reference] = future

    def ask_chat(self, ref):
        """A message was admitted outside the daemon's loop (the API, the fleet relay): the loop flushes it, under the slot check. For a repository
        the core pulls it is the event `chat` of the core's store, and the core flushes it."""
        if front.tell(self.state, self.loaded, "chat", ref.text()):
            return
        self.chat_waiting[ref.text()] = ref
        self.kick.set()

    def flush_waiting_chats(self):
        """Each outbox with a message that waited for a slot, flushed again (it waits on while no slot is free)."""
        for ref in list(self.chat_waiting.values()):
            self.flush_chat(ref)

    def flush_chats(self, sending_only=False):
        """At start and after an update that ends without a restart: the messages left unsent (queued, or sending without a reply)
        are sent now, or when their role ends. With `sending_only` only the turns started before (`sending` with a handle) are read."""
        for repository, name in chat.outboxes(self.state):
            if repository not in self.looped():
                continue
            try:
                self.flush_chat(refs.of_name(self.loaded_of(repository), repository, name), sending_only)
            except ValueError:      # an outbox of no workflow of the settings
                continue

    def settle(self, reference, outcome):
        known = self.known[reference]
        engine = self.engine_of_step(reference)
        decision = outcome.decision
        self.log(f"{reference}: {run.render(outcome)}")
        self.member_settled(reference, outcome, run.workflow_of(engine, known.ref).tags)
        problems.stepped(engine, engine.intake, reference, outcome, self.moment())      # an ended task waits for no service
        if isinstance(decision, End):
            known.ended = True
            return
        known.tokens = outcome.tokens or known.tokens
        entries = self.journal(engine, known.ref).read()
        known.head = head_in(entries)
        running = agents_running(engine, handles_of(entries))
        lost = isinstance(decision, Step) and outcome.result is None and just_again(entries, decision.name)
        if lost:                    # woken or asked about at once, whatever else of the task runs
            self.fail(reference, decision.name, outcome.note)
        # another branch to go on with: one stays launchable, or this one recorded a result; a wait or a refusal does not repeat itself
        if outcome.result is not None and (outcome.more or outcome.result != "started" and outcome.tokens > 1):
            self.wake(reference, "next branch")
        # fewer than before plus the one just started: an agent exited while the step ran, and the watch passes a busy reference by
        if (before := self.flying.get(reference, 0)) and running < before + (outcome.result == "started"):
            self.wake(reference, "agent finished")
        if running:
            self.flying[reference] = running
            return
        self.flying.pop(reference, None)
        if isinstance(decision, (Ask, Wait)):
            known.retry = isinstance(decision, Wait) and bool(outcome.note) and outcome.retry      # a wait for a pool, or for a busy lock
            known.retry_at = outcome.retry_at if known.retry else None     # a wait that is due at a time (checks not shown yet)
        elif lost:
            pass
        elif outcome.result is None or (outcome.result == FAILED and run.retries_of(engine, known.ref, entries)(decision.name)):
            self.fail(reference, decision.name, outcome.note or outcome.result or "refused")      # refused, or a step the registry has tried again: counted
        else:
            self.wake(reference, "next step")

    def failed(self, reference, error):
        known = self.known[reference]
        engine = self.engine_of_step(reference)
        journal = self.journal(engine, known.ref)
        raised = getattr(error, "failed_step", None)      # the step `run.run_step` was in, which may have journalled no start yet
        begun = [raised] if raised else list(run.unfinished(journal.read()))
        self.log(f"engine: {reference}: the step raised: {error!r}")
        if begun:
            node, token = getattr(error, "start", None) or begun[-1]
            if getattr(error, "errno", None) == errno.ENOSPC:
                self.disk_full(reference, node, token, error)
                return
            found = service_wait(journal.read(), error, node, token, self.clock(), self.value("daemon.poll_interval"), self.stats.reset)
            if found:
                self.wait_out(reference, *found, journal)
                problems.failed_call(engine, run.service_error(error), reference, self.moment())
            else:
                problems.leave(engine.state, reference, self.moment())
                journal.append({"error": node, "reason": repr(error), "source": "daemon", **({"token": token} if token else {}),
                                **({"engine": self.started_at} if self.started_at else {}),
                                **run.place_fields(engine, error)})
                self.fail(reference, node, repr(error))
        else:
            self.retry_later(known)     # before any step began (a read failed)

    def retry_later(self, known):
        """A failure is tried again after `daemon.poll_interval`; an earlier transient backoff does not hold it back."""
        known.retry_at = self.clock() + self.value("daemon.poll_interval")
        known.retry = True

    def wait_out(self, reference, entry, retry_at, journal):
        """A step that met a failure of a service waits (`service_wait`): nothing is counted, and it is tried again at `retry_at`."""
        known = self.known[reference]
        journal.append({**entry, "source": "daemon"})
        known.retry_at = retry_at
        known.retry = True
        self.log(f"{reference}: {entry['waiting']}: {entry['reason']}: tried again after {retry_at - self.clock():.0f}s")

    def fail(self, reference, step, reason):
        """A step failed: tried again after `daemon.poll_interval`; one whose run ended for a cause outside the model at once. The scheme of the
        round says when the task is held instead. A round whose scheme says nothing of a failure (an older pin) asks the owner after
        `daemon.failures` failures in a row, `daemon.lost_limit` for runs that ended outside the model."""
        known = self.known[reference]
        engine = self.engine_of_step(reference)
        journal = self.journal(engine, known.ref)
        try:
            with inbox.step_lock(journal, self.value("inbox.answer_wait")):     # the same lock an answer takes
                entries = journal.read()
                lost = just_again(entries, step)
                found = again_in_a_row(entries, step) if lost else failures(entries, step, run.retries_of(engine, known.ref, entries))
                asks = not run.waits_out_failures(engine, known.ref, entries)      # else the scheme holds the task, and nobody is asked
                if asks and found >= self.value("daemon.lost_limit" if lost else "daemon.failures") and not gave_up(entries):
                    head = head_in(entries)
                    journal.append({"asked": f"{step}: {GAVE_UP}", "options": {}, "head": head, "reason": reason, "source": "daemon"})
                    self.log(f"{reference}: {step} {'was refused or lost' if lost else 'failed'} {found} times in a row: in the inbox")
                    return
                if lost and not gave_up(entries):
                    self.wake(reference, "lost run")
                    return
        except inbox.AnswerError:       # busy: a step or an answer holds the task; tried again later
            pass
        self.retry_later(known)

    # one pass

    def tick(self):
        """Notice every change once and start the steps the queue lets start."""
        self.reload()
        self.migrate()
        self.connect_notifier()
        self.keep_needs()
        while self.mended:
            reference = self.mended.pop()       # through the same door as an answer: a pulled task is told to its core
            wake(self.state, reference, self.loaded_of(reference.rpartition("#")[0]))
        now = self.clock()
        asked = self.read_adapter_events()
        if self.last_poll is not None and now - self.last_poll > 2 * self.value("daemon.webhook_poll_interval"):
            self.log("engine: the clock jumped (the machine slept?): every repository is polled")
            self.polled_at.clear()
            self.next_poll = now
        if now >= self.next_poll:
            self.next_poll = now + self.value("daemon.poll_interval")
            self.last_poll = now
            self.poll(now, asked)
            self.inbox_changed = self.repairs_due = True
            for engine in self.looped_engines().values():
                self.close_newer(engine)
            self.tend_models(now)
            if (took := self.clock() - now) > self.value("daemon.poll_interval"):
                self.log(f"engine: the poll took {took:.0f}s (daemon.poll_interval is {self.value('daemon.poll_interval')}s); GitHub requests of the last hour: {self.stats.counts()}")
        elif asked:
            self.poll(now, asked)
            self.inbox_changed = True
        if self.chats_queued:               # the queued messages of the start were left for the poll
            self.chats_queued = False
            if self.moved_to is None:
                self.flush_chats()
            else:
                self.chats_held = True
        if now >= self.next_safety:
            self.next_safety = now + self.value("daemon.safety_interval")
            self.wake_all(SWEEPS[1])
        self.read_wakes()
        self.read_hooks()
        self.try_again(now)
        if now >= self.next_recheck:
            self.next_recheck = now + self.value("writes.recheck_after")
            self.recheck_writes(now)
        self.notice_writes()
        self.fleet.tick(self)
        self.watch_agents()
        self.reconcile_stands()
        for _ in range(STEPS_AT_MOST):
            self.harvest()
            self.flush_waiting_chats()          # before the dispatch: a slot is spent once, by whichever asks first
            if not self.dispatch():
                break
        self.watch_repairs()
        self.watch_idle(self.clock())
        self.watch_holds()
        self.watch_rules_waits(self.clock())
        self.update_code()
        self.show_problems()
        self.notify_owner()

    def moment(self):
        """The daemon's clock as a time, the one a problem is dated by."""
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def show_problems(self):
        """Take in runner reports, then mark where each open problem has reached (`problems.show_by`)."""
        try:
            if problems.reported(self.state, self.loaded, self.fleet.runner_problems(), self.moment()):
                self.inbox_changed = True
            problems.keep_served(self.state, self.served(), self.moment())
            if problems.show_by(self.state, self.loaded, self.moment()):
                self.inbox_changed = True
        except Exception as error:      # a problem that cannot be kept or a file of the fleet that cannot be read must not stop the queue
            self.log(f"engine: the problems were not marked: {error}")

    def watch_repairs(self):
        """After the steps and after a poll: the problems of the causes tasks wait for repair."""
        engines = self.looped_engines()
        if not (self.stepped or self.repairs_due or self.repairs.due(engines)):
            return
        self.repairs_due, stepped, self.stepped = False, self.stepped, []
        try:
            name = self.loaded.value("repairs.repository")
            target = self.engine(name) if name in self.served() else None
            if self.repairs.sync(engines, self.served(), stepped, self.state, "daemon", self.moment(), target, self.log):
                self.inbox_changed = True
        except Exception as error:      # a problem that cannot be written must not stop the queue
            self.log(f"engine: the problems of the waits for repair were not kept: {error}")

    def tend_models(self, now):
        """Once per poll, each managed provider: its unit is recorded as this daemon's, an idle one is unloaded (`runtimes.tend`)."""
        pid = os.getpid()
        started = runtimes.system._started(pid)
        for provider in self.loaded.names("providers"):
            try:
                if runtimes.managed(self.loaded, provider):
                    runtimes.tend(self.loaded, self.state, provider, datetime.fromtimestamp(now, timezone.utc), pid, started,
                                  lambda provider=provider: model_use.running(self.state, provider), self.log)
            except OSError as error:
                self.log(f"engine: {provider}: the model is not tended: {error}")

    def stop_models(self):
        """A clean stop: the units no run uses are unloaded."""
        for provider in self.loaded.names("providers"):
            try:
                if runtimes.managed(self.loaded, provider):
                    runtimes.stop_idle(self.loaded, self.state, provider, lambda provider=provider: model_use.running(self.state, provider), self.log)
            except OSError as error:
                self.log(f"engine: {provider}: the model is not unloaded: {error}")

    def recheck_writes(self, now):
        """The writes open longer than `writes.recheck_after`: those a read proves are settled (`writes/verify.py`)."""
        after = self.value("writes.recheck_after")
        for repository in self.looped():
            try:
                old = [found.op.id for found in ledger.open_ops(self.state, repository)
                       if verify.verifiable(found.op) and now - datetime.fromisoformat(found.at).timestamp() > after]
                if old and (engine := self.engine(repository)) is not None:
                    verify.recheck(engine, self.state, repository, old, log=self.log)
            except (ledger.LedgerError, OSError) as error:
                self.log(f"engine: {repository}: the open writes were not rechecked: {error}")

    def sweep_legacy_runs(self, now):
        """The unprotected runs registered here, also of a reference whose round has ended: settled once their processes are gone (`writes/legacy.py`)."""
        if now < self.next_legacy:
            return
        self.next_legacy = now + LEGACY_EVERY
        for repository in self.looped():
            engine = self.engine(repository)
            if engine is None:
                continue
            try:
                run.settle_legacy(engine)
            except Exception as error:      # one repository's runs must not stop the others
                self.log(f"engine: {repository}: its runs without isolation were not swept: {error}")

    def notice_writes(self):
        """One inbox notice in journal 0 per write open longer than `writes.notice_after`; that of a settled one is closed (`writes/held.py`)."""
        self.sweep_legacy_runs(self.clock())
        for repository in self.looped():
            try:
                engine = self.engine(repository)
                counted = {"counts_from": problems.writes_count_from(engine)} if engine is not None else {}
                if held.sync(self.state, repository, self.value("writes.notice_after"), self.clock(), **counted):
                    self.inbox_changed = True
            except (ledger.LedgerError, OSError) as error:
                self.log(f"engine: {repository}: the notices of the open writes were not written: {error}")

    def watched(self, batch):
        """The event log watcher saw new journal lines (any process wrote them): look at the questions now, not at the next poll."""
        self.inbox_changed = True
        self.kick.set()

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

    def wait_for_stop(self, timeout):
        """Wait at most `timeout` seconds for the steps and chat turns already in flight."""
        wait([*self.busy.values(), *self.chatting.values()], timeout=timeout)

    def guard_stop(self, stop, served, deadline):
        """Note in `deadline` when a told stop must be over; leave then if `serve` has not returned (a pass that does not end)."""
        stop.wait()
        if served.is_set():
            return
        seconds = self.value("daemon.stop_wait")
        deadline.append(time.monotonic() + seconds)
        if not served.wait(seconds + STOP_GRACE):
            self.log("engine: the stop waited long enough: leaving")
            self.leave(self.exit_code or 0)

    def serve(self, stop):
        """Tick until `stop` is set or an exit is asked. A stop ends within `daemon.stop_wait` seconds, whatever still runs."""
        served, deadline = threading.Event(), []
        threading.Thread(target=self.guard_stop, args=(stop, served, deadline), daemon=True, name="stop-guard").start()
        log = self.event_log = events.Log(self.state, self.value("api.events_keep"))
        stopped = threading.Event()
        watcher = threading.Thread(target=watch.run, daemon=True, name="events", args=(
            watch.Watcher(self.state), log, stopped, self.value("api.watch_interval"), self.log, self.watched))
        watcher.start()
        server = api.Server(self, self.loaded, log=log)
        try:
            server.start()
        except OSError as error:        # the API is not the daemon's work: a taken port must not stop the queue
            self.log(f"engine: the API is not started: {error}")
            server = None
        self.reconcile_funnel()
        self.look_at_code()
        self.record_first()
        self.connect_notifier()
        self.fleet.start(self)
        while not stop.is_set() and self.exit_code is None:
            try:
                self.tick()
            except Exception as error:      # the daemon outlives any one failing pass
                self.log(f"engine: {error!r}")
            if self.exit_code is not None or stop.is_set():
                break
            delay = self.value("daemon.watch_interval")
            if (since := self.since()) is not None and not self.overdue():
                delay = min(delay, max(0, since + self.value("daemon.update_wait") - self.clock()))
            self.kick.wait(delay)
            self.kick.clear()
        if not deadline:            # an update, or the guard has not run yet
            deadline.append(time.monotonic() + self.value("daemon.stop_wait"))
        remaining = lambda: max(0, deadline[0] - time.monotonic())
        if self.exit_code is None:  # an update does not wait for a step in flight (`leave`)
            self.wait_for_stop(remaining())
        self.fleet.stop()
        stopped.set()

        def close():                # a unit's unload, an API request or the watcher may block: never past the deadline
            self.stop_models()
            if server is not None:
                server.stop()
            watcher.join()

        closing = threading.Thread(target=close, daemon=True, name="stop-close")
        closing.start()
        closing.join(remaining())
        self.pool.shutdown(wait=False)
        getattr(self.needs_pool, "shutdown", lambda **_: None)(wait=False)
        served.set()


# ---- the commands

def unit_text(machine_file, loaded=None, python=None, path=None, clone=None):
    """The user systemd unit: the daemon of this machine's settings, restarted on failure. Agents run in their own
    session and outlive a restart (`KillMode=process`): the new daemon finds them by their handles. `python` is the
    `daemon.python` setting (a name is looked up on the path outside virtual environments); `PYTHONPATH` names the clone,
    so any interpreter of the supported version imports the engine. The default clone is the source the install
    recorded: the running code may be a `versions/<commit>` directory that pruning removes."""
    return service_text(machine_file, "daemon", "vataga engine daemon: keeps the queue and moves workflows on", loaded, python, path, clone)


def core_unit_text(machine_file, loaded=None, python=None, path=None, clone=None):
    """The user systemd unit of the core (`vataga engine core`), made as the daemon's: it restarts on failure and on the exit 75 of an update,
    and leaves the runs of its tasks going when it stops."""
    return service_text(machine_file, "core", "vataga engine core: steps the repositories that are pulled", loaded, python, path, clone)


def service_text(machine_file, action, description, loaded, python, path, clone):
    stop_wait = loaded.value("daemon.stop_wait") if loaded else 60
    python = pathinstall.stable_python(python or (loaded.value("daemon.python") if loaded else None) or "python3", path)
    clone = Path(clone) if clone else versions.source_of() or Path(__file__).resolve().parents[2]
    path = (os.environ.get("PATH", "") if path is None else path).replace("%", "%%")
    command = " ".join(shlex.quote(word) for word in (python, "-m", "vataga", "--config", str(machine_file), "engine", action))
    return "\n".join([
        "[Unit]", f"Description={description}", "After=network-online.target", "",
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
    already there is left alone: the daemon moves it, between its runs. CannotUpdate when it cannot be made."""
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


def install(machine_file, directory=None):
    """Create the runtime clone (`daemon.runtime_path`) and write the unit file; nothing is enabled or started. Returns the file."""
    file = Path(directory) / UNIT if directory else unit_dir() / UNIT
    file.parent.mkdir(parents=True, exist_ok=True)
    machine_file = Path(machine_file).expanduser().resolve()
    loaded = settings.load(None, machine_file, shipped=shipped.DIR, others_stop=True)
    clone_runtime(loaded)
    file.write_text(unit_text(machine_file, loaded, clone=runtime_path(loaded)))
    file.with_name(CORE_UNIT).write_text(core_unit_text(machine_file, loaded, clone=runtime_path(loaded)))
    return file


def run_daemon(machine_file, log=print):
    """Serve in the foreground until SIGTERM or SIGINT, or until the code moved; exit with 0 or `RESTART_CODE`.
    AlreadyRunning when another daemon holds the lock."""
    found = Daemon(machine_file, log=lambda text: log(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"))
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: (stop.set(), found.kick.set()))
    with serving(found.state):
        found.log(f"daemon started: code {found.started_at or 'no git checkout (no restart on update)'}, "
                  f"mode {found.value('queue.mode')}, parallel {found.value('queue.parallel')}, "
                  f"repositories {', '.join(found.served()) or 'none'}")
        orphans.spawn(machine_file, found.state)       # a watcher of its own (one per machine, it ends never): it stops the runs when nobody holds the lock for `daemon.orphan_grace`
        try:
            found.serve(stop)
        finally:
            bridge.stop_all()
        found.log("daemon stopped")
    found.leave(found.exit_code or 0)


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
    hold: str = ""              # why the fleet last held the task (`Daemon.fleet_waits`); "" when it is not held


def at_text(entries):
    stamp = entries[-1].get("at") if entries else None
    return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M") if stamp else ""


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
        return f"waits: {node.id}"      # a caller without facts: a held task's may be the ones that cannot be read
    facts = facts or run.read(engine, ref, entries)
    decision = flow.decisions(facts, entries)[0]
    if isinstance(decision, Step):
        return decision.name
    if isinstance(decision, End):
        return f"ended: {decision.reason}"
    return ("asks: " if isinstance(decision, Ask) else "waits: ") + decision.step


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
    stored = store.load(state)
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
            source = fleet_roots.selected(state, ref.text(), journals.get(ref.text(), []), lease, local_name)
            journal = fleet_roots.journal_of(source) if source is not None else Journal(repository, ref.name(), engine.state)
            machine = source.machine if source is not None else ""
            entries = journal.listed()
            if by_order and not entries and ref.id not in taken and take.from_queue(engine.loaded, repository, ref.workflow):
                continue            # not picked: it is no task of the queue (a card in the queue status shows as "not in the order")
            entry = facts.get(ref.text())
            known = entry.facts if entry is not None else None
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
        entries = Journal(repository, name, state).listed()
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
