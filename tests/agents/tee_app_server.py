#!/usr/bin/env python3
"""Stands in for `codex` while a case is recorded: runs the real `codex app-server` and appends every line that crosses
stdio to `$TEE_LOG` as `["client", message]` or `["server", message]`."""
import json
import os
import subprocess
import sys
import threading

LOG = os.environ["TEE_LOG"]
lock = threading.Lock()


def note(who: str, line: str) -> None:
    try:
        message = json.loads(line)
    except ValueError:
        return
    with lock, open(LOG, "a") as out:
        out.write(json.dumps([who, message]) + "\n")


def pump(source, sink, who: str) -> None:
    for line in source:
        note(who, line)
        sink.write(line)
        sink.flush()
    sink.close()


def main() -> None:
    proc = subprocess.Popen([os.environ.get("REAL_CODEX", "codex"), *sys.argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    out = threading.Thread(target=pump, args=(proc.stdout, sys.stdout, "server"))
    out.start()
    pump(sys.stdin, proc.stdin, "client")
    out.join()
    proc.wait()


if __name__ == "__main__":
    main()
