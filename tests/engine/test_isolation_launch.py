"""The launches of roles, checks and chat inside the boundary (C13); every secret here is synthetic."""
import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.engine import shell_agent, test_command_node, test_run
from tests.engine.test_isolation import available
from tests.engine.test_isolation_check import load, program, world   # noqa: F401  (fixture)
from vataga.engine import adapter_agent, agents, chat, isolation, processes, run, test_runs
from vataga.engine.journal import state_root
from vataga.engine.adapters import command_check

SECRET = "synthetic-hidden-value-0004"
TOKEN = "synthetic-env-token-0005"
ADAPTER = next((name for name in ("bwrap", "unshare") if available(name)), None)
needs_boundary = pytest.mark.skipif(ADAPTER is None, reason="no boundary works on this machine")

AGENT = r"""#!/usr/bin/python3
import json, os, sys

def read(path):
    try:
        with open(path) as file:
            return file.read()
    except OSError:
        return None

found = {"hidden": read(sys.argv[1]), "outside": read(sys.argv[2]), "token": os.environ.get("GH_TOKEN"),
         "given": os.environ.get("LIVE_VALUE"), "own": os.environ.get("OWN_TOKEN"), "prompt": sys.argv[3]}
with open(os.path.join(os.environ["AGENT_DIR"], "outcome.json"), "w") as file:
    json.dump({"verdict": "done", "data": found}, file)
print("given is", os.environ.get("LIVE_VALUE"))
"""


@pytest.fixture
def secrets_of(world, monkeypatch):      # noqa: F811
    """The files the fake agent tries to read, and `$GH_TOKEN` in the daemon's environment."""
    (world / "home" / "hidden" / "credential").write_text(SECRET)
    (world / "private").write_text("private")
    program(world / "tools", "agent", "")
    (world / "tools" / "agent").write_text(AGENT)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    return world


def shell_run(world, adapter):   # noqa: F811
    """The shell adapter, copied among the files the boundary shows."""
    program = world / "tools" / "adapter_sh.py"
    program.write_text(shell_agent.FIXTURE.read_text())
    return shell_agent.agent(world / "runs" / "agents", load(world, adapter), program)


def finished(runner, handle):
    deadline = time.time() + 60
    while runner.poll(handle) != "finished":
        assert time.time() < deadline, "the run did not finish"
        time.sleep(0.05)


def run_agent(world, adapter, isolate, **more):     # noqa: F811
    agent = shell_run(world, adapter)
    script = f"{world}/tools/agent {world}/home/hidden/credential {world}/private go"
    handle = shell_agent.start(agent, world / "work", script, isolate=isolate, **more)
    finished(agent, handle)
    found = agent.result(handle)
    assert found["verdict"] == "done", found
    return agent.state / handle, found["data"]


@needs_boundary
def test_an_isolated_role_sees_no_secret(secrets_of):
    _, seen = run_agent(secrets_of, ADAPTER, True)
    assert seen == {"hidden": None, "outside": None, "token": None, "given": None, "own": None, "prompt": "go"}


def test_a_role_outside_the_boundary_sees_them(secrets_of):
    _, seen = run_agent(secrets_of, "none", False)
    assert seen == {"hidden": SECRET, "outside": "private", "token": TOKEN, "given": None, "own": None, "prompt": "go"}


@needs_boundary
def test_tmpdir_writable_inside_boundary(secrets_of):
    work = str(secrets_of / "work")
    tmp = adapter_agent.tmp_of(state_root(), work)
    check = command_check.CommandCheck(state=secrets_of / "runs" / "checks", loaded=load(secrets_of, ADAPTER))
    check.start("c", work, 'echo hi > "$TMPDIR/check"', isolate=True)
    finished(check, "c")
    assert (tmp / "check").read_text() == "hi\n"
    (secrets_of / "tools" / "agent").write_text('#!/bin/sh\necho hi > "$TMPDIR/role"\n')
    agent = shell_run(secrets_of, ADAPTER)
    handle = shell_agent.start(agent, work, f"{secrets_of}/tools/agent", isolate=True)
    finished(agent, handle)
    assert (tmp / "role").read_text() == "hi\n"


@needs_boundary
def test_the_values_reach_an_isolated_run(secrets_of):
    home, seen = run_agent(secrets_of, ADAPTER, True, env={"LIVE_VALUE": "synthetic-live-value", "OWN_TOKEN": "synthetic-own"})
    assert seen["given"] == "synthetic-live-value"
    assert seen["hidden"] is None and seen["outside"] is None and seen["token"] is None
    assert seen["own"] is None      # a live-check value under a protected name does not get in
    assert (home / "exit").read_text() == "0"


@needs_boundary
def test_the_secrets_file_of_an_isolated_run_holds_no_protected_name(secrets_of, monkeypatch):
    from tests.agents.specs import spec as base_spec
    from tests.engine.test_adapter_agent import FAKE
    from tests.engine.test_isolation_check import SYSTEM, REPOSITORY
    from vataga.agents.protocol import McpServer
    from vataga.engine import adapter_agent
    monkeypatch.setenv("FAKE_MCP", "1")

    def outside(path):
        return not any(str(path).startswith(folder + "/") for folder in SYSTEM)

    def chain_of(interpreter):
        """The interpreter and every symlink it resolves through, plus the base installation it runs from."""
        chain, target = [interpreter], interpreter
        while target.is_symlink():
            target = Path(os.readlink(target)) if os.path.isabs(os.readlink(target)) else target.parent / os.readlink(target)
            chain.append(target)
        base_prefix = subprocess.run([str(interpreter), "-c", "import sys; print(sys.base_prefix)"], check=True,
                                    capture_output=True, text=True).stdout.strip()
        return chain, base_prefix

    # The old test ran the adapter with `{python}`, which the engine substitutes with its own interpreter (the
    # project's virtualenv here). Keep that substitution when the engine interpreter is an outside-SYSTEM path; a
    # system engine has no outside interpreter, so make a virtualenv outside SYSTEM and run it directly instead.
    interpreter = Path(sys.executable)
    if outside(interpreter):
        program = f'[agents.claude]\nprogram = ["{{python}}", {json.dumps(str(FAKE))}]\n'
        chain, base_prefix = chain_of(interpreter)
        runtime = [*(str(path) for path in chain), *isolation.program_paths()]
        dependencies = None
    else:
        venv = secrets_of / "python-env"
        if any(str(venv).startswith(folder + "/") for folder in SYSTEM):
            pytest.skip("the temporary folder is inside SYSTEM")
        # Use the base installation's own interpreter when it is outside SYSTEM (a uv setup, for one), so the
        # virtualenv's interpreter is the one the boundary has to see; otherwise the runner's interpreter still
        # gives a virtualenv outside SYSTEM, with the base installation as its symlink target.
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        base = Path(sys.base_prefix)
        base_interpreter = base / "bin" / f"python{version}"
        if not base_interpreter.exists() or not outside(base_interpreter):
            base_interpreter = Path(sys.executable)
        # `--without-pip`: the test only needs the interpreter and a .pth, not pip; a clean environment keeps the
        # inherited PYTHONHOME/VIRTUAL_ENV out of the virtualenv it creates.
        subprocess.run([str(base_interpreter), "-m", "venv", "--without-pip", str(venv)], check=True,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(secrets_of), "TMPDIR": str(secrets_of)})
        interpreter = venv / "bin" / "python"
        # The adapter runs this outside-SYSTEM path. It may be a symlink chain to a system interpreter (a virtualenv
        # over a system base); the boundary exposes the chain and the base installation below, so the path itself is
        # what the old exposure list omitted.
        site = next((venv / "lib").glob("python*/site-packages"))
        dependencies = next((path for path in sys.path if (Path(path) / "jsonschema").is_dir()), None)
        assert dependencies, "jsonschema is not on sys.path"
        (site / "test-dependencies.pth").write_text(dependencies + "\n")
        chain, base_prefix = chain_of(interpreter)
        # The adapter program uses the virtualenv interpreter directly: the test's subject is that interpreter and its
        # runtime paths. The `{python}` substitution of `program_of` (the engine interpreter) is covered by the
        # AdapterAgent tests, which start the fake adapter with the substitution.
        program = f'[agents.claude]\nprogram = [{json.dumps(str(interpreter))}, {json.dumps(str(FAKE))}]\n'
        runtime = [str(venv), *(str(path) for path in chain), base_prefix, *isolation.program_paths(), dependencies]
    # The adapter runs an outside-SYSTEM interpreter path; its symlink chain and base installation are exposed
    # below, so a virtualenv over a system base (whose binary sits in SYSTEM) is covered too.
    assert outside(interpreter), "the test must run an interpreter path outside SYSTEM"
    loaded = load(secrets_of, ADAPTER, REPOSITORY + program,
                  expose=[*SYSTEM, *runtime, str(secrets_of / "tools"), str(FAKE.parent), "~/shown", "~/state"])
    agent = adapter_agent.AdapterAgent(loaded, "claude", secrets_of / "runs" / "agents")
    spec = base_spec(folder=str(secrets_of / "work"), prompt="mcp", hooks=(), endpoint=None, tools=("browser",),
                     tool_env={"OUTSIDE": str(secrets_of / "outside")},
                     mcp_servers={"vataga_browser": McpServer("srv", ("{secrets_file}",))})
    handle = agent.start(spec, isolate=True, env={"LIVE_VALUE": "synthetic-live-value", "OWN_TOKEN": "synthetic-own-token"})
    finished(agent, handle)
    done = agent.result(handle)
    assert done["verdict"] == "done", done
    seen_path = agent.state / handle / "seen.json"
    assert seen_path.is_file(), "the fake adapter did not run inside the boundary"
    seen_data = json.loads(seen_path.read_text())
    seen = seen_data["secrets_file"]
    # The fake adapter saw the world's absent `outside` file only if it ran outside the boundary.
    assert seen_data["outside"] is False
    assert "LIVE_VALUE" in seen and "synthetic-live-value" in seen and "OWN_TOKEN" not in seen and "synthetic-own-token" not in seen


@needs_boundary
def test_stop_finds_an_isolated_run(secrets_of):
    (secrets_of / "tools" / "agent").write_text("#!/bin/sh\necho up > started\nsleep 60\n")
    agent = shell_run(secrets_of, ADAPTER)
    handle = shell_agent.start(agent, secrets_of / "work", f"{secrets_of}/tools/agent", isolate=True)
    deadline = time.time() + 60
    while not (secrets_of / "work" / "started").exists():
        assert time.time() < deadline
        time.sleep(0.05)
    token = json.loads((agent.state / handle / "agent.json").read_text())["run_token"]
    info = json.loads((agent.state / handle / "agent.json").read_text())
    found = processes.owned(token, processes.launch_start(info))
    count = len(found.fds)
    found.close()
    assert found.certain and count >= 2         # the adapter and what runs inside it
    assert agent.stop(handle) == "signalled"
    while agent.stop(handle, force=True) != "gone":
        assert time.time() < deadline
        time.sleep(0.05)
    assert agent.poll(handle) == "finished"


@needs_boundary
def test_an_isolated_check_reads_its_worktree_and_writes_its_output(secrets_of):
    (secrets_of / "work" / "file").write_text("content\n")
    runner = command_check.CommandCheck(state=secrets_of / "runs" / "checks", loaded=load(secrets_of, ADAPTER))
    command = f'cat file; cat {secrets_of}/private 2>/dev/null; echo "[$GH_TOKEN]"; echo done'
    runner.start("check", str(secrets_of / "work"), command, isolate=True)
    finished(runner, "check")
    assert runner.result("check") == {"exit": 0, "head": "", "tail": "content\n[]\ndone\n"}
    assert (secrets_of / "runs" / "checks" / "check" / "out.txt").read_text() == "content\n[]\ndone\n"


@needs_boundary
def test_an_isolated_program_gets_only_its_own_variables(secrets_of):
    runner = command_check.CommandCheck(state=secrets_of / "runs" / "checks", loaded=load(secrets_of, ADAPTER))
    runner.start_argv("argv", str(secrets_of / "work"), ["/bin/sh", "-c", 'echo "$OWN [$GH_TOKEN] [$LANG]"', "A=b"],
                      {"PATH": "/usr/bin:/bin", "OWN": "x", "GH_TOKEN": TOKEN}, isolate=True)
    finished(runner, "argv")
    assert runner.result("argv")["tail"] == "x [] []\n"


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """Every command and environment `Popen` and `run` get, instead of starting it."""
    seen = []

    class Done:
        returncode, stdout, stderr, pid = 0, "", "", 1

        def __init__(self, argv, env=None, **keys):
            seen.append((argv, env))

    monkeypatch.setattr(subprocess, "Popen", Done)
    monkeypatch.setattr(subprocess, "run", Done)
    monkeypatch.setattr(processes, "record_started", lambda *args: None)
    return seen


def waits(directory):
    """The first lines of every wrapper, as they were before the boundary (launch wait 30)."""
    return (f't=$(($(date +%s)+30)); until [ -e "${directory}/go" ]; do '
            '[ "$(date +%s)" -lt "$t" ] || exit 125; sleep 0.05; done; ')


def exits(directory, command):
    return (waits(directory) + f'rc=0; {command} || rc=$?; printf %s "$rc" > "${directory}/exit.tmp" && '
            f'mv "${directory}/exit.tmp" "${directory}/exit"')


def test_not_isolated_launches_are_unchanged(launched, monkeypatch, tmp_path):
    for name in ("PYTHONPATH", "AGENT_DIR", "RUN_DIR", "VATAGA_RUN", "TMPDIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    dropped = {"TEST_AFFECTED_QUEUE": "q", "TEST_AFFECTED_RESERVE_MIB": "1", "VATAGA_TEST_AFFECTED": "1", "VATAGA_HOOK_DATA": "{}"}
    for name, value in dropped.items():
        monkeypatch.setenv(name, value)
    agent = shell_agent.agent(tmp_path / "agents")
    shell_agent.start(agent, tmp_path, "go", handle="plain")
    shell_agent.start(agent, tmp_path, "go", handle="valued", env={"LIVE_VALUE": "synthetic-live-value"})
    runner = command_check.CommandCheck(state=tmp_path / "checks")
    runner.start("check", str(tmp_path), "true")
    runner.start_argv("argv", str(tmp_path), ["prog", "a"], {"OWN": "x"})

    def token(path):
        return json.loads(path.read_text())["run_token"]

    tmp = str(adapter_agent.tmp_of(state_root(), str(tmp_path)))
    plain, valued, checked = tmp_path / "agents" / "plain", tmp_path / "agents" / "valued", tmp_path / "checks" / "check"
    program = [sys.executable, str(shell_agent.FIXTURE), "run"]
    assert [argv for argv, _ in launched] == [
        ["sh", "-c", waits("AGENT_DIR") + 'exec "$@"', "sh", *program, str(plain)],
        ["sh", "-c", waits("AGENT_DIR") + 'exec "$@"', "sh", *program, str(valued)],
        ["sh", "-c", exits("RUN_DIR", 'sh -c "$1"'), "sh", "true"],
        ["sh", "-c", exits("RUN_DIR", '/usr/bin/env -u PWD -u OLDPWD -u SHLVL -u _ /usr/bin/nice -n 0 -- "$@"'), "sh", "prog", "a"]]
    assert not [name for _, env in launched for name in env if name in dropped]
    assert [env for _, env in launched] == [
        *[{**test_runs.inherited(os.environ), "TMPDIR": tmp, "PYTHONPATH": adapter_agent.pythonpath(), "AGENT_DIR": str(home), "VATAGA_RUN": token(home / "agent.json")}
          for home in (plain, valued)],
        {**test_runs.inherited(os.environ), "TMPDIR": tmp, "RUN_DIR": str(checked), "VATAGA_RUN": token(checked / "run.json")},
        {"OWN": "x", "RUN_DIR": str(tmp_path / "checks" / "argv")}]


def test_the_routing_agent_passes_isolate(monkeypatch, tmp_path):
    seen = []
    adapter = SimpleNamespace(start=lambda spec, handle, env, isolate: seen.append(isolate))
    monkeypatch.setattr(agents, "adapter_name", lambda *args: "a")
    routed = agents.RoutedAgent(SimpleNamespace())
    routed.built["a"] = adapter
    spec = SimpleNamespace(model="p:m")
    routed.start(spec)
    routed.start(spec, isolate=True)
    assert seen == [False, True]


# ---- the steps and the chat of a repository that needs the boundary
WORKER = {"worker": [("done", {})]}


def bounded(tmp_path, require="all", adapter="none", values=None):
    """The engine of `test_run` with these isolation settings; its agent and command runner note whether they got `isolate`."""
    world, agent, engine = test_run.build(tmp_path, WORKER)
    loaded = copy.copy(test_run.LOADED)
    loaded.values = {**loaded.values, **(values or {}), "isolation.require": (require, "test"), "isolation.adapter": (adapter, "test")}
    engine.loaded = loaded
    seen, start = [], agent.start

    def noted(*args, isolate=False, **keys):
        seen.append(isolate)
        return start(*args, **keys)
    agent.start = noted
    return world, agent, engine, seen


def starts(tmp_path):
    return [entry for entry in test_run.journal(tmp_path).read() if entry.get("handle") and entry.get("started")]


def test_a_required_role_waits_without_an_adapter(tmp_path):
    world, agent, engine, _ = bounded(tmp_path)
    chosen = []
    pick = engine.choose
    engine.choose = lambda *args, **keys: chosen.append(args) or pick(*args, **keys)
    outcome = test_run.drive(engine, 5)[-1]
    assert outcome.note == "isolation required for demo: isolation.adapter is none"
    assert agent.started == [] and chosen == [] and starts(tmp_path) == []


@pytest.mark.parametrize("require, adapter, recorded, isolate", [("shared", "bwrap", "none", False), ("all", "bwrap", "bwrap", True)])
def test_the_started_entry_of_a_role_names_the_boundary(tmp_path, monkeypatch, require, adapter, recorded, isolate):
    monkeypatch.setattr(isolation, "check", lambda loaded, worktree=None: None)
    world, agent, engine, seen = bounded(tmp_path, require, adapter)
    test_run.drive(engine, 5)
    assert [entry["isolation"] for entry in starts(tmp_path)] == [recorded] and seen == [isolate]


@needs_boundary
def test_a_credential_in_the_worktree_stops_the_role(tmp_path, world):   # noqa: F811
    loaded = load(world, ADAPTER)
    values = {key: value for key, value in loaded.values.items() if key.startswith("isolation.")}
    world, agent, engine, _ = bounded(tmp_path / "engine", "all", ADAPTER, values)
    test_run.drive(engine, 3)
    leaked = Path(engine.git.folder(None)) / "leak"
    leaked.write_text("synthetic-gh-token-0001\n")
    outcome = test_run.engine_step(engine)
    assert outcome.note == f"isolation required for demo: credential value in {leaked}"
    assert agent.started == []


class Runner:
    def __init__(self):
        self.started = []

    def start(self, handle, folder, command, isolate=False):
        self.started.append((command, isolate))


@pytest.mark.parametrize("action", [run.host_checks, run.setup_run])
@pytest.mark.parametrize("require, reason", [("shared", None), ("all", None), ("all", "no namespaces")])
def test_checks_and_setup_start_inside_the_boundary(tmp_path, monkeypatch, action, require, reason):
    monkeypatch.setattr(isolation, "check", lambda loaded, worktree=None: reason)
    monkeypatch.setattr(run, "workspace", lambda ctx: str(tmp_path))
    monkeypatch.setattr(run, "unbound", lambda *args: None)
    monkeypatch.setattr(run, "checks_from", lambda *args: "command")
    monkeypatch.setattr(run, "repository_value", lambda ctx, key: "true")
    monkeypatch.setattr(run, "marks", lambda *args: {})
    monkeypatch.setattr(run, "marks_token", lambda ctx: {})
    entries, runner = [], Runner()
    values = {"isolation.require": require, "isolation.adapter": "bwrap", "repositories.demo.check": "true"}
    ctx = SimpleNamespace(loaded=SimpleNamespace(value=lambda key, default=None: values.get(key, default)), branch="b",
                          engine=SimpleNamespace(repository="demo", command=runner, state=tmp_path), flow=SimpleNamespace(name="task"),
                          facts=SimpleNamespace(head="c0", commit="c0"), works=SimpleNamespace(exact_head=False),
                          journal=SimpleNamespace(append=entries.append),
                          git=SimpleNamespace(clean=lambda folder, keep: []))
    found = action(ctx, "step")
    if reason:
        assert found == run.Pending(f"isolation required for demo: {reason}")
        assert entries == [] and runner.started == []
    else:
        isolate = require == "all"
        assert [entry["isolation"] for entry in entries] == ["bwrap" if isolate else "none"]
        assert runner.started == [("true", isolate)]


def test_chat_of_a_required_repository_fails_without_an_adapter(tmp_path, monkeypatch):
    world, agent, engine, _ = bounded(tmp_path, "shared")
    test_run.drive(engine, 5)
    engine.loaded.values["isolation.require"] = ("all", "test")
    ran = []
    monkeypatch.setattr(chat, "turn", lambda *args, **keys: ran.append(args[5]) or ("hi", None))      # `turn(engine, model, session, folder, text, isolate, handle)`
    found = chat.send(engine, test_run.TASK, "hello")
    assert found["state"] == "failed" and found["error"] == "isolation required for demo: isolation.adapter is none"
    assert ran == []
    monkeypatch.setattr(isolation, "check", lambda loaded, worktree=None: None)
    assert chat.send(engine, test_run.TASK, "again")["state"] == "replied"
    assert ran == [True]


@pytest.mark.parametrize("name", agents.NAMES)
def test_an_adapter_built_from_the_settings_starts_isolated(launched, tmp_path, name):
    loaded = copy.copy(test_run.LOADED)
    loaded.values = {**loaded.values, "isolation.adapter": ("none", "test")}
    agent = agents.build(loaded, name, state=tmp_path / "agents")
    shell_agent.start(agent, tmp_path, "go", handle="plain", isolate=True)
    shell_agent.start(agent, tmp_path, "go", handle="valued", isolate=True, env={"LIVE_VALUE": "synthetic-live-value"})
    assert len(launched) == 2


# ---- values a start is given that are protected credentials
CREDENTIAL = "synthetic-credential-value-0006"


@pytest.fixture
def usable(monkeypatch):
    """A boundary that passes its check, with one protected credential."""
    monkeypatch.setattr(isolation, "check", lambda loaded, worktree=None: None)
    monkeypatch.setattr(isolation, "credential_values", lambda loaded: [CREDENTIAL])


@pytest.mark.parametrize("require, waits_for", [("all", True), ("shared", False)])
def test_a_role_is_not_given_a_credential_inside_the_boundary(tmp_path, monkeypatch, usable, require, waits_for):
    monkeypatch.setattr(run, "live_check_env", lambda ctx, role: {"LIVE_VALUE": f"Bearer {CREDENTIAL}"})
    world, agent, engine, _ = bounded(tmp_path, require, "bwrap")
    agent.start = lambda *args, **keys: agent.started.append(args)
    outcome = test_run.drive(engine, 5)[-1]
    if waits_for:
        assert outcome.note == "isolation required for demo: credential value in variable LIVE_VALUE"
        assert agent.started == [] and starts(tmp_path) == []
    else:
        assert agent.started


# ---- `command` nodes
class Argv(Runner):
    def start_argv(self, handle, folder, argv, env, given=None, isolate=False):
        self.started.append((argv, isolate))


def command_starts(engine):
    return [e for e in test_command_node.journal(engine) if e.get("started") == test_command_node.NODE and e.get("handle")]


def engine_of_commands(tmp_path, require, adapter, **kwargs):
    world, engine = test_command_node.command(tmp_path, ["prog"], **kwargs)
    engine.loaded.values = {**engine.loaded.values, "isolation.require": (require, "test"), "isolation.adapter": (adapter, "test")}
    engine.command = Argv()
    return engine


def test_a_required_command_node_waits_without_an_adapter(tmp_path):
    engine = engine_of_commands(tmp_path, "all", "none")
    outcome = run.step(engine, test_command_node.REF)
    assert outcome.note == f"isolation required for {test_command_node.REPOSITORY}: isolation.adapter is none"
    assert engine.command.started == [] and command_starts(engine) == []


@pytest.mark.parametrize("require, recorded, isolate", [("shared", "none", False), ("all", "bwrap", True)])
def test_a_command_node_starts_inside_the_boundary(tmp_path, usable, require, recorded, isolate):
    engine = engine_of_commands(tmp_path, require, "bwrap")
    run.step(engine, test_command_node.REF)
    assert engine.command.started == [(["prog"], isolate)]
    assert [entry["isolation"] for entry in command_starts(engine)] == [recorded]


@pytest.mark.parametrize("extra, argv, name", [('env = ["LIVE_VALUE"]\n', ["prog"], "LIVE_VALUE"),
                                               ('env = ["OWN_TOKEN"]\n', ["prog", "{env:OWN_TOKEN}"], "env:OWN_TOKEN"),
                                               ("", ["prog", "{file:given}"], "file:given")])
def test_a_command_node_is_not_given_a_credential_inside_the_boundary(tmp_path, monkeypatch, usable, extra, argv, name):
    monkeypatch.setenv("LIVE_VALUE", CREDENTIAL)
    monkeypatch.setenv("OWN_TOKEN", CREDENTIAL)         # a protected name: not in the environment, but in the command
    (tmp_path / "sp-7").mkdir(exist_ok=True)
    (tmp_path / "sp-7" / "given").write_text(CREDENTIAL)
    world, engine = test_command_node.command(tmp_path, argv, extra=extra)
    engine.loaded.values = {**engine.loaded.values, "isolation.require": ("all", "test"), "isolation.adapter": ("bwrap", "test")}
    engine.command = Argv()
    outcome = run.step(engine, test_command_node.REF)
    assert outcome.note == f"isolation required for {test_command_node.REPOSITORY}: credential value in variable {name}"
    assert engine.command.started == [] and command_starts(engine) == []


@needs_boundary
def test_an_interpreter_behind_a_symlinked_folder_starts_inside_the_boundary(secrets_of, monkeypatch):
    """A virtualenv python that reaches its base through a linked folder (uv: `cpython-3.11-… -> cpython-3.11.18-…`)."""
    from tests.agents.specs import spec as base_spec
    from tests.engine.test_adapter_agent import FAKE
    from tests.engine.test_isolation_check import SYSTEM, REPOSITORY
    base = Path(os.path.realpath(sys.base_prefix))
    if any(str(base).startswith(folder + "/") for folder in SYSTEM) or str(secrets_of).startswith(tuple(SYSTEM)):
        pytest.skip("the base installation is inside SYSTEM, which the boundary shows whole")
    link = secrets_of / "linked-base"
    link.symlink_to(base)                      # the link name leads to the installation; the files inside are not links
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    venv = secrets_of / "python-env"
    subprocess.run([str(link / "bin" / f"python{version}"), "-m", "venv", "--without-pip", str(venv)], check=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(secrets_of), "TMPDIR": str(secrets_of)})
    interpreter = venv / "bin" / "python"
    assert os.readlink(venv / "bin" / f"python{version}") == str(link / "bin" / f"python{version}")
    dependencies = next(path for path in sys.path if (Path(path) / "jsonschema").is_dir())
    (next((venv / "lib").glob("python*/site-packages")) / "test-dependencies.pth").write_text(dependencies + "\n")
    monkeypatch.setattr(sys, "executable", str(interpreter))     # `program_paths` follows the engine's own interpreter
    program = f'[agents.claude]\nprogram = [{json.dumps(str(interpreter))}, {json.dumps(str(FAKE))}]\n'
    loaded = load(secrets_of, ADAPTER, REPOSITORY + program,
                  expose=[*SYSTEM, str(venv), dependencies, str(secrets_of / "tools"), str(FAKE.parent), "~/shown", "~/state"])
    agent = adapter_agent.AdapterAgent(loaded, "claude", secrets_of / "runs" / "agents")
    handle = agent.start(base_spec(folder=str(secrets_of / "work"), prompt="done", hooks=(), endpoint=None, tools=(),
                                   mcp_servers={}), isolate=True)
    finished(agent, handle)
    done = agent.result(handle)
    assert done["verdict"] == "done", done
