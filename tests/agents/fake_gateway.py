#!/usr/bin/env python3
"""Stands in for Hermes: a WebSocket gateway that replays tests/agents/data/hermes_<case>.jsonl, and the `hermes` command.

`FakeGateway(entries)` serves the recording (`["client"|"server", frame]`): the server's frames are sent up to the next client frame
of the recording; a client frame of another method than the recorded one closes the connection and is kept in `problem`. Ids of the
client's requests are mapped onto the recorded ones in the server's answers. `seen` is every frame the client sent. `before` maps an
event type to a function run before the first such event is sent (the plugin's calls of a real run happen there); `at` maps a client
method to a function run when it arrives. `cut` names an event type at which the connection is closed instead.

Run as a program it is the `hermes` command: `--version`, `config get`, and `gateway attach`, which answers with `$FAKE_URL`. It
appends `{"argv", "cwd", "env"}` to `$FAKE_LOG` (the env keys named by `$FAKE_ENV`). With `$FAKE_STOPPED` a plain attach fails, as
when no gateway runs.
"""
import json
import os
import sys
import threading


class FakeGateway:
    def __init__(self, entries, before=None, at=None, cut=None):
        self.entries, self.before, self.at, self.cut = entries, dict(before or {}), dict(at or {}), cut
        self.seen: list = []
        self.problem: str | None = None

    def _serve(self, socket) -> None:
        from websockets.exceptions import ConnectionClosed
        ids: dict = {}
        position = 0

        def send() -> bool:
            nonlocal position
            while position < len(self.entries) and self.entries[position][0] == "server":
                frame = self.entries[position][1]
                position += 1
                kind = (frame.get("params") or {}).get("type")
                if kind is not None and kind == self.cut:
                    return False
                if function := self.before.pop(kind, None):
                    function()
                if "id" in frame and "method" not in frame:
                    frame = {**frame, "id": ids.get(frame["id"], frame["id"])}
                socket.send(json.dumps(frame))
            return True

        try:
            if not send():
                return
            for raw in socket:
                frame = json.loads(raw)
                self.seen.append(frame)
                recorded = self.entries[position][1] if position < len(self.entries) else {}
                if recorded.get("method") != frame["method"]:
                    self.problem = f"unexpected {frame['method']}; recorded {recorded.get('method')}"
                    return
                if function := self.at.get(frame["method"]):
                    function()
                ids[recorded["id"]] = frame["id"]
                position += 1
                if not send():
                    return
        except ConnectionClosed:
            pass

    def __enter__(self):
        from websockets.sync.server import serve
        self.server = serve(self._serve, "127.0.0.1", 0, subprotocols=["hermes-gateway-v1"],
                            select_subprotocol=lambda *_: "hermes-gateway-v1")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"ws://127.0.0.1:{self.server.socket.getsockname()[1]}"
        return self

    def __exit__(self, *_):
        self.server.shutdown()


def main(argv: list[str]) -> int:
    with open(os.environ["FAKE_LOG"], "a") as log:
        env = {k: os.environ.get(k) for k in os.environ.get("FAKE_ENV", "").split(",") if k}
        log.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "env": env}) + "\n")
    if argv[:1] == ["-p"]:
        argv = argv[2:]
    if argv == ["--version"]:
        print("Hermes Agent v1.0.4 (2026.9.24) · stable")
    elif argv[:2] == ["config", "get"]:
        if not os.environ.get("FAKE_HOOK_TIMEOUT"):
            print("Config key not set", file=sys.stderr)
            return 1
        print(os.environ["FAKE_HOOK_TIMEOUT"])
    elif argv[:2] == ["gateway", "attach"]:
        if os.environ.get("FAKE_STOPPED") and "--start" not in argv:
            print(json.dumps({"message": "gateway stopped"}))
            return 5
        print(json.dumps({"url": os.environ["FAKE_URL"], "ticket": "synthetic-ticket"}))
    else:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
