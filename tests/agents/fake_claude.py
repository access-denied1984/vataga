"""A fake `claude` binary: replays a recording of `tests/agents/data/claude_*.jsonl` over the stream-json host protocol.

    FAKE_CLAUDE_SCRIPT=<recording>  FAKE_CLAUDE_LOG=<file>  python fake_claude.py <claude arguments>

The recording is a list of `to` (host → client) and `from` (client → host) lines. The fake waits for the next `to` line's
kind (message type and request subtype) on stdin, then prints the `from` lines that follow it until the next `to` line. A
`control_response` it prints carries the `request_id` of the request it answers; every line it receives is appended to
`FAKE_CLAUDE_LOG` with the argv and `CLAUDE_CONFIG_DIR`, so a test can assert what the host sent. A SIGTERM ends it at once.
`-p /usage` prints the recorded `describe` answer, or `FAKE_CLAUDE_USAGE=<recording>`. `FAKE_CLAUDE_HANG=1`: after the last line it keeps running (a client that ignores a stop).
"""
import json
import os
import sys
import time


def kind(message: dict) -> tuple:
    request = message.get("request") or {}
    response = message.get("response") or {}
    return message.get("type"), request.get("subtype"), response.get("subtype")


def segments(lines: list[dict]) -> list[tuple[dict | None, list[dict]]]:
    """`[(expected host message or None, [client messages that follow])]`."""
    out: list[tuple[dict | None, list[dict]]] = [(None, [])]
    for line in lines:
        if line["dir"] == "to":
            out.append((line["msg"], []))
        else:
            out[-1][1].append(line["msg"])
    return out


def describe() -> int:
    """`claude -p /usage ...` (the adapter's `describe`): the recorded answer, no stdin."""
    path = os.environ.get("FAKE_CLAUDE_USAGE") or os.path.join(os.path.dirname(__file__), "data", "claude_describe.jsonl")
    for text in open(path):
        line = json.loads(text)
        if line.get("dir") == "from":
            print(json.dumps(line["msg"]), flush=True)
    return 0


def main() -> int:
    lines = [json.loads(text) for text in open(os.environ["FAKE_CLAUDE_SCRIPT"]) if text.strip()]
    lines = [line for line in lines if "meta" not in line]
    log = open(os.environ["FAKE_CLAUDE_LOG"], "a") if os.environ.get("FAKE_CLAUDE_LOG") else None

    def note(entry):
        if log:
            log.write(json.dumps(entry) + "\n")
            log.flush()
    note({"argv": sys.argv[1:], "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"), "cwd": os.getcwd(), "env": dict(os.environ)})
    if "/usage" in sys.argv:
        return describe()
    plan = segments(lines)
    last_request = None
    for expected, answers in plan:
        if expected is not None:
            while True:
                text = sys.stdin.readline()
                if not text:
                    return 0
                received = json.loads(text)
                note({"received": received})
                if kind(received) == kind(expected):
                    break
            last_request = received
        for message in answers:
            if message.get("type") == "control_response" and (last_request or {}).get("type") == "control_request":
                message = json.loads(json.dumps(message))
                message["response"]["request_id"] = last_request["request_id"]
            print(json.dumps(message), flush=True)
    note({"finished": True})
    if not any(line["msg"].get("type") == "result" for line in lines if line["dir"] == "from"):
        return 0            # a client that dies mid-turn
    while os.environ.get("FAKE_CLAUDE_HANG"):
        time.sleep(0.2)
    # the real client keeps reading user messages after a result: later `to` lines the script lacks are ignored
    for text in sys.stdin:
        note({"received": json.loads(text)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
