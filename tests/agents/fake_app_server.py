#!/usr/bin/env python3
"""Stands in for `codex app-server`: replays a recording of tests/agents/data/codex_<case>.jsonl.

`$FAKE_CASE` is the recording (`["client"|"server", message]` per line), `$FAKE_LOG` the file where every line the client sends is
appended (after one line `{"argv": [...], "env": {...}}`, the env keys named by `$FAKE_ENV`). The server's messages are sent up to the
next client message of the recording; a client message of another kind (request method, notification, response) than the recorded one
ends the replay with exit 3. Ids of the client's requests are mapped onto the recorded ones in the server's responses.
"""
import json
import os
import sys


def shape(message: dict):
    if "method" in message:
        return ("request" if "id" in message else "notification", message["method"])
    return ("response",)


def main() -> int:
    entries = [json.loads(line) for line in open(os.environ["FAKE_CASE"]) if line.strip()]
    log = open(os.environ["FAKE_LOG"], "a")
    log.write(json.dumps({"argv": sys.argv, "env": {k: os.environ.get(k) for k in os.environ.get("FAKE_ENV", "").split(",") if k}}) + "\n")
    log.flush()
    ids: dict = {}
    position = 0

    def serve() -> None:
        nonlocal position
        while position < len(entries) and entries[position][0] == "server":
            message = entries[position][1]
            position += 1
            if "id" in message and "method" not in message:
                message = {**message, "id": ids.get(message["id"], message["id"])}
            print(json.dumps(message), flush=True)

    serve()
    for line in sys.stdin:
        message = json.loads(line)
        log.write(line if line.endswith("\n") else line + "\n")
        log.flush()
        if position >= len(entries) or entries[position][0] != "client" or shape(entries[position][1]) != shape(message):
            expected = entries[position] if position < len(entries) else None
            print(f"unexpected {shape(message)}; recorded {expected and (expected[0], shape(expected[1]))}", file=sys.stderr)
            return 3
        if "method" in message and "id" in message:
            ids[entries[position][1]["id"]] = message["id"]
        position += 1
        serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
