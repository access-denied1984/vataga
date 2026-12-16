"""The shapes of a pool's limit windows (`Window`, `Windows`, `Credits`) and the Codex model list.

The windows themselves are read by the client's adapter (`adapter_limits.py`), not parsed from text here.
"""
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Window:
    used_pct: int
    resets_at: datetime | None


@dataclass(frozen=True)
class Credits:
    """What `account/rateLimits/read` says about the plan and the paid credits behind it."""
    ordinary_allowed: bool = True        # false: the plan's windows are used and ordinary usage is over
    reached_type: str | None = None      # `rateLimitReachedType`: which limit was reached, if any
    spend_control_reached: bool = False  # the account's spend cap is reached: no credits may be drawn
    has_credits: bool = False

    @property
    def out_of_plan(self):
        return not self.ordinary_allowed or bool(self.reached_type)


class Windows(tuple):
    """(five_hour, week) of a pool, with what a provider adds: Codex's `credits` state, and the pool's `policy`
    (`credits` setting, "deny" | "allow") that decides whether a pool past its plan may go on."""

    def __new__(cls, five_hour, week, credits=None, policy="deny"):
        self = super().__new__(cls, (five_hour, week))
        self.credits, self.policy = credits, policy
        return self

    def under(self, policy):
        return Windows(*self, credits=self.credits, policy=policy)


def _codex_rpc(binary, requests, timeout=30):
    """Results of `codex app-server` JSON-RPC requests [(method, params)], in order."""
    proc = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    stdin, stdout = proc.stdin, proc.stdout
    assert stdin is not None and stdout is not None

    def send(message):
        stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        stdin.flush()

    def reply(request_id):
        for line in stdout:
            message = json.loads(line)
            if message.get("id") == request_id:
                if "error" in message:
                    raise UsageError(f"codex app-server: {message['error']}")
                return message.get("result") or {}
        raise UsageError("codex app-server closed before replying")

    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "vataga", "version": "0"}}})
        reply(1)
        send({"method": "initialized"})
        results = []
        for number, (method, params) in enumerate(requests, start=2):
            send({"id": number, "method": method, **({"params": params} if params is not None else {})})
            results.append(reply(number))
        return results
    finally:
        proc.kill()
        proc.wait(timeout=timeout)
        stdin.close()
        stdout.close()


def codex_models(binary="codex", timeout=30):
    """Model ids the Codex account may use, e.g. `gpt-6.1-terra`."""
    [result] = _codex_rpc(binary, [("model/list", {})], timeout)
    return [m.get("id") or m.get("model") for m in result.get("data") or result.get("models") or []]
