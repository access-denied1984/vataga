"""A stdio MCP server with one tool, `echo`: the fixture of the per-run MCP server tests (newline-delimited JSON-RPC).

    python mcp_echo.py [--log FILE]

`--log` appends the server's argv and every method it is asked, so a test sees that the client started it.
"""
import json
import sys

TOOL = {"name": "echo", "description": "Echoes its text.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}


def main(argv):
    log = argv[argv.index("--log") + 1] if "--log" in argv else None

    def note(text):
        if log:
            with open(log, "a") as out:
                out.write(text + "\n")
    note("argv " + json.dumps(argv))
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        method, identifier = message.get("method"), message.get("id")
        note("method " + str(method))
        if identifier is None:
            continue
        if method == "initialize":
            result = {"protocolVersion": message["params"].get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                      "serverInfo": {"name": "mcp_echo", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [TOOL]}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": message["params"]["arguments"].get("text", "")}]}
        else:
            result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
