"""`AdapterAgent` over fixtures/adapter_sh.py: a run is a shell script, so a test can shape its process tree and its files."""
import copy
import time
from pathlib import Path

from tests.agents.specs import spec
from vataga import shipped
from vataga.engine import adapter_agent, settings

FIXTURE = Path(__file__).parent / "fixtures" / "adapter_sh.py"


def agent(state, loaded=None, program=FIXTURE, clock=time.time, extra="", name="claude"):
    """The port over the shell program on `state`. `loaded`: settings whose `agents.<name>.program` is replaced; `extra`: the
    machine settings of new ones."""
    words = ["{python}", str(program)]
    if loaded is None:
        loaded = settings.load(None, Path(state).parent / "shell.toml", extra, shipped=shipped.DIR)
    loaded = copy.copy(loaded)
    loaded.values = {**loaded.values, f"agents.{name}.program": (words, "test")}
    return adapter_agent.AdapterAgent(loaded, name, Path(state), clock=clock)


def start(found, folder, script, handle=None, env=None, isolate=False, tool_env=None):
    made = spec(folder=str(folder), prompt=script, tools=(), hooks=(), mcp_servers={}, endpoint=None, tool_env=tool_env or {})
    return found.start(made, handle, env, isolate)
