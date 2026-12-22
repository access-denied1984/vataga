"""A client of the Hermes gateway's WebSocket (JSON-RPC 2.0 text frames): `connect(profile) -> Gateway`.

A profile's gateway is found, and started when none runs, with Hermes's own `gateway attach` command, which prints the
WebSocket URL and a single-use ticket (`tests/agents/data/hermes_recorded.txt`). Requests are answered by id; every frame
that is a notification (`{"method": "event", "params": {...}}`) goes to the event queue.
"""
import json
import os
import queue
import subprocess
import threading
from pathlib import Path

PROTOCOL = "hermes-gateway-v1"
TICKET_PREFIX = "hermes-gateway-ticket."
SCRUBBED = ("VATAGA_RUN", "AGENT_DIR", "TMPDIR")
MAX_FRAME = 8 * 1024 * 1024


class GatewayError(Exception):
    pass


class GatewayRefusal(GatewayError):
    pass


def attach_argv(binary: str, profile: str | None, start: bool, timeout: int) -> list[str]:
    argv = [binary, *(["-p", profile] if profile else []), "gateway", "attach", "--json"]
    return [*argv, "--start", "--timeout", str(timeout)] if start else argv


def _attach(binary: str, profile: str | None, start: bool, timeout: int, env: dict) -> dict:
    # a gateway started from here must not inherit the run's variables, and lives in the home, not in the run's folder
    clean = {k: v for k, v in env.items() if k not in SCRUBBED}
    try:
        done = subprocess.run(attach_argv(binary, profile, start, timeout), capture_output=True, text=True, env=clean,
                              cwd=str(Path.home()), timeout=timeout + 30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GatewayError(f"hermes gateway attach failed: {error}") from None
    try:
        found = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
    except ValueError:
        found = {}
    if done.returncode != 0 or not isinstance(found, dict) or not found.get("url") or not found.get("ticket"):
        reason = found.get("message") if isinstance(found, dict) else None
        raise GatewayError(reason or (done.stderr.strip()[-300:] or f"hermes gateway attach exited {done.returncode}"))
    return found


class Gateway:
    def __init__(self, websocket):
        self.ws = websocket
        self.events_queue: queue.Queue = queue.Queue()
        self.waiting: dict[int, queue.Queue] = {}
        self.number = 0
        self.lock = threading.Lock()
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for raw in self.ws:
                try:
                    frame = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(frame, dict):
                    continue
                if "method" not in frame and frame.get("id") in self.waiting:
                    self.waiting[frame["id"]].put(frame)
                elif frame.get("method") == "event" and isinstance(frame.get("params"), dict):
                    self.events_queue.put(frame["params"])
        except Exception:
            pass
        finally:
            self.closed.set()
            self.events_queue.put(None)
            for box in list(self.waiting.values()):
                box.put(None)

    def call(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        """The result of one request; `GatewayError` for an error answer, a closed socket or no answer in time."""
        with self.lock:
            self.number += 1
            wanted = self.number
            box: queue.Queue = queue.Queue()
            self.waiting[wanted] = box
            try:
                self.ws.send(json.dumps({"jsonrpc": "2.0", "id": wanted, "method": method, "params": params or {}}))
            except Exception as error:
                self.waiting.pop(wanted, None)
                raise GatewayError(f"{method}: the gateway closed ({error})") from None
        try:
            frame = box.get(timeout=timeout)
        except queue.Empty:
            raise GatewayError(f"{method}: no answer in {timeout}s") from None
        finally:
            self.waiting.pop(wanted, None)
        if frame is None:
            raise GatewayError(f"{method}: the gateway closed")
        if "error" in frame:
            error = frame["error"]
            detail = error.get("data") if isinstance(error, dict) else None
            raise GatewayRefusal(f"{method}: {error.get('message') if isinstance(error, dict) else error}"
                               + (f" {json.dumps(detail)[:300]}" if detail else ""))
        result = frame.get("result")
        return result if isinstance(result, dict) else {}

    def next(self, timeout: float = 0.2):
        """The next event (`params` of an `event` notification), `False` when none came in time, `None` when the gateway is gone."""
        try:
            return self.events_queue.get(timeout=timeout)
        except queue.Empty:
            return False

    def events(self):
        """Every event until the gateway closes."""
        while (event := self.next(1.0)) is not None:
            if event is not False:
                yield event

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


def connect(profile: str | None, binary: str = "hermes", env: dict | None = None, timeout: int = 60) -> Gateway:
    """The gateway serving `profile`; started with Hermes's own command when none is running."""
    from websockets.sync.client import connect as dial
    env = dict(os.environ if env is None else env)
    try:
        found = _attach(binary, profile, False, timeout, env)
    except GatewayError:
        found = _attach(binary, profile, True, timeout, env)
    try:
        ws = dial(found["url"], subprotocols=[PROTOCOL, TICKET_PREFIX + found["ticket"]], open_timeout=10, max_size=MAX_FRAME, proxy=None,
                  ping_interval=None)
    except Exception as error:
        raise GatewayError(f"the gateway at {found['url']} cannot be dialed: {error}") from None
    ws.__enter__()      # `Gateway.close` ends it; websockets 17 warns about a connection that was never entered
    if ws.subprotocol != PROTOCOL:
        ws.close()
        raise GatewayError("the gateway speaks another protocol")
    return Gateway(ws)
