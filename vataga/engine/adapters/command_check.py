"""A command run apart from the engine like an agent, one process per run: the repository's check command (`start`: `sh -c <command>`)
or a program and its arguments that no shell parses (`start_argv`).

State of a run, in `<state>/<handle>/`: `run.json` (format, pid, start time of the process, folder; the command of `start`), `out.txt` (stdout and
stderr together) and `exit` (written by the wrapper when the command ends: its exit code). The engine keeps nothing in
memory, so a new engine reads a run an old one started, and a run that is still going is not started again.
"""
import os
import subprocess
import time
from pathlib import Path

from .. import isolation, processes, test_runs
from ..processes import (FORMAT, LAUNCH_GRACE, LAUNCH_WAIT, TOKEN_ENV, alive, format_of, launching, lost_reason, new_launch, read_launch,
                          stop_run, wrapper, write_json)

FINISHED, RUNNING, UNKNOWN = "finished", "running", "unknown"
STATE = Path.home() / ".local" / "state" / "vataga" / "checks"


def command_for(launch_wait):
    return wrapper("RUN_DIR", 'sh -c "$1"', launch_wait)


SHELL_ADDS = ("PWD", "OLDPWD", "SHLVL", "_")      # variables a shell exports on its own


def argv_command_for(launch_wait, env):
    """The wrapper of `start_argv`: the words are run as they are. `nice` executes them as a program, never as a builtin of the shell
    or an assignment; `env` takes out what the shell added."""
    unset = "".join(f" -u {name}" for name in SHELL_ADDS if name not in env)
    return wrapper("RUN_DIR", f'/usr/bin/env{unset} /usr/bin/nice -n 0 -- "$@"', launch_wait)


WRAPPER = command_for(LAUNCH_WAIT)
HEAD, TAIL = 500, 3000         # characters of the output a result keeps: the start (of a long output), and the end


class CommandCheck:
    def __init__(self, state=None, launch_wait=LAUNCH_WAIT, launch_grace=LAUNCH_GRACE, clock=time.time, loaded=None,
                 env=None):
        self.loaded = loaded          # the settings an isolated start reads its boundary from
        self.env = env or {}          # variables every `start` adds to its own (the machine's test queue, vataga/engine/test_runs.py)
        self.state = Path(state) if state else STATE
        self.launch_wait, self.launch_grace, self.clock = launch_wait, launch_grace, clock
        self.children = {}      # the processes this engine started: reaped on poll, so a finished one is no zombie

    def start_argv(self, handle, folder, argv, env, given=None, isolate=False):
        """As `start`, for a program and its arguments: no shell parses them and the process gets `env` and `RUN_DIR` only. `RUN_DIR`
        is also what marks its processes (`stop`, `kill`). The words and `env` may hold secrets: `run.json` keeps neither. `hidden.json`
        records `given`, the values not to be shown, before there is a run to recover (processes.write_hidden). With `isolate` the program
        runs inside the boundary, which writes its folder and the run's home."""
        home = self.state / handle
        home.mkdir(parents=True)
        processes.write_hidden(home, given or {})
        info = {"pid": None, "started": None, "folder": str(folder), **new_launch(self.launch_wait, self.launch_grace, self.clock),
                "run_token": str(home), "token_env": "RUN_DIR"}
        write_json(home / "run.json", info)
        script, environment = argv_command_for(self.launch_wait, env), {**env, "RUN_DIR": str(home)}
        if isolate:        # what the outer shell would take out of the environment is not there: the boundary sets it
            argv, environment = isolation.launch(self.loaded, ["/usr/bin/nice", "-n", "0", "--", *argv], environment, [folder, home, processes.tmp_in_state(folder)], daemon={})
            script = processes.wrapper("RUN_DIR", '"$@"', self.launch_wait)
        with (home / "out.txt").open("wb") as out:
            process = subprocess.Popen(["sh", "-c", script, "sh", *argv], cwd=folder, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=subprocess.STDOUT, start_new_session=True, env=environment)
        processes.record_started(home, info, process, "run.json")
        self.children[handle] = process
        return handle

    def start(self, handle, folder, command, isolate=False):
        home = self.state / handle
        home.mkdir(parents=True)                # FileExistsError: the handle is used
        info = {"pid": None, "started": None, "folder": str(folder), "command": command,
                **new_launch(self.launch_wait, self.launch_grace, self.clock)}
        write_json(home / "run.json", info)
        tmp = processes.tmp_in_state(folder)
        own = {**self.env, "TMPDIR": str(tmp), "RUN_DIR": str(home), TOKEN_ENV: info["run_token"]}
        script, words, environment = command_for(self.launch_wait), [command], {**test_runs.inherited(os.environ), **own}
        if isolate:
            words, environment = isolation.launch(self.loaded, ["sh", "-c", command], own, [folder, home, tmp],
                                                  daemon=test_runs.inherited(os.environ))
            script = processes.wrapper("RUN_DIR", '"$@"', self.launch_wait)
        with (home / "out.txt").open("wb") as out:
            process = subprocess.Popen(["sh", "-c", script, "sh", *words], cwd=folder, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=subprocess.STDOUT, start_new_session=True, env=environment)
        processes.record_started(home, info, process, "run.json")
        self.children[handle] = process
        return handle

    def poll(self, handle):
        home = self.state / handle
        if format_of(home) > FORMAT:
            return RUNNING
        if (home / "exit").exists():
            return FINISHED
        if not (home / "run.json").exists():
            return UNKNOWN
        info = read_launch(home)
        child = self.children.get(handle)
        if child is not None:
            child.poll()
        if info.get("pid") is None:        # the engine was cut off between the process and its record
            return RUNNING if launching(info, self.clock()) else FINISHED
        return RUNNING if alive(info) else FINISHED

    def stop(self, handle, force=False):
        """`gone`, `signalled` or `unknown`, as `Agent.stop` (vataga/engine/agent.py)."""
        try:
            info = read_launch(self.state / handle)
        except (OSError, ValueError):
            return "gone"
        if info is None:
            return "unknown"
        return stop_run(info, force, self.clock())

    def age(self, handle):
        """Seconds since the run was started (0 when it is not known, or a newer release started it)."""
        try:
            return self.clock() - read_launch(self.state / handle)["created"]
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def kill(self, handle):
        """Every process of the run gets SIGKILL (the timeout of a step): the run's `timeout` file records why, so its result says so. `gone`, `signalled` or `unknown` as `stop`."""
        home = self.state / handle
        if home.is_dir() and format_of(home) <= FORMAT:
            (home / "timeout").touch()
        return self.stop(handle, force=True)

    def output(self, handle):
        """The whole output of a run (`out.txt`), not the kept head and tail; "" when there is none."""
        out = self.state / handle / "out.txt"
        return out.read_text(errors="replace") if out.exists() else ""

    def result(self, handle):
        """`{exit, head, tail}` of a finished run: `exit` is None when the process was lost before it wrote its code; `timeout` is true when `kill` ended it. A lost run
        (no code, no timeout) also has `lost`: why."""
        home = self.state / handle
        code = (home / "exit").read_text().strip() if (home / "exit").exists() else None
        text = (home / "out.txt").read_text(errors="replace") if (home / "out.txt").exists() else ""
        found = {"exit": int(code) if code and code.lstrip("-").isdigit() else None,
                 "head": text[:HEAD] if len(text) > TAIL else "", "tail": text[-TAIL:]}
        if (home / "timeout").exists():
            return {**found, "timeout": True}
        return found if found["exit"] is not None else {**found, "lost": lost_reason(home)}
