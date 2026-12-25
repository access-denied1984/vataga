"""What is spent from an account's budget, and what a refusal makes of the account. Nothing waits: a request with no room is refused with the time it may come again."""
from vataga.intake.domain.budget import Budget, RateLimited, busy_text, source_of


def reserve_pause(store, account: str, rate_reserve: int, now: float):
    """What GitHub last said of `account` while its reads are paused: fewer requests are left than `rate_reserve` and the reset is still to come."""
    if rate_reserve <= 0:
        return None
    told = store.reserve(account)
    return told if told is not None and told.remaining < rate_reserve and told.reset > now else None


def room(store, account: str, budget: Budget | None, kind: str, now: float, rate_reserve: int = 0) -> float:
    """0 when a request of `kind` may go now, else the time it may: the account is busy (refused), the window is full, or, for a read, GitHub
    reports fewer requests left than `rate_reserve`. Nothing is spent."""
    busy = store.busy(account)
    if busy is not None and busy.until > now:
        return busy.until
    if kind == "read" and (told := reserve_pause(store, account, rate_reserve, now)) is not None:
        return told.reset
    if budget is None:
        return 0.0
    return budget.room(store.spent(account, now - budget.window), kind, now)


def spend(store, account: str, budget: Budget | None, kind: str, now: float, rate_reserve: int = 0) -> None:
    """One request of `kind` spent from `account` now, or `RateLimited(until)` with nothing spent. An account with no budget is counted not at all."""
    with store.budget_lock:
        until = room(store, account, budget, kind, now, rate_reserve)
        if until:
            raise RateLimited(source_of(account), until)
        if budget is not None:
            store.add_spent(account, now, now - budget.window)


def make_busy(store, account: str, until: float, now: float) -> None:
    """The source refused `account` for the rate: it takes no request until `until`. The time it became busy stays while the busy goes on."""
    held = store.busy(account)
    since = held.since if held is not None and held.until > now else now
    store.set_busy(account, until, since, "refused")


def note_reserve(store, account: str, remaining: int, reset: float, now: float) -> None:
    """GitHub's last word on how many requests of the token are left and when they come back."""
    store.set_reserve(account, remaining, reset, now)
