"""The machine is checked before a repository takes a task (docs/engine-settings.md, "`daemon.disk_min_mib`").

Four things must hold or every task would fail one after another: the limits of the accounts read, the tracker's token works, the
disk has room (free space, inodes, and a file can be written), and the repository's checks can run (the program of its `check`
command and the interpreter of the agents' hooks exist). Each failure is a `Cause`; the daemon takes nothing for a repository that has
one, tells the owner once per cause, and takes tasks again when the cause is gone at a later poll.

Besides these, `machine.needs` of the settings lists what the machine needs: `unmet` checks it, `mend` runs the command of a need, and
`<state>/needs.json` keeps when each was run and which needs are being mended (ADR 0025; the rules are `vataga/dispatch`).
"""
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from ..common import deny_terms
from ..dispatch.application import needs as need_cases
from . import agents, cel, describe, isolation, model_rules, providers, settings, skills, test_runs
from .journal import state_root

MIB = 2 ** 20
OUTPUT_KEPT = 2000       # characters of the end of what a command that mends said
TOKEN = "tracker"


@dataclass(frozen=True)
class Cause:
    key: str        # what is wrong, stable while it lasts: `limits:<provider>`, `tracker`, `disk:<place>`, `checks:<program>`
    text: str       # for the owner
    repositories: tuple | None = None       # of a need: where it is unmet; None: everywhere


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


ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
PLAIN = re.compile(r"[A-Za-z0-9_.+/][A-Za-z0-9_.+/-]*")     # a name or a path the shell takes as it is written
SPANS = ("$(", "`", "${", *";&|<>()")       # in an assignment: its end, or the next command, cannot be told from the words


def _program(command):
    """The word of `command` that names its program, after the assignments; None when it cannot be told."""
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    lexer = shlex.shlex(command, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    for word in words:
        start = lexer.instream.tell()
        lexer.get_token()
        raw = command[start:lexer.instream.tell()].lstrip()
        if not ASSIGNMENT.match(raw):
            # a relative path is found from the task's folder, which is not known here
            return word if PLAIN.fullmatch(word) and (os.sep not in word or os.path.isabs(word)) else None
        if word.startswith("PATH=") or any(part in word for part in SPANS):
            return None
    return None


def _runs(program):
    """Whether the shell that runs the check finds `program`: a keyword, a builtin or a program."""
    if os.path.isabs(program):
        return os.access(program, os.X_OK)
    try:
        found = subprocess.run(["sh", "-c", 'command -v "$1"', "sh", program], stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
    except OSError:
        return True
    # A relative PATH entry is resolved in the task folder, which is unknown here.
    return found or any(not os.path.isabs(part) for part in os.get_exec_path())


def checks(loaded, repository):
    """A cause for the interpreter of the agents' hooks when it is gone, and for the program of the repository's `check` command when it
    is surely missing (only when the checks run the command here: `checks_from` is `command` or `both`)."""
    found = []
    if not os.access(sys.executable, os.X_OK):
        found.append(Cause("checks:interpreter", f"the interpreter of the hooks, {sys.executable}, is gone"))
    command = loaded.repository_value(repository, "check")
    if command and loaded.repository_value(repository, "checks_from") in ("command", "both"):
        program = _program(command)
        if program and not _runs(program):
            found.append(Cause(f"checks:{Path(program).name}", f"the check command of {repository} cannot run: {program} is not installed"))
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


@dataclass(frozen=True)
class Need:
    """One `[machine.needs.<name>]`."""
    name: str
    check: str          # a command, or a name of `ENGINE_CHECKS`
    fix: str            # "": only told
    condition: str      # the key `for`; "": every task
    inside: bool
    every: int
    timeout: int
    show: dict


def needs(loaded):
    """The needs of the machine, in the order of the settings."""
    names = dict.fromkeys(found[2] for found in loaded.segments.values() if found[:2] == settings.NEEDS)
    found = []
    for name in names:
        value = lambda key, default: loaded.value(f"machine.needs.{name}.{key}", default)
        found.append(Need(name, value("check", ""), value("fix", ""), value("for", ""), value("inside", False),
                          value("every", 3600), value("timeout", 600), value("show", {"queue": 0, "inbox": 0, "telegram": 0})))
    return found


def _missing_skills(loaded, repositories, state, may):
    """The skills of each role that the agent of one of its models does not list: a step may choose any of them."""
    found, asked = [], set()
    for repository, merge in repositories.items():
        port = skills.connect(merge)
        for role in merge.names("roles"):
            names = merge.value(f"roles.{role}.skills", [])
            for model in model_rules.reachable(merge, role) if names else ():
                adapter = agents.adapter_name(merge, model.partition(":")[0])
                words = agents.client_of(merge, model)
                key = (adapter, tuple(names), tuple(sorted(words.items())))
                if key in asked or not may({"repository": repository, "role": role, "agent": adapter}):
                    continue
                asked.add(key)
                describe.forget(adapter, words)       # the listing kept may be older than a `fix`
                missing, failed = port.check(adapter, names, words)
                if missing:
                    how = port.install(adapter)
                    found.append(f"the {adapter} agent lacks the skills {', '.join(missing)}" + (f" (listing failed: {failed})" if failed else "")
                                 + (f". Install: {how}" if how else ""))
    return list(dict.fromkeys(found)), None


def _full_disk(loaded, repositories, state, may):
    return [cause.text for cause in disk(loaded, [("state", state), ("tmp", tempfile.gettempdir())])], None


def _missing_programs(loaded, repositories, state, may):
    found = {repository: checks(merge, repository) for repository, merge in repositories.items() if may({"repository": repository})}
    return (list(dict.fromkeys(cause.text for causes in found.values() for cause in causes)),
            tuple(repository for repository, causes in found.items() if causes))


def _unread_deny_list(loaded, repositories, state, may):
    """The list matters only when a repository is public: without it nothing is written there (guard.py)."""
    public = tuple(repository for repository, merge in repositories.items()
                   if merge.value(f"repositories.{repository}.public", False) and may({"repository": repository}))
    if not public:
        return [], None
    try:
        deny_terms.load(deny_terms.path())
    except (OSError, UnicodeDecodeError) as error:
        return [f"the deny list {deny_terms.path()} cannot be read ({error.__class__.__name__})"], public
    return [], None


# `check = "<name>"`: `(loaded, {repository: its merge}, state, may)` -> `(why, repositories)`: why the need is not met, [] when it is,
# and where it is not (None: everywhere); `may(env)`: whether a run `env` may need it
ENGINE_CHECKS = {
    "skills": _missing_skills,
    "isolation": None,       # the engine's Python, started inside the isolation: `_inside`
    "disk": _full_disk,
    "check program": _missing_programs,
    "deny list": _unread_deny_list,
}


def _run(command, timeout, argv=None, env=None):
    """`(why, output)`: why `command` did not exit 0 within `timeout` seconds (None when it did), and the end of what it said.
    Every process it started is killed at the timeout. `argv` and `env`: what runs `command`, when not a shell of the machine."""
    with tempfile.TemporaryFile() as said:
        try:
            process = subprocess.Popen(argv or ["sh", "-c", command], env=test_runs.inherited(os.environ) if env is None else env,
                                       stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT, start_new_session=True,
                                       cwd="/" if argv else None)
        except OSError as error:
            return f"`{command}` did not start: {error.strerror or error}", ""
        try:
            code = process.wait(timeout)
            why = f"`{command}` exited {code}" if code else None
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            why = f"`{command}` ran longer than {timeout} seconds"
        said.seek(max(0, said.seek(0, os.SEEK_END) - OUTPUT_KEPT))
        return why, said.read().decode(errors="replace").strip()


def _inside(need, repositories):
    """`(why, repositories)`: why `need` is not met in the isolation of the runs it is for ([] when it is), and of which repositories. A repository whose runs are not inside a boundary
    is not looked at: with no adapter where one is required, no run starts (`run.boundary_wait`)."""
    python = need.check == "isolation"
    command = shlex.join([sys.executable, "-c", ""]) if python else need.check
    argv = [sys.executable, "-c", ""] if python else ["sh", "-c", need.check]
    failed = {}             # why -> the repositories
    for repository, merge in repositories.items():
        if (merge.value("isolation.adapter") == "none" or not isolation.required(merge, repository)
                or not applies(need, {"repository": repository})):
            continue
        words, env = isolation.launch(merge, argv, {}, [], daemon=test_runs.inherited(os.environ), readable=isolation.program_paths())
        why, output = _run(command, need.timeout, words, env)
        if why:
            said = output.splitlines()[-1:]
            failed.setdefault(": ".join([f"{sys.executable} does not start" if python else why, *said]), []).append(repository)
    return ([f"in the isolation of {', '.join(names)}: {why}" for why, names in failed.items()],
            tuple(name for names in failed.values() for name in names))


def _check(need, loaded, repositories, state):
    """`(why, repositories)` of one need, as `ENGINE_CHECKS` gives it."""
    named = ENGINE_CHECKS.get(need.check)
    if need.check == "isolation" or need.inside and not named:
        return _inside(need, repositories)
    if named:
        return named(loaded, repositories, state, partial(applies, need))
    return list(filter(None, [_run(need.check, need.timeout)[0]])), None


def unmet(loaded, repositories, state, names=None):
    """A cause `need:<name>` for each need of `loaded` (of `names`, where given) that its check finds unmet; `repositories` is
    `{name: its merge}` of those served. Nothing is mended. A command of a need with `inside` runs in the isolation of the runs it is
    for (`_inside`); a check of the engine other than `isolation` is the engine's own code and runs outside."""
    state = Path(state) if state is not None else state_root()
    found, checked, only = [], [], {}
    for need in needs(loaded):
        if names is not None and need.name not in names:
            continue
        checked.append(need.name)
        try:
            why, where = _check(need, loaded, repositories, state)
        except Exception as error:          # it is not known to be met, and the other needs are still checked
            why, where = [f"its check failed: {error!r}"], None
        if why:
            found.append(Cause(f"need:{need.name}", "; ".join(why), where))
            if where is not None:
                only[need.name] = sorted(where)
    _keep(state, only={**{name: where for name, where in _kept(state).get("only", {}).items() if name not in checked}, **only})
    return found


def mend(need):
    """Run the `fix` of `need`; what it said, and why it failed when it did."""
    why, output = _run(need.fix, need.timeout)
    return "\n".join(filter(None, [why, output]))


class _Known:
    """The `cel.evaluate` env of the names a run is known by; another name cannot be told."""

    def __init__(self, known):
        self.known = known

    def name(self, parts):
        if parts[0] not in self.known:
            raise cel.CelError(f"{parts[0]} is not known", 0)
        return self.known[parts[0]]


def _told(condition, env):
    """Whether the condition holds for the run `env`; None when it cannot be told from what is given."""
    try:
        return cel.evaluate(cel.parse(condition), _Known(env)) is True
    except cel.CelError:
        return None


def applies(need, env):
    """Whether the run `env` (`repository`, `workflow`, `role`, `agent`; any may be left out) may need `need`."""
    return need_cases.applies(need.condition, lambda: _told(need.condition, env))


def _kept(state):
    try:
        return json.loads(((Path(state) if state is not None else state_root()) / "needs.json").read_text())
    except (OSError, ValueError):
        return {}


def _keep(state, **changed):
    folder = Path(state) if state is not None else state_root()
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, prefix="needs.json.", delete=False) as temporary:
        json.dump({**_kept(folder), **changed}, temporary)
    os.replace(temporary.name, folder / "needs.json")


def only(state):
    """`{name: repositories}` of the needs the last check found unmet in some repositories only."""
    return _kept(state).get("only", {})


def held(state):
    """The needs that are being mended, or wait to be."""
    return set(_kept(state).get("held", ()))


def hold(state, names):
    if set(names) != held(state):
        _keep(state, held=sorted(names))


def tried(state, name):
    """`(at, commit, output)` of the last run of the need's `fix`, None when there was none."""
    found = _kept(state).get("tried", {}).get(name)
    return tuple(found) if found else None


def record(state, name, at, commit, output):
    _keep(state, tried={**_kept(state).get("tried", {}), name: [at, commit, output]})
