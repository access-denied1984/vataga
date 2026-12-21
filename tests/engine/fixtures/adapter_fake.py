"""A fake adapter program for the tests of `AdapterAgent`: the scenario is a word of `spec.prompt`
(`done`, `hang`, `die`, `ignore-term`, `secret`). Every secret in it is synthetic."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from vataga.agents import cli, protocol

REQUIRES = ("jsonschema",)
stopped = threading.Event()
scenario = []


def interrupt():
    (Path(os.environ["AGENT_DIR"]) / "term").write_text("received")
    if scenario[0] != "ignore-term":
        stopped.set()


def describe(client):
    return {"protocol": 1, "capabilities": {"isolates": False, "endpoint": False, "mcp": bool(os.environ.get("FAKE_MCP")), "usage": False, "limits": False, "events": []},
            "skills": [], "plugin": None, "hook_timeout": None, "version": "fake"}


def run(home, spec, secrets):
    home = Path(home)
    seen = {"env": {k: os.environ.get(k) for k in ("TMPDIR", "PYTHONPATH", "AGENT_DIR", "VATAGA_RUN")}, "secret_names": sorted(secrets["secret_env"]),
            "outside": os.path.exists(spec.tool_env.get("OUTSIDE", "/nonexistent"))}
    seen["mcp_servers"] = {name: {"command": server.command, "args": list(server.args)} for name, server in spec.mcp_servers.items()}
    for word in (word for server in spec.mcp_servers.values() for word in server.args):
        if word.startswith("/proc/"):       # read by another process, as the client's MCP server reads it
            seen["secrets_file"] = subprocess.run(["cat", word], capture_output=True, text=True, check=True).stdout
    (home / "seen.json").write_text(json.dumps(seen))
    protocol.append_event(home, {"type": "message", "text": "start " + " ".join(secrets["secret_env"].values())})
    word = spec.prompt.split()[0]
    scenario.append(word)
    if word == "die":
        print("boom: the fake adapter died", file=sys.stderr)
        raise SystemExit(3)
    if word == "secret":
        value = next(iter(secrets["secret_env"].values()))
        return {"verdict": "done", "data": {"echo": value}, "session": f"s-{value}", "usage": None}
    if word in ("hang", "ignore-term"):
        if word == "ignore-term":
            child = subprocess.Popen(["sleep", "60"])
            (home / "child.pid").write_text(str(child.pid))
        (home / "ready").write_text("1")
        while not stopped.is_set():
            time.sleep(0.05)
        return {"verdict": "stopped", "data": {}, "session": None, "usage": None}
    return {"verdict": "done", "data": {"words": spec.prompt}, "session": "s1",
            "usage": {"input": 1, "output": 2, "cache_read": 0, "cache_write": 0, "reasoning": 0}}


if __name__ == "__main__":
    raise SystemExit(cli.main(sys.modules[__name__], sys.argv[1:]))
