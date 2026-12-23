"""What an account may ask of its source, and what a refusal says (`docs/adr/0016-a-source-reads-within-its-budget.md` decisions 3 and 7).
Nothing here reads or writes."""
import email.utils
from dataclasses import dataclass
from datetime import datetime

KINDS = ("write", "read")
REFUSED_FOR = 60        # seconds an account is busy when a refusal names no time


class RateLimited(BaseException):
    """The account of `source` takes no request until `until` (epoch seconds): it was refused for the rate, or its budget is full. A
    `BaseException`, so that no `except Exception` around a port call swallows it."""

    def __init__(self, source: str, until: float):
        super().__init__(source, until)
        self.source, self.until = source, until


@dataclass(frozen=True)
class Budget:
    """At most `requests` requests in any `window` seconds; a read is sent only while more than `writes_reserve` of them are free."""
    requests: int
    window: int
    writes_reserve: int = 0

    def room(self, spent: list[float], kind: str, now: float) -> float:
        """0 when a request of `kind` may go now, else the time it may: when enough of the requests spent in the window have left it."""
        if kind not in KINDS:
            raise ValueError(f"a request is one of {', '.join(KINDS)}, not {kind!r}")
        live = sorted(at for at in spent if at > now - self.window)
        needed = 1 if kind == "write" else min(self.writes_reserve + 1, self.requests)
        short = needed - (self.requests - len(live))
        return 0.0 if short <= 0 else live[short - 1] + self.window


def account_of(adapter: str, host: str, credentials: str) -> str:
    """The account a request is spent from: `<adapter>:<host>:<credentials' name>`, or `<plugin>:<its account name>` where there is no host.
    No secret is in it."""
    return f"{adapter}:{host}:{credentials}" if host else f"{adapter}:{credentials}"


def source_of(account: str) -> str:
    """The adapter an account belongs to."""
    return account.partition(":")[0]


def until_of(status: int, headers: dict, now: float) -> float:
    """When a source that refused with `status` and `headers` (names in lower case) takes requests again: `Retry-After` (seconds, or a date),
    else the reset the API gave, else a minute from `now`."""
    after = headers.get("retry-after")
    if after is not None:
        try:
            return now + max(0.0, float(after))
        except ValueError:
            moment = email.utils.parsedate_to_datetime(after) if email.utils.parsedate_tz(after) else None
            if moment is not None:
                return max(now, moment.timestamp())
    try:
        reset = float(headers["x-ratelimit-reset"])
    except (KeyError, ValueError):
        reset = 0.0
    return reset if reset > now else now + REFUSED_FOR


def busy_text(source: str, until: float) -> str:
    """`source <name> busy until <HH:MM>` (local time): why a task waits for a source, and the notice of a long busy."""
    return f"source {source} busy until {datetime.fromtimestamp(until).strftime('%H:%M')}"
