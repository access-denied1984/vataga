"""The command line every adapter program shares (C3): `run <home>`, `describe <client-json>`, `limits <client-json>`.

An adapter's `__main__` is `raise SystemExit(cli.main(sys.modules[__name__], sys.argv[1:]))`. Its client module provides
`run(home, spec, secrets) -> outcome`, `describe(client) -> dict`, `limits(client) -> dict` and `interrupt()`.
"""
import dataclasses
import importlib.util
import json
import os
import signal
import sys
from pathlib import Path

REQUIRED = ("jsonschema", "websockets")       # the packages an adapter needs besides the standard library, unless its module says `REQUIRES`


def missing(client_module=None) -> str | None:
    """The reason when the interpreter lacks a required package, naming it and the interpreter."""
    for name in getattr(client_module, "REQUIRES", REQUIRED):
        if importlib.util.find_spec(name) is None:
            return f"the engine's interpreter lacks {name} ({sys.executable})"
    return None


def _payload(stream) -> dict:
    try:
        value = json.loads(stream.read() or "{}")
    except ValueError:
        return {"hidden": [], "secret_env": {}}
    return value if isinstance(value, dict) else {"hidden": [], "secret_env": {}}


def _client(text: str) -> dict:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("the client argument is not a JSON object")
    return value


def secrets_file(env: dict[str, str]) -> str:
    """The path of a `NAME=value` line for each of `env`, held in the memory of this process: nothing is written to disk. The
    processes of the same user read it while this process lives."""
    descriptor = os.memfd_create("secrets")     # left open: the path lives as long as the descriptor
    data = "".join(f"{name}={value}\n" for name, value in env.items()).encode()
    while data:
        data = data[os.write(descriptor, data):]
    # the pid as the mounted /proc numbers it, which `os.getpid` need not be inside a boundary
    return f"/proc/{os.readlink('/proc/self')}/fd/{descriptor}"


def _with_secrets_file(spec, env: dict[str, str]):
    """`spec` with `{secrets_file}` in the words of its MCP servers replaced by `secrets_file(env)`, made only when one names it."""
    from . import protocol
    words = [word for server in spec.mcp_servers.values() for word in (server.command, *server.args)]
    if not any("{secrets_file}" in word for word in words):
        return spec
    path = secrets_file(env)

    def filled(word):
        return word.replace("{secrets_file}", path)
    return dataclasses.replace(spec, mcp_servers={key: protocol.McpServer(filled(server.command), tuple(map(filled, server.args)))
                                                  for key, server in spec.mcp_servers.items()})


def main(client_module, argv: list[str], stdin=None, stdout=None, stderr=None) -> int:
    stdin, stdout, stderr = stdin or sys.stdin, stdout or sys.stdout, stderr or sys.stderr
    if len(argv) != 2 or argv[0] not in ("run", "describe", "limits"):
        print("usage: <adapter> run <home> | describe <client-json> | limits <client-json>", file=stderr)
        return 2
    command, argument = argv
    if command == "run":
        return _run(client_module, Path(argument), stdin, stderr)
    reason = missing(client_module)
    if reason:
        print(reason, file=stderr)
        return 1
    try:
        answer = getattr(client_module, command)(_client(argument))
        json.dump(answer, stdout)
        stdout.write("\n")
        return 0
    except Exception as error:      # the reason is the program's stderr
        print(f"{command} failed: {error}", file=stderr)
        return 1


def _run(client_module, home: Path, stdin, stderr) -> int:
    """`run`: the outcome is written before `exit`, which holds the code of the run; a death without `exit` is a killed adapter."""
    from . import protocol
    code = 1
    try:
        if reason := missing(client_module):
            raise RuntimeError(reason)
        secrets = _payload(stdin)
        values = [*secrets.get("hidden", []), *secrets.get("secret_env", {}).values()]
        protocol.hide(values)
        spec = _with_secrets_file(protocol.read_run(home), secrets.get("secret_env", {}))
        signal.signal(signal.SIGTERM, lambda *_: client_module.interrupt())
        protocol.write_outcome(home, client_module.run(home, spec, secrets))
        code = 0
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
    except Exception as error:
        print(f"run failed: {error}", file=stderr)
    finally:
        _exit(home, code)
    return code


def _exit(home: Path, code: int) -> None:
    path = home / "exit"
    temporary = home / "exit.tmp"
    temporary.write_text(str(code))
    temporary.replace(path)
