"""The machine is checked before a repository takes a task (docs/engine-settings.md, "`daemon.disk_min_mib`").

Four things must hold or every task would fail one after another: the limits of the accounts read, the tracker's token works, the
disk has room (free space, inodes, and a file can be written), and the repository's checks can run (the program of its `check`
command and the interpreter of the agents' hooks exist). Each failure is a `Cause`; the daemon takes nothing for a repository that has
one, tells the owner once per cause, and takes tasks again when the cause is gone at a later poll.
"""
import os
import shlex
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import providers
from .journal import state_root

MIB = 2 ** 20
TOKEN = "tracker"


@dataclass(frozen=True)
class Cause:
    key: str        # what is wrong, stable while it lasts: `limits:<provider>`, `tracker`, `disk:<place>`, `checks:<program>`
    text: str       # for the owner


def limits(loaded, now, state, readers=None):
    """A cause for each subscription provider that some role lists and whose limits cannot be read (a reading that fails closes the pool
    and every task that needs it would wait without a word)."""
    listed = {model.partition(":")[0] for role in loaded.names("roles") for model in loaded.value(f"roles.{role}.models", [])}
    found = []
    for provider in sorted(listed):
        if loaded.value(f"providers.{provider}.kind") != "subscription":
            continue
        verdict = providers.provider_status(loaded, provider, now, readers=readers, state=state, cached=True)
        if verdict.reason.startswith("unreadable"):
            found.append(Cause(f"limits:{provider}", f"the limits of {provider} cannot be read ({verdict.reason.partition(': ')[2] or verdict.reason})"))
    return found


def token_cause(error):
    """The cause a failed poll shows when the tracker refused the token (401, or a refused login named so); None for any other failure."""
    refused = getattr(error, "status", None) == 401 or (getattr(error, "reason", None) == "scope" and "bad credentials" in str(error).lower())
    return Cause(TOKEN, f"the tracker refuses the token: {str(error)[:200]}") if refused else None


def disk(loaded, places):
    """A cause for each `(name, folder)` of `places` that has less free space or fewer free inodes than `daemon.disk_min_mib` and
    `daemon.inodes_min` (0 = not looked at), or where a file cannot be written (a quota that is full shows nowhere else)."""
    least_mib, least_inodes = loaded.value("daemon.disk_min_mib"), loaded.value("daemon.inodes_min")
    found = []
    for name, folder in places:
        try:
            with tempfile.TemporaryFile(dir=folder) as probe:
                probe.write(b"x")
                probe.flush()
            inodes = os.statvfs(folder)
            free = inodes.f_bavail * inodes.f_frsize // MIB
        except (OSError, TypeError, ValueError) as error:
            found.append(Cause(f"disk:{name}", f"{folder} cannot be written: {getattr(error, 'strerror', None) or error}"))
            continue
        if least_mib and free < least_mib:
            found.append(Cause(f"disk:{name}", f"{folder} has {free} MiB free (daemon.disk_min_mib is {least_mib})"))
        elif least_inodes and inodes.f_files and inodes.f_favail < least_inodes:
            found.append(Cause(f"disk:{name}", f"{folder} has {inodes.f_favail} inodes free (daemon.inodes_min is {least_inodes})"))
    return found


def _runs(program):
    return os.access(program, os.X_OK) if os.sep in program else shutil.which(program) is not None


def checks(loaded, repository):
    """A cause for the interpreter of the agents' hooks when it is gone, and for the program of the repository's `check` command when it
    is not on `PATH` (only when the checks run the command here: `checks_from` is `command` or `both`)."""
    found = []
    if not os.access(sys.executable, os.X_OK):
        found.append(Cause("checks:interpreter", f"the interpreter of the hooks, {sys.executable}, is gone"))
    command = loaded.repository_value(repository, "check")
    if command and loaded.repository_value(repository, "checks_from") in ("command", "both"):
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        if words and not _runs(words[0]):
            found.append(Cause(f"checks:{Path(words[0]).name}", f"the check command of {repository} cannot run: {words[0]} is not installed"))
    return found


def causes(loaded, repository, state, now):
    """Every cause that stops `repository` from taking a task now (the tracker's token is told by the poll: `token_cause`)."""
    state = Path(state) if state is not None else state_root()      # the daemon runs with no state: the default folder
    try:
        state.mkdir(parents=True, exist_ok=True)      # not made yet on a first run: the probe needs it
    except OSError:
        pass        # `disk` tells it as a folder that cannot be written
    places = [("state", state), ("tmp", tempfile.gettempdir())]
    return limits(loaded, now, state) + disk(loaded, places) + checks(loaded, repository)
