"""The tools a role may be given besides its model (`roles.<r>.tools`, `live_check.surfaces.<f>.tools`)."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

TOOLS: dict[str, str] = {"browser": "drives a web browser"}     # name -> description; the only code-side list

FILE = "tools.json"      # <state>/tools.json: {"<adapter>/<tool>": {"ready": bool, "at": float}}


def needed(loaded, role: str, surfaces: list[str], repository: str) -> list[str]:
    """The tools of `roles.<role>.tools` and of the named surfaces of `repository`, sorted, each once."""
    found = set(loaded.value(f"roles.{role}.tools", []))
    for surface in surfaces:
        found.update(loaded.repository_value(repository, f"live_check.surfaces.{surface}.tools") or [])
    return sorted(found)


def configured(loaded) -> list[tuple[str, str]]:
    """Every `(adapter, tool)` the settings give an `agents.<a>.tools.<t>` table."""
    found = []
    for path in loaded.values:
        parts = loaded.segments[path]
        if len(parts) == 5 and parts[0] == "agents" and parts[2] == "tools" and (parts[1], parts[3]) not in found:
            found.append((parts[1], parts[3]))
    return found


def server(loaded, adapter: str, tool: str) -> list[str]:
    """The argv of the MCP server of `tool` for `adapter` (`agents.<a>.tools.<t>.server`), the words `{folder}` etc. not replaced; empty: none."""
    return list(loaded.value(f"agents.{adapter}.tools.{tool}.server", []))


def servers(loaded, adapter: str, tools) -> dict[str, list[str]]:
    """`{"vataga_<tool>": argv}` of each of `tools` that has a server for `adapter`: the name the client lists the server under."""
    return {f"vataga_{tool}": words for tool in tools if (words := server(loaded, adapter, tool))}


def install(loaded, adapter: str, tool: str) -> str:
    return loaded.value(f"agents.{adapter}.tools.{tool}.install", "")


def _answers(state: Path) -> dict:
    try:
        found = json.loads((Path(state) / FILE).read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def ready(loaded, adapter: str, tool: str, now: float, state: Path) -> bool:
    """True when the tool's `check` exits 0; an answer younger than `tools.check_ttl` seconds in `<state>/tools.json` is reused."""
    key = f"{adapter}/{tool}"
    answers = _answers(state)
    kept = answers.get(key)
    if isinstance(kept, dict) and isinstance(kept.get("at"), (int, float)) and 0 <= now - kept["at"] < loaded.value("tools.check_ttl"):
        return bool(kept.get("ready"))
    command = loaded.value(f"agents.{adapter}.tools.{tool}.check")
    try:
        found = False
        if command:
            proc = subprocess.Popen([sys.executable if word == "{python}" else word for word in shlex.split(command)], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                found = proc.wait(timeout=loaded.value("tools.check_timeout")) == 0
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    except (subprocess.TimeoutExpired, OSError, ValueError):
        found = False
    answers[key] = {"ready": found, "at": now}
    Path(state).mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=state, delete=False) as out:
        json.dump(answers, out)
    os.replace(out.name, Path(state) / FILE)
    return found


def lacking(loaded, tools: list[str], now: float, state: Path) -> Callable[[str], str | None]:
    """`lacks(model)`: `no tool <t>` for the first tool the model's adapter has no entry for or has not ready, else None."""
    from . import agents

    def lacks(model):
        adapter = agents.adapter_name(loaded, model.partition(":")[0])
        for tool in tools:
            if not server(loaded, adapter, tool) or not ready(loaded, adapter, tool, now, state):
                return f"no tool {tool}"
        return None
    return lacks


def pick(engine, role: str, tools: list[str], now: float, task=None, demote=()) -> str:
    """`ok` when the role has a model with the tools, `no tool` when every model is out for a missing tool or a ban, else `closed`. `task` (`choice_facts.TaskFacts`) is passed
    to the choice when it is for a task, as the role step passes it, with `demote`."""
    from . import journal, providers
    state = Path(engine.state) if engine.state is not None else journal.state_root()
    chosen = engine.choose(role, engine.loaded, engine.now(), lacks=lacking(engine.loaded, tools, now, state), **({"task": task} if task is not None else {}), demote=demote)
    if not isinstance(chosen, providers.Wait):
        return "ok"
    reasons = [reason.partition(": ")[2] for reason in chosen.reasons]
    return "no tool" if reasons and all(reason == "banned" or reason.startswith("no tool ") for reason in reasons) else "closed"
